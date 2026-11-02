#!/usr/bin/env python3
"""Export one CME trade-date session to trades.csv (tape order, all prints)."""
from __future__ import annotations

import argparse
import csv
import datetime
import glob
import os
import re
import sys
import zipfile
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "cl_pipeline"))
from batch_io import mbo_path  # noqa: E402
import flowcount  # noqa: E402
from session_inst import detect_session_inst, describe_inst  # noqa: E402

NS = 1_000_000_000
COLS = ["ts_event", "symbol", "instrument_id", "price", "size", "side"]
MIN_CONTRACTS = 10_000

# CME Globex CL trade date D: 17:00 Chicago on D-1 through 16:00 Chicago on D (follows DST).
CME_TZ = ZoneInfo("America/Chicago")
SESSION_OPEN_CT = 17
SESSION_CLOSE_CT = 16


def session_bounds_utc(trade_date: datetime.date) -> tuple[datetime.datetime, datetime.datetime]:
    prev = trade_date - datetime.timedelta(days=1)
    t0 = datetime.datetime(prev.year, prev.month, prev.day, SESSION_OPEN_CT, tzinfo=CME_TZ)
    t1 = datetime.datetime(trade_date.year, trade_date.month, trade_date.day, SESSION_CLOSE_CT, tzinfo=CME_TZ)
    return t0.astimezone(datetime.timezone.utc), t1.astimezone(datetime.timezone.utc)


def _session_ns(trade_date: datetime.date) -> tuple[int, int]:
    t0, t1 = session_bounds_utc(trade_date)
    return int(t0.timestamp()) * NS, int(t1.timestamp()) * NS


def _fmt_ts(ns: int) -> str:
    dt = datetime.datetime.fromtimestamp(ns / NS, tz=datetime.timezone.utc)
    return dt.isoformat()


def _session_mask(ts: pd.Series, trade_date: datetime.date) -> pd.Series:
    t0, t1 = (pd.Timestamp(x) for x in session_bounds_utc(trade_date))
    ts = pd.to_datetime(ts, utc=True, format="mixed")
    return (ts >= t0) & (ts < t1)


def mbo_source(month_dir: Path) -> str:
    z = month_dir.parent / f"{month_dir.name}.zip"
    if z.is_file():
        return str(z)
    hits = sorted((month_dir / "batch/mbo").glob("*/glbx-mdp3-*.mbo.dbn.zst"))
    if hits:
        return str(hits[0].parent)
    hits = sorted(month_dir.glob("batch/mbo/**/*.mbo.dbn.zst"))
    if hits:
        return str(hits[0].parent)
    raise FileNotFoundError(f"no MBO under {month_dir}")


def list_mbo_trade_dates(source: str) -> list[datetime.date]:
    if os.path.isdir(source):
        days = sorted(
            re.search(r"(\d{8})", os.path.basename(p)).group(1)
            for p in glob.glob(os.path.join(source, "glbx-mdp3-*.mbo.dbn.zst"))
        )
    else:
        import subprocess
        out = subprocess.run(["unzip", "-l", source], capture_output=True, text=True).stdout
        days = sorted(set(re.findall(r"glbx-mdp3-(\d{8})\.mbo\.dbn\.zst", out)))
    dayset = set(days)
    out: list[datetime.date] = []
    for d in days:
        D = datetime.date(int(d[:4]), int(d[4:6]), int(d[6:8]))
        prev = (D - datetime.timedelta(days=1)).strftime("%Y%m%d")
        if prev in dayset:
            out.append(D)
    return out


def export_from_mbo(source: str, trade_date: datetime.date, out: Path) -> dict | None:
    inst, share = detect_session_inst(source, trade_date, outright_only=True)
    if share < 0.98:
        return None
    prev = trade_date - datetime.timedelta(days=1)
    t0, t1 = _session_ns(trade_date)
    sym = describe_inst(inst, source)
    rows = 0
    contracts = 0
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(COLS)
        for day in (prev.strftime("%Y%m%d"), trade_date.strftime("%Y%m%d")):
            path = mbo_path(source, day)
            if not path:
                continue
            for ts, iinst, action, side, _oid, px, sz in flowcount.records(path):
                if action != "T" or px is None or not (t0 <= ts < t1):
                    continue
                if iinst != inst:
                    continue
                price = px / 1e9
                w.writerow([_fmt_ts(ts), "CL.v.0", inst, price, sz, side])
                rows += 1
                contracts += sz
    if contracts < MIN_CONTRACTS:
        out.unlink(missing_ok=True)
        return None
    return {"rows": rows, "contracts": contracts, "instrument": inst, "symbol": sym, "share": share}


