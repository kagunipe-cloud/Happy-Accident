#!/usr/bin/env python3
"""Untested-zone revisit backtest with business-done floor sweep.

Rules:
  - Zone untested until a 1-hour candle *closes* outside [lo, hi], then price re-enters.
  - Excursion down (1h close below): long only — buy on revisit from above (prior > hi).
  - Excursion up (1h close above): short only — sell on revisit from below (prior < lo).
  - Entries at 1st & 2nd business-done nodes in the zone (limit fill after revisit).
  - Long: stop loss below entry, target above (untested stack neighbors on loss/profit side).
  - Short: stop loss above entry, target below.
  - Win/loss = target vs stop touch with correct long/short geometry (skip if not placeable).
  - Floor sweep: zone done >= 10%..100% of session contracts.
"""
from __future__ import annotations

import argparse
import csv
import datetime
import json
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass, asdict
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from export_session import export_from_mbo, export_from_trades_csv, mbo_source  # noqa: E402
from prep_segment import prep_trades, TICK  # noqa: E402

MONTHS = ROOT / "data/raw/cl/months"
MCI_OUT = ROOT / "out/mci_clv0"
OVERLAP = 0.90


@dataclass
class TradeResult:
    session: str
    floor_pct: int
    place: int
    lo: float
    hi: float
    business_done: int
    mark_1: float
    mark_2: float
    leg: int
    side: str
    excursion: str
    entry_px: float
    stop_px: float
    target_px: float
    stop_zone_lo: float
    stop_zone_hi: float
    target_zone_lo: float
    target_zone_hi: float
    outcome: str
    exit_px: float
    revisit_i: int
    entry_i: int
    exit_i: int
    origin_session: str = ""
    trade_session: str = ""
    stitched: bool = False
    target_tier: int = 1


def ensure_trades(session_dir: Path, meta: dict) -> Path:
    trades = session_dir / "trades.csv"
    if trades.exists():
        return trades
    session = meta["session"]
    d = datetime.date.fromisoformat(session)
    if meta["kind"] == "mbo":
        month = MONTHS / meta["source"]
        export_from_mbo(mbo_source(month), d, trades)
    else:
        export_from_trades_csv(Path(meta["source"]), d, trades)
    return trades


def ensure_tape_bins(session_dir: Path, trades: Path) -> None:
    p_path = session_dir / "p.bin"
    c_path = session_dir / "cum.bin"
    if (
        p_path.exists()
        and c_path.exists()
        and p_path.stat().st_mtime >= trades.stat().st_mtime
        and c_path.stat().st_mtime >= trades.stat().st_mtime
    ):
        return
    prep_trades(trades, session_dir)


def load_tape(session_dir: Path, meta: dict) -> tuple[np.ndarray, np.ndarray, Path]:
    trades = ensure_trades(session_dir, meta)
    ensure_tape_bins(session_dir, trades)
    p = np.fromfile(session_dir / "p.bin", dtype=np.int32)
    cum = np.fromfile(session_dir / "cum.bin", dtype=np.int64)
    sz = np.empty_like(cum)
    sz[0] = cum[0]
    sz[1:] = np.diff(cum)
    return p, sz, trades


def load_hourly(session_dir: Path, trades_path: Path) -> pd.DataFrame:
    cache = session_dir / "hourly_1h.npz"
    if cache.exists() and cache.stat().st_mtime >= trades_path.stat().st_mtime:
        d = np.load(cache)
        return pd.DataFrame({"last_i": d["last_i"], "close": d["close"]})
    hourly = hour_closes(trades_path)
    np.savez(cache, last_i=hourly["last_i"].to_numpy(), close=hourly["close"].to_numpy())
    return hourly


def hour_closes(trades_path: Path) -> pd.DataFrame:
    df = pd.read_csv(trades_path, usecols=["ts_event", "price"])
    df["ts"] = pd.to_datetime(df["ts_event"], utc=True, format="mixed")
    df["i"] = np.arange(len(df), dtype=np.int64)
    df["pt"] = np.round(df["price"].to_numpy(dtype=float) / TICK).astype(np.int32)
    hourly = (
        df.set_index("ts")
        .resample("1h")
        .agg(last_i=("i", "last"), close=("pt", "last"))
        .dropna(subset=["last_i"])
    )
    hourly["last_i"] = hourly["last_i"].astype(int)
    hourly["close"] = hourly["close"].astype(int)
    return hourly


