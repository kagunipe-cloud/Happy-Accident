#!/usr/bin/env python3
"""Threshold-free zone ledger: every zone, how it breaks at any break volume, and when it is retested.

Tables (Parquet, out/mci_clv0/data/):
  sessions.parquet           one row per session (contracts, prints, first/last print time, weekday)
  volume_baselines.parquet   session x lookback -> baseline contracts (lookback 0 = session final)
  zone_ledger/zones/         every z_all row, linked to its geometry by geom_id
  zone_ledger/geoms/         one row per session x (lo, hi, b): outside-band volume totals and
                             first later-session retest on each side (independent of break volume)
  zone_ledger/race/          for each geom, a partition of break volume T in (vol_lo, vol_hi] into the
                             side that reaches T first ("up" = volume above hi, "down" = below lo)
  zone_ledger/same_day/      for each geom and break side, retest_i applies to every T <= max_break_vol
                             (first matching row in max_break_vol order)

Break volume T resolves exactly like first_volume_excursions_multi + first_valid_revisits_from_excursions
for any T, and the later retest matches the stitched pending scan in the sweep.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from backtest_revisit import (  # noqa: E402
    MCI_OUT,
    break_volume_floor,
    ensure_trades,
    first_paired_revisit,
    load_tape,
)
from session_volume import load_contracts_series, rolling_prior_baseline_from_series  # noqa: E402
from stitch_chain import list_session_dirs  # noqa: E402

LEDGER_VERSION = 1
DATA_ROOT = MCI_OUT / "data"
LEDGER_ROOT = DATA_ROOT / "zone_ledger"
TABLES = ("zones", "geoms", "race", "same_day")
MAX_BASELINE_LOOKBACK = 60
DEFAULT_LATER_SESSIONS = 20
GEOM_ID_SCALE = 1_000_000


def load_ts(session_dir: Path) -> np.ndarray:
    """Print timestamps (UTC ns) aligned with p.bin, cached as ts.bin."""
    meta = json.loads((session_dir / "meta.json").read_text())
    trades = ensure_trades(session_dir, meta)
    path = session_dir / "ts.bin"
    if path.exists() and path.stat().st_mtime >= trades.stat().st_mtime:
        return np.fromfile(path, dtype=np.int64)
    d = pd.read_csv(trades, usecols=["ts_event", "price", "size"])
    ok = d["price"].notna() & d["size"].notna() & (d["size"] > 0)
    ts = pd.to_datetime(d.loc[ok, "ts_event"], utc=True, format="ISO8601").to_numpy(dtype="datetime64[ns]")
    ts = ts.astype(np.int64)
    n = (session_dir / "p.bin").stat().st_size // 4
    if len(ts) != n:
        raise ValueError(f"{session_dir.name}: {len(ts)} timestamps vs {n} prints")
    tmp = path.with_suffix(".bin.tmp")
    ts.tofile(tmp)
    os.replace(tmp, path)
    return ts


def _ts_at(session_dir: Path, i: int) -> np.int64:
    return np.memmap(session_dir / "ts.bin", dtype=np.int64, mode="r")[i]


def _race_rows(U: np.ndarray, D: np.ndarray, seg_sz: np.ndarray, up_mask: np.ndarray):
    """Partition (0, max(U_end, D_end)] by the side whose cumulative volume reaches T first."""
    u_end = int(U[-1])
    d_end = int(D[-1])
    m = max(u_end, d_end)
    if m <= 0:
        return [], [], []
    t = np.flatnonzero(up_mask)
    if len(t):
        H = U[t]
        L = np.maximum(H - seg_sz[t], D[t])
        keep = H > L
        L, H = L[keep], H[keep]
    else:
        L = H = np.empty(0, dtype=np.int64)
    if len(L):
        start = np.r_[True, L[1:] != H[:-1]]
        end = np.r_[start[1:], True]
        L, H = L[start], H[end]
    prev_h = np.r_[0, H[:-1]] if len(H) else np.empty(0, dtype=np.int64)
    gap = L > prev_h
    lo_v = [prev_h[gap], L]
    hi_v = [L[gap], H]
    side = [np.zeros(int(gap.sum()), dtype=bool), np.ones(len(L), dtype=bool)]
    tail_lo = int(H[-1]) if len(H) else 0
    if m > tail_lo:
        lo_v.append(np.array([tail_lo]))
        hi_v.append(np.array([m]))
        side.append(np.zeros(1, dtype=bool))
    lo_a = np.concatenate(lo_v)
    hi_a = np.concatenate(hi_v)
    up_a = np.concatenate(side)
    order = np.argsort(hi_a, kind="stable")
    return lo_a[order], hi_a[order], up_a[order]


def _record_rows(cum_before: np.ndarray, entries: np.ndarray):
    """Keep entries whose cumulative break-side volume sets a new high (earliest retest per T)."""
    if not len(entries):
        return entries, cum_before
    prev_max = np.maximum.accumulate(np.r_[0, cum_before[:-1]])
    keep = (cum_before >= 1) & (cum_before > prev_max)
    return entries[keep], cum_before[keep]


def _later_tape(later_dirs: list[Path], origin_last: int):
    parts = [np.array([origin_last], dtype=np.int32)]
    starts = []
    off = 1
    for d in later_dirs:
        lp = np.fromfile(d / "p.bin", dtype=np.int32)
        parts.append(lp)
        starts.append(off)
        off += len(lp)
    return np.concatenate(parts), np.asarray(starts, dtype=np.int64)


def build_session_tables(
    session_idx: int,
    session_dir: Path,
    later_dirs: list[Path],
) -> dict[str, pd.DataFrame]:
    meta = json.loads((session_dir / "meta.json").read_text())
    session = meta["session"]
    p, sz, _ = load_tape(session_dir, meta)
    ts = load_ts(session_dir)
    n = len(p)
    z = pd.read_csv(session_dir / "z_all.csv")

    gkeys = list(zip(z["lo"].astype(int), z["hi"].astype(int), z["b"].astype(int)))
    codes, uniques = pd.factorize(pd.Series(gkeys, dtype=object))
    geom_ids = session_idx * GEOM_ID_SCALE + codes
    b_last = np.clip(z["b"].to_numpy(dtype=np.int64) - 1, 0, n - 1)
    zones = z.assign(
        session=session,
        session_idx=session_idx,
        zone_row=np.arange(len(z)),
        geom_id=geom_ids,
        done_pct=z["done"] / int(meta["contracts"]),
        start_time=pd.to_datetime(ts[np.clip(z["a"].to_numpy(), 0, n - 1)], utc=True),
        form_end_time=pd.to_datetime(ts[b_last], utc=True),
    )

    later_p, later_starts = _later_tape(later_dirs, int(p[-1]))
    later_cache: dict[tuple[int, int], dict[str, tuple]] = {}

    def later_retest(lo: int, hi: int) -> dict[str, tuple]:
        k = (lo, hi)
        if k not in later_cache:
            res = {}
            for brk in ("down", "up"):
                j = first_paired_revisit(later_p, lo, hi, brk, 1, len(later_p)) if len(later_dirs) else None
                if j is None:
                    res[brk] = (None, 0, -1, None)
                else:
                    s = int(np.searchsorted(later_starts, j, side="right") - 1)
                    li = int(j - later_starts[s])
                    res[brk] = (later_dirs[s].name, s + 1, li, _ts_at(later_dirs[s], li))
            later_cache[k] = res
        return later_cache[k]

    g_rows: list[dict] = []
    race = {"geom_id": [], "side": [], "vol_lo": [], "vol_hi": []}
    same = {"geom_id": [], "side": [], "max_break_vol": [], "retest_i": []}

    for code, (lo, hi, b) in enumerate(uniques):
        gid = session_idx * GEOM_ID_SCALE + code
        row = {"geom_id": gid, "session": session, "session_idx": session_idx, "lo": lo, "hi": hi, "b": b}
        if b < n:
            seg_p = p[b:]
            seg_sz = sz[b:]
            up_mask = seg_p > hi
            U = np.cumsum(np.where(up_mask, seg_sz, 0))
            D = np.cumsum(np.where(seg_p < lo, seg_sz, 0))
            row["up_vol_total"] = int(U[-1])
            row["down_vol_total"] = int(D[-1])
            r_lo, r_hi, r_up = _race_rows(U, D, seg_sz, up_mask)
            if len(r_lo):
                race["geom_id"].append(np.full(len(r_lo), gid, dtype=np.int64))
                race["side"].append(np.where(r_up, "up", "down"))
                race["vol_lo"].append(r_lo.astype(np.int64))
                race["vol_hi"].append(r_hi.astype(np.int64))
            if b + 1 < n:
                cur = p[b + 1 :]
                prev = p[b : n - 1]
                inb = (cur >= lo) & (cur <= hi)
                for brk, ent_mask, cum in (("up", inb & (prev < lo), U), ("down", inb & (prev > hi), D)):
                    j = np.flatnonzero(ent_mask)
                    j, v = _record_rows(cum[j], j)
                    if len(j):
                        same["geom_id"].append(np.full(len(j), gid, dtype=np.int64))
                        same["side"].append(np.full(len(j), brk))
                        same["max_break_vol"].append(v.astype(np.int64))
                        same["retest_i"].append((b + 1 + j).astype(np.int64))
        else:
            row["up_vol_total"] = 0
            row["down_vol_total"] = 0
        for brk, (ls, after, li, lt) in later_retest(lo, hi).items():
            row[f"later_{brk}_session"] = ls
            row[f"later_{brk}_sessions_after"] = after
            row[f"later_{brk}_i"] = li
            row[f"later_{brk}_time"] = pd.Timestamp(int(lt), tz="UTC") if lt is not None else pd.NaT
        row["later_sessions_scanned"] = len(later_dirs)
        g_rows.append(row)

    def cat(d: dict[str, list]) -> pd.DataFrame:
        if not d["geom_id"]:
            return pd.DataFrame({k: [] for k in d})
        return pd.DataFrame({k: np.concatenate(v) for k, v in d.items()})

    same_df = cat(same)
    if len(same_df):
        same_df["retest_time"] = pd.to_datetime(ts[same_df["retest_i"].to_numpy()], utc=True)
    return {"zones": zones, "geoms": pd.DataFrame(g_rows), "race": cat(race), "same_day": same_df}


def _part_paths(root: Path, session: str) -> dict[str, Path]:
    return {t: root / t / f"{session}.parquet" for t in TABLES}


def _ts_job(session_dir: str) -> str:
    load_ts(Path(session_dir))
    return Path(session_dir).name


def _session_job(args: tuple) -> tuple[str, int, float]:
    session_idx, session_dir, later_dirs, root = args
    t0 = time.perf_counter()
    sdir = Path(session_dir)
    tables = build_session_tables(session_idx, sdir, [Path(d) for d in later_dirs])
    for name, path in _part_paths(Path(root), sdir.name).items():
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".parquet.tmp")
        tables[name].to_parquet(tmp, index=False)
        os.replace(tmp, path)
    return sdir.name, len(tables["geoms"]), time.perf_counter() - t0


def build_session_tables_summary(sessions: list[Path], contracts: list[int]) -> tuple[pd.DataFrame, pd.DataFrame]:
    rows = []
    for i, sdir in enumerate(sessions):
        meta = json.loads((sdir / "meta.json").read_text())
        ts = np.memmap(sdir / "ts.bin", dtype=np.int64, mode="r")
        day = dt.date.fromisoformat(meta["session"])
        rows.append(
            {
                "session_idx": i,
                "session": meta["session"],
                "symbol": meta.get("symbol"),
                "contracts": int(meta["contracts"]),
                "prints": int(len(ts)),
                "first_time": pd.Timestamp(int(ts[0]), tz="UTC"),
                "last_time": pd.Timestamp(int(ts[-1]), tz="UTC"),
                "weekday": day.strftime("%a"),
                "p_min": meta.get("p_min"),
                "p_max": meta.get("p_max"),
            }
        )
    base = []
    for i, sdir in enumerate(sessions):
        base.append({"session_idx": i, "session": sdir.name, "lookback": 0, "baseline": contracts[i]})
        for lb in range(1, MAX_BASELINE_LOOKBACK + 1):
            base.append(
                {
                    "session_idx": i,
                    "session": sdir.name,
                    "lookback": lb,
                    "baseline": rolling_prior_baseline_from_series(contracts, i, lb),
                }
            )
    return pd.DataFrame(rows), pd.DataFrame(base)


def build_ledger(
    sessions_root: Path = MCI_OUT / "sessions",
    data_root: Path = DATA_ROOT,
    later_sessions: int = DEFAULT_LATER_SESSIONS,
    workers: int = 0,
    limit: int = 0,
    force: bool = False,
) -> Path:
    sessions = list_session_dirs(sessions_root)
    if limit:
        sessions = sessions[:limit]
    root = data_root / "zone_ledger"
    root.mkdir(parents=True, exist_ok=True)
    mpath = root / "manifest.json"
    manifest = {"version": LEDGER_VERSION, "later_sessions": later_sessions}
    if mpath.exists() and not force:
        old = json.loads(mpath.read_text())
        if {k: old.get(k) for k in manifest} != manifest:
            raise SystemExit(f"{mpath} was built with {old}; rerun with --force to rebuild")
    nw = workers if workers > 0 else max(1, min(4, (os.cpu_count() or 2) - 1))

    t0 = time.perf_counter()
    with ProcessPoolExecutor(max_workers=nw) as pool:
        list(pool.map(_ts_job, [str(s) for s in sessions]))
    print(f"  timestamps ready for {len(sessions)} sessions ({time.perf_counter() - t0:.0f}s)", flush=True)

    contracts = load_contracts_series(sessions)
    s_df, b_df = build_session_tables_summary(sessions, contracts)
    data_root.mkdir(parents=True, exist_ok=True)
    s_df.to_parquet(data_root / "sessions.parquet", index=False)
    b_df.to_parquet(data_root / "volume_baselines.parquet", index=False)

    jobs = []
    for i, sdir in enumerate(sessions):
        parts = _part_paths(root, sdir.name)
        if not force and all(p.exists() for p in parts.values()):
            continue
        later = [str(d) for d in sessions[i + 1 : i + 1 + later_sessions]]
        jobs.append((i, str(sdir), later, str(root)))
    print(f"  building {len(jobs)} sessions ({len(sessions) - len(jobs)} already done), workers={nw}", flush=True)

    done = 0
    with ProcessPoolExecutor(max_workers=nw) as pool:
        futs = [pool.submit(_session_job, j) for j in jobs]
        for fut in as_completed(futs):
            name, ngeom, secs = fut.result()
            done += 1
            print(f"  [{done}/{len(jobs)}] {name} geoms={ngeom} ({secs:.1f}s)", flush=True)

    manifest.update({"n_sessions": len(sessions), "built": dt.datetime.now().isoformat(timespec="seconds")})
    mpath.write_text(json.dumps(manifest, indent=2))
    print(f"ledger ready: {root} ({time.perf_counter() - t0:.0f}s)", flush=True)
    return root


@dataclass
class Ledger:
    sessions: pd.DataFrame
    baselines: pd.DataFrame
    zones: pd.DataFrame
    geoms: pd.DataFrame
    race: pd.DataFrame
    same_day: pd.DataFrame


def load_ledger(data_root: Path = DATA_ROOT) -> Ledger:
    root = data_root / "zone_ledger"
    return Ledger(
        sessions=pd.read_parquet(data_root / "sessions.parquet"),
        baselines=pd.read_parquet(data_root / "volume_baselines.parquet"),
        **{t: pd.read_parquet(root / t) for t in TABLES},
    )


def resolve(
    led: Ledger,
    break_vol: pd.Series,
    max_sessions_after: int | None = None,
) -> pd.DataFrame:
    """Per geom: break side and first retest for the given break volume (Series indexed by geom_id).

    max_sessions_after limits later retests (the sweep's MAX_CARRY_SESSIONS=5 scans 6 later sessions).
    """
    q = pd.DataFrame({"geom_id": break_vol.index.to_numpy(dtype=np.int64), "T": break_vol.to_numpy(dtype=np.int64)})
    q["T"] = q["T"].clip(lower=1)
    q = q.sort_values("T", kind="stable")
    race = led.race.sort_values("vol_hi", kind="stable")
    hit = pd.merge_asof(q, race, left_on="T", right_on="vol_hi", by="geom_id", direction="forward")
    hit = hit.rename(columns={"side": "break_side"}).drop(columns=["vol_lo", "vol_hi"])

    sd = led.same_day.sort_values("max_break_vol", kind="stable").rename(columns={"side": "break_side"})
    broke = hit[hit["break_side"].notna()].sort_values("T", kind="stable")
    sd_hit = pd.merge_asof(
        broke, sd, left_on="T", right_on="max_break_vol", by=["geom_id", "break_side"], direction="forward"
    )[["geom_id", "retest_i", "retest_time"]]

    out = led.geoms.merge(hit, on="geom_id", how="inner").merge(sd_hit, on="geom_id", how="left")
    out = out.rename(columns={"T": "break_vol", "retest_i": "same_day_retest_i", "retest_time": "same_day_retest_time"})
    out["trade_side"] = out["break_side"].map({"down": "buy", "up": "sell"})

    is_up = out["break_side"] == "up"

    def pick(col: str) -> pd.Series:
        return out[f"later_up_{col}"].where(is_up, out[f"later_down_{col}"])

    later_after = pick("sessions_after")
    later_ok = later_after > 0
    if max_sessions_after is not None:
        later_ok &= later_after <= max_sessions_after
    same_ok = out["same_day_retest_i"].notna()
    broke_ok = out["break_side"].notna()

    out["status"] = np.select(
        [~broke_ok, same_ok, later_ok],
        ["no_break", "retested_same_day", "retested_later"],
        default="untested",
    )
    same_rows = out["status"] == "retested_same_day"
    later_rows = out["status"] == "retested_later"
    out["retest_session"] = out["session"].where(same_rows, pick("session").where(later_rows))
    out["retest_sessions_after"] = later_after.where(later_rows, 0).where(same_rows | later_rows, -1).astype(int)
    out["retest_i"] = out["same_day_retest_i"].where(same_rows, pick("i").where(later_rows))
    out["retest_time"] = out["same_day_retest_time"].where(same_rows, pick("time").where(later_rows))
    keep = [
        "geom_id", "session", "session_idx", "lo", "hi", "b", "break_vol", "break_side", "trade_side",
        "status", "retest_session", "retest_sessions_after", "retest_i", "retest_time",
        "up_vol_total", "down_vol_total",
    ]
    return out[keep].sort_values("geom_id").reset_index(drop=True)


def resolve_pct(
    led: Ledger,
    break_pct: int,
    lookback: int = 0,
    max_sessions_after: int | None = None,
) -> pd.DataFrame:
    """Same as resolve() with break volume = break_pct of the session baseline (lookback 0 = session final)."""
    base = led.baselines[led.baselines["lookback"] == lookback][["session_idx", "baseline"]]
    g = led.geoms[["geom_id", "session_idx"]].merge(base, on="session_idx")
    vols = g["baseline"].map(lambda b: break_volume_floor(int(b), break_pct))
    out = resolve(led, pd.Series(vols.to_numpy(), index=g["geom_id"]), max_sessions_after)
    out.insert(6, "break_pct", break_pct)
    out.insert(7, "lookback", lookback)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="Build the threshold-free zone ledger.")
    ap.add_argument("--sessions-root", type=Path, default=MCI_OUT / "sessions")
    ap.add_argument("--data-root", type=Path, default=DATA_ROOT)
    ap.add_argument("--later-sessions", type=int, default=DEFAULT_LATER_SESSIONS)
    ap.add_argument("--workers", type=int, default=0)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--force", action="store_true", help="rebuild every session")
    args = ap.parse_args()
    build_ledger(
        args.sessions_root, args.data_root, args.later_sessions, args.workers, args.limit, args.force
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