def _month_csv_names(trades_root: Path) -> list[str]:
    if trades_root.suffix == ".zip":
        with zipfile.ZipFile(trades_root) as zf:
            return sorted(
                n for n in zf.namelist()
                if re.fullmatch(r"CL_trades_\d{4}-\d{2}\.csv", n)
            )
    csv_dir = trades_root / "csv" if (trades_root / "csv").is_dir() else trades_root
    return sorted(p.name for p in csv_dir.glob("CL_trades_*.csv"))


def _months_for_session(trade_date: datetime.date) -> set[str]:
    prev = trade_date - datetime.timedelta(days=1)
    return {
        f"CL_trades_{prev.year:04d}-{prev.month:02d}.csv",
        f"CL_trades_{trade_date.year:04d}-{trade_date.month:02d}.csv",
    }


def export_from_trades_csv(
    trades_root: Path,
    trade_date: datetime.date,
    out: Path,
) -> dict | None:
    want = _months_for_session(trade_date)
    names = [n for n in _month_csv_names(trades_root) if n in want]
    if not names:
        return None
    rows = 0
    contracts = 0
    out.parent.mkdir(parents=True, exist_ok=True)
    wrote_header = False
    with open(out, "w", newline="") as fh:
        if trades_root.suffix == ".zip":
            zf = zipfile.ZipFile(trades_root)
            sources = [(zf.open(name), name) for name in names]
        else:
            zf = None
            base = trades_root / "csv" if (trades_root / "csv").is_dir() else trades_root
            sources = [(open(base / name), name) for name in names]
        try:
            for src, _name in sources:
                with src:
                    for chunk in pd.read_csv(src, chunksize=500_000):
                        m = _session_mask(chunk["ts_event"], trade_date)
                        if not m.any():
                            continue
                        part = chunk.loc[m, COLS]
                        part.to_csv(fh, index=False, header=not wrote_header)
                        wrote_header = True
                        rows += len(part)
                        contracts += int(part["size"].sum())
        finally:
            if zf is not None:
                zf.close()
    if contracts < MIN_CONTRACTS:
        out.unlink(missing_ok=True)
        return None
    inst = int(pd.read_csv(out, usecols=["instrument_id"]).iloc[0, 0])
    return {"rows": rows, "contracts": contracts, "instrument": inst, "symbol": "CL.v.0", "share": 1.0}


def trade_dates_for_trades_batch(trades_root: Path) -> list[datetime.date]:
    """Weekdays in span covered by monthly trade files."""
    names = _month_csv_names(trades_root)
    if not names:
        return []
    months = []
    for name in names:
        m = re.search(r"CL_trades_(\d{4}-\d{2})", name)
        if m:
            months.append(datetime.date.fromisoformat(f"{m.group(1)}-01"))
    if not months:
        return []
    start = min(months)
    end = max(months)
    end = datetime.date(end.year + (end.month // 12), ((end.month % 12) + 1), 1) - datetime.timedelta(days=1)
    d = start
    out: list[datetime.date] = []
    while d <= end:
        if d.weekday() < 5:
            out.append(d)
        d += datetime.timedelta(days=1)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", required=True, help="CME trade date YYYY-MM-DD")
    ap.add_argument("--mbo-month", type=Path, help=".../YYYY-MM_CLv0_continuous")
    ap.add_argument("--trades-root", type=Path, help="trades zip or month dir")
    ap.add_argument("-o", "--out", type=Path, required=True)
    args = ap.parse_args()
    trade_date = datetime.date.fromisoformat(args.date)
    if args.mbo_month:
        meta = export_from_mbo(mbo_source(args.mbo_month.resolve()), trade_date, args.out)
    elif args.trades_root:
        meta = export_from_trades_csv(args.trades_root.resolve(), trade_date, args.out)
    else:
        ap.error("need --mbo-month or --trades-root")
    if meta is None:
        print(f"{trade_date}: skip (thin or mixed)", file=sys.stderr)
        return 1
    print(
        f"{trade_date}: {meta['rows']:,} prints  {meta['contracts']:,} contracts  "
        f"{meta['symbol']} share={meta['share']:.2f} -> {args.out}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