def first_hour_excursion(hourly: pd.DataFrame, lo: int, hi: int, start_i: int) -> tuple[str, int] | None:
    for row in hourly.itertuples():
        if row.last_i < start_i:
            continue
        if row.close > hi:
            return "up", int(row.last_i)
        if row.close < lo:
            return "down", int(row.last_i)
    return None


def had_revisit_before(p: np.ndarray, lo: int, hi: int, after_i: int, before_i: int) -> bool:
    for i in range(after_i + 1, before_i):
        if lo <= p[i] <= hi:
            prev = p[i - 1]
            if prev > hi or prev < lo:
                return True
    return False


def zone_still_untested_at(
    p: np.ndarray,
    hourly: pd.DataFrame,
    lo: int,
    hi: int,
    form_end: int,
    before_i: int,
) -> bool:
    """Untested = no valid test yet (1h close outside, then revisit inside)."""
    return first_valid_revisit_before(p, hourly, lo, hi, form_end, before_i) is None


def first_valid_revisit_before(
    p: np.ndarray,
    hourly: pd.DataFrame,
    lo: int,
    hi: int,
    form_end: int,
    before_i: int,
) -> tuple[int, str, str] | None:
    exc = first_hour_excursion(hourly, lo, hi, form_end)
    if exc is None:
        return None
    excursion, exc_end = exc
    if exc_end >= before_i:
        return None
    for i in range(exc_end + 1, before_i):
        if not (lo <= p[i] <= hi):
            continue
        prev = p[i - 1]
        if excursion == "down" and prev > hi:
            return i, "buy", excursion
        if excursion == "up" and prev < lo:
            return i, "sell", excursion
    return None


def first_valid_revisit(
    p: np.ndarray,
    hourly: pd.DataFrame,
    lo: int,
    hi: int,
    form_end: int,
) -> tuple[int, str, str] | None:
    return first_valid_revisit_before(p, hourly, lo, hi, form_end, len(p))


def paired_revisit_after(
    p: np.ndarray,
    hourly: pd.DataFrame,
    lo: int,
    hi: int,
    excursion: str,
    start_i: int,
    before_i: int,
) -> tuple[int, str, str] | None:
    """First paired revisit in [start_i, before_i). start_i is usually exc_end+1 (global)."""
    if start_i >= before_i:
        return None
    for i in range(start_i, before_i):
        if not (lo <= p[i] <= hi):
            continue
        prev = p[i - 1]
        if excursion == "down" and prev > hi:
            return i, "buy", excursion
        if excursion == "up" and prev < lo:
            return i, "sell", excursion
    return None


def session_at_index(segments: list[tuple[str, int, int]], i: int) -> str:
    for name, i0, i1 in segments:
        if i0 <= i < i1:
            return name
    return segments[-1][0] if segments else ""


def legs_for_revisit(
    p: np.ndarray,
    sz: np.ndarray,
    hourly: pd.DataFrame,
    *,
    ordered: pd.DataFrame,
    row,
    place_i: int,
    marks: list[int],
    floor_pct: int,
    rev: int,
    side: str,
    excursion: str,
    label_session: str,
    origin_session: str,
    trade_session: str,
    stitched: bool,
    form_end_offset: int = 0,
) -> list[TradeResult]:
    lo, hi = int(row.lo), int(row.hi)
    idx = row.Index
    form_end_i = int(row.b) + form_end_offset
    if excursion == "down":
        stop_row = stack_neighbor(
            p, hourly, ordered, idx, "down", rev, form_end_i=form_end_i
        )
        tgt_row = stack_neighbor(p, hourly, ordered, idx, "up", rev, form_end_i=form_end_i)
        if stop_row is None or tgt_row is None:
            return []
        stop_tick = int(stop_row.lo) - 1
        target_tick = int(tgt_row.lo) + 1
    else:
        stop_row = stack_neighbor(
            p, hourly, ordered, idx, "up", rev, form_end_i=form_end_i
        )
        tgt_row = stack_neighbor(
            p, hourly, ordered, idx, "down", rev, form_end_i=form_end_i
        )
        if stop_row is None or tgt_row is None:
            return []
        stop_tick = int(stop_row.hi) + 1
        target_tick = int(tgt_row.hi) - 1

    out: list[TradeResult] = []
    for leg, mk in enumerate(marks[:2], start=1):
        outcome, exit_px, entry_i, exit_i = simulate_leg(
            p,
            side=side,
            entry_tick=mk,
            stop_tick=stop_tick,
            target_tick=target_tick,
            from_i=rev,
        )
        if outcome in ("skip", "no_fill"):
            continue
        out.append(
            TradeResult(
                session=label_session,
                floor_pct=floor_pct,
                place=place_i,
                lo=lo / 100.0,
                hi=hi / 100.0,
                business_done=int(row.done),
                mark_1=marks[0] / 100.0,
                mark_2=marks[1] / 100.0,
                leg=leg,
                side=side,
                excursion=excursion,
                entry_px=mk / 100.0,
                stop_px=stop_tick / 100.0,
                target_px=target_tick / 100.0,
                stop_zone_lo=int(stop_row.lo) / 100.0,
                stop_zone_hi=int(stop_row.hi) / 100.0,
                target_zone_lo=int(tgt_row.lo) / 100.0,
                target_zone_hi=int(tgt_row.hi) / 100.0,
                outcome=outcome,
                exit_px=exit_px,
                revisit_i=rev,
                entry_i=entry_i,
                exit_i=exit_i,
                origin_session=origin_session,
                trade_session=trade_session,
                stitched=stitched,
            )
        )
    return out


def adjacent_places(places: pd.DataFrame, lo: int, hi: int) -> tuple[pd.Series | None, pd.Series | None]:
    """Next place above/below in price-sorted stack (allows overlap)."""
    ordered = places.sort_values(["lo", "hi"]).reset_index(drop=True)
    hit = None
    for i, row in ordered.iterrows():
        if int(row.lo) == lo and int(row.hi) == hi:
            hit = i
            break
    if hit is None:
        # fallback: closest by overlap with this box
        mid = (lo + hi) / 2
        ordered = ordered.assign(mid=(ordered.lo + ordered.hi) / 2).sort_values("mid")
        for i, row in ordered.iterrows():
            if int(row.lo) == lo and int(row.hi) == hi:
                hit = i
                break
        ordered = places.sort_values(["lo", "hi"]).reset_index(drop=True)
    if hit is None:
        return None, None
    up = ordered.iloc[hit + 1] if hit + 1 < len(ordered) else None
    dn = ordered.iloc[hit - 1] if hit > 0 else None
    return up, dn


def first_untested_in_stack(
    p: np.ndarray,
    hourly: pd.DataFrame,
    ordered: pd.DataFrame,
    idx: int,
    direction: str,
    before_i: int,
    *,
    form_end_i: int | None = None,
) -> pd.Series | None:
    """Walk up/down the price stack; skip tested places; return first still-untested."""
    indices = range(idx + 1, len(ordered)) if direction == "up" else range(idx - 1, -1, -1)
    for j in indices:
        row = ordered.iloc[j]
        form_end = form_end_i if form_end_i is not None else int(row.b)
        if zone_still_untested_at(p, hourly, int(row.lo), int(row.hi), form_end, before_i):
            return row
    return None


# alias
stack_neighbor = first_untested_in_stack


def top_marks(p: np.ndarray, sz: np.ndarray, a: int, b: int, n: int = 2) -> list[int]:
    w = np.bincount(p[a:b] - p[a:b].min(), weights=sz[a:b])
    idx = np.where(w > 0)[0]
    if len(idx) == 0:
        return []
    order = idx[np.argsort(-w[idx])]
    base = int(p[a:b].min())
    return [int(base + j) for j in order[:n]]


def assign_places(z: pd.DataFrame) -> pd.Series:
    n = len(z)
    first = z["a"].to_numpy()
    last = z["b"].to_numpy() - 1
    par = list(range(n))

    def find(x: int) -> int:
        while par[x] != x:
            par[x] = par[par[x]]
            x = par[x]
        return x

    for i in range(n):
        for j in range(i + 1, n):
            inter = max(0, min(last[i], last[j]) - max(first[i], first[j]))
            union = max(last[i], last[j]) - min(first[i], first[j])
            if union and inter / union >= OVERLAP:
                par[find(i)] = find(j)
    return pd.Series([find(i) for i in range(n)], index=z.index)


def pick_places(z: pd.DataFrame) -> pd.DataFrame:
    z = z.copy()
    z["place_id"] = assign_places(z)
    idx = z.groupby("place_id")["done"].idxmax()
    return z.loc[idx].reset_index(drop=True)


def simulate_leg(
    p: np.ndarray,
    *,
    side: str,
    entry_tick: int,
    stop_tick: int,
    target_tick: int,
    from_i: int,
) -> tuple[str, float, int, int]:
    entry_px = entry_tick / 100.0
    stop_px = stop_tick / 100.0
    target_px = target_tick / 100.0

    if side == "buy":
        if not (stop_px < entry_px - TICK / 2 and target_px > entry_px + TICK / 2):
            return "skip", entry_px, from_i, from_i
    elif not (stop_px > entry_px + TICK / 2 and target_px < entry_px - TICK / 2):
        return "skip", entry_px, from_i, from_i

    filled = False
    entry_i = from_i
    for i in range(from_i, len(p)):
        if not filled:
            if side == "buy":
                if p[i] <= entry_tick:
                    filled = True
                    entry_i = i
                else:
                    continue
            else:
                if p[i] >= entry_tick:
                    filled = True
                    entry_i = i
                else:
                    continue
        px = p[i] / 100.0
        if side == "buy":
            if px <= stop_px:
                return "loss", stop_px, entry_i, i
            if px >= target_px:
                return "win", target_px, entry_i, i
        else:
            if px >= stop_px:
                return "loss", stop_px, entry_i, i
            if px <= target_px:
                return "win", target_px, entry_i, i

    if not filled:
        return "no_fill", entry_px, from_i, len(p) - 1
    return "open", entry_px, entry_i, len(p) - 1


def simulate_leg_after_fill(
    p: np.ndarray,
    *,
    side: str,
    entry_tick: int,
    stop_tick: int,
    target_tick: int,
    entry_i: int,
    start_i: int,
) -> tuple[str, float, int, int]:
    """Continue an already-filled leg from start_i through end of tape."""
    entry_px = entry_tick / 100.0
    stop_px = stop_tick / 100.0
    target_px = target_tick / 100.0

    for i in range(max(start_i, entry_i), len(p)):
        px = p[i] / 100.0
        if side == "buy":
            if px <= stop_px:
                return "loss", stop_px, entry_i, i
            if px >= target_px:
                return "win", target_px, entry_i, i
        else:
            if px >= stop_px:
                return "loss", stop_px, entry_i, i
            if px <= target_px:
                return "win", target_px, entry_i, i
    return "open", entry_px, entry_i, len(p) - 1


def backtest_session(session_dir: Path, floors: list[int]) -> list[TradeResult]:
    meta = json.loads((session_dir / "meta.json").read_text())
    session = meta["session"]
    total = int(meta["contracts"])
    p, sz, trades_path = load_tape(session_dir, meta)
    hourly = load_hourly(session_dir, trades_path)
    z_all = pd.read_csv(session_dir / "z_all.csv")
    results: list[TradeResult] = []

    for floor_pct in floors:
        floor = int(total * floor_pct / 100)
        z = z_all[z_all["done"] >= floor].copy()
        if z.empty:
            continue
        places = pick_places(z)
        ordered = places.sort_values(["lo", "hi"], kind="mergesort").reset_index(drop=True)

        for place_i, row in enumerate(ordered.itertuples(), start=1):
            lo, hi = int(row.lo), int(row.hi)
            a, b = int(row.a), int(row.b)
            marks = top_marks(p, sz, a, b, 2)
            if len(marks) < 2:
                continue

            hit = first_valid_revisit(p, hourly, lo, hi, b)
            if hit is None:
                continue
            rev, side, excursion = hit
            if side == "buy" and excursion != "down":
                continue
            if side == "sell" and excursion != "up":
                continue

            results.extend(
                legs_for_revisit(
                    p,
                    sz,
                    hourly,
                    ordered=ordered,
                    row=row,
                    place_i=place_i,
                    marks=marks,
                    floor_pct=floor_pct,
                    rev=rev,
                    side=side,
                    excursion=excursion,
                    label_session=session,
                    origin_session=session,
                    trade_session=session,
                    stitched=False,
                )
            )

    return results


def _backtest_session_worker(session_dir_str: str, floors: list[int]) -> list[dict]:
    rows = backtest_session(Path(session_dir_str), floors)
    return [asdict(r) for r in rows]


def summarize(rows: list[TradeResult]) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(asdict(r) for r in rows)
    closed = df[df.outcome.isin(["win", "loss"])].copy()
    if closed.empty:
        return pd.DataFrame()

    summary = (
        closed.groupby("floor_pct")
        .agg(
            trades=("outcome", "size"),
            wins=("outcome", lambda s: (s == "win").sum()),
        )
        .reset_index()
    )
    summary["win_rate"] = summary["wins"] / summary["trades"]
    summary["avg_r"] = summary["win_rate"] * 2 - 1
    summary["open"] = (
        df[df.outcome == "open"].groupby("floor_pct").size().reindex(summary["floor_pct"], fill_value=0).to_numpy()
    )
    return summary


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sessions-root", type=Path, default=MCI_OUT / "sessions")
    ap.add_argument("--out", type=Path, default=MCI_OUT / "backtest_revisit")
    ap.add_argument("--limit", type=int, default=0, help="max sessions (0 = all)")
    ap.add_argument("--session", default="", help="single session YYYY-MM-DD")
    ap.add_argument("--jobs", type=int, default=1, help="parallel session workers")
    ap.add_argument(
        "--warm-cache",
        action="store_true",
        help="only build trades.csv + p.bin + hourly_1h.npz per session, then exit",
    )
    ap.add_argument(
        "--floors",
        default="10,20,30,40,50,60,70,80,90,100",
        help="min %% of session contracts (comma sep)",
    )
    args = ap.parse_args()
    floors = [int(x) for x in args.floors.split(",") if x.strip()]
    args.out.mkdir(parents=True, exist_ok=True)

    sessions = sorted(
        p for p in args.sessions_root.iterdir()
        if p.is_dir() and (p / "meta.json").exists() and (p / "z_all.csv").exists()
    )
    if args.session:
        sessions = [p for p in sessions if p.name == args.session]
    if args.limit:
        sessions = sessions[: args.limit]

    print(f"Backtest {len(sessions)} sessions, floors={floors}, jobs={args.jobs}")

    if args.warm_cache:
        if args.jobs <= 1:
            it = enumerate(sessions, 1)
            for i, sdir in it:
                print(f"[{i}/{len(sessions)}] warm {sdir.name} ...", flush=True)
                meta = json.loads((sdir / "meta.json").read_text())
                trades = ensure_trades(sdir, meta)
                ensure_tape_bins(sdir, trades)
                load_hourly(sdir, trades)
        else:
            def _warm(path_str: str) -> str:
                sdir = Path(path_str)
                meta = json.loads((sdir / "meta.json").read_text())
                trades = ensure_trades(sdir, meta)
                ensure_tape_bins(sdir, trades)
                load_hourly(sdir, trades)
                return sdir.name

            done = 0
            with ProcessPoolExecutor(max_workers=args.jobs) as pool:
                futs = [pool.submit(_warm, str(s)) for s in sessions]
                for fut in as_completed(futs):
                    done += 1
                    print(f"[{done}/{len(sessions)}] warm {fut.result()} ...", flush=True)
        print("cache warm complete")
        return 0

    all_rows: list[TradeResult] = []
    if args.jobs <= 1:
        for i, sdir in enumerate(sessions, 1):
            print(f"[{i}/{len(sessions)}] {sdir.name} ...", flush=True)
            try:
                all_rows.extend(backtest_session(sdir, floors))
            except Exception as exc:
                print(f"  skip: {exc}", flush=True)
    else:
        done = 0
        with ProcessPoolExecutor(max_workers=args.jobs) as pool:
            futs = {
                pool.submit(_backtest_session_worker, str(sdir), floors): sdir for sdir in sessions
            }
            for fut in as_completed(futs):
                done += 1
                sdir = futs[fut]
                print(f"[{done}/{len(sessions)}] {sdir.name} ...", flush=True)
                try:
                    for d in fut.result():
                        all_rows.append(TradeResult(**d))
                except Exception as exc:
                    print(f"  skip: {exc}", flush=True)

    if not all_rows:
        print("no trades")
        return 1

    trades_path = args.out / "trades.csv"
    with open(trades_path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(asdict(all_rows[0]).keys()))
        w.writeheader()
        for r in all_rows:
            w.writerow(asdict(r))

    summary = summarize(all_rows)
    summary_path = args.out / "summary_by_floor.csv"
    summary.to_csv(summary_path, index=False)
    report_dir = args.out / "report"
    subprocess.run(
        [
            sys.executable,
            str(HERE / "export_backtest_report.py"),
            "--trades",
            str(trades_path),
            "--out",
            str(report_dir),
        ],
        check=False,
    )
    print(f"\nWrote {trades_path} ({len(all_rows)} legs)")
    print(summary.to_string(index=False))
    print(f"\nSummary -> {summary_path}")
    print(f"Full report -> {report_dir}/")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
