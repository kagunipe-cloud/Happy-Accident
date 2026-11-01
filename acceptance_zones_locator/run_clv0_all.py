#!/usr/bin/env python3
"""Run mci acceptance scan on every CL.v.0 session we have."""
from __future__ import annotations

import argparse
import csv
import datetime
import json
import subprocess
import sys
import time
from dataclasses import dataclass, asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from export_session import (  # noqa: E402
    export_from_mbo,
    export_from_trades_csv,
    list_mbo_trade_dates,
    mbo_source,
    trade_dates_for_trades_batch,
)
from prep_segment import prep_trades  # noqa: E402

MONTHS = ROOT / "data/raw/cl/months"
OUT_ROOT = ROOT / "out/mci_clv0"


@dataclass
class Job:
    session: str
    source: str
    kind: str  # mbo | trades


def discover_jobs() -> list[Job]:
    jobs: list[Job] = []
    for month_dir in sorted(MONTHS.glob("*CLv0*")):
        if month_dir.suffix == ".zip" or not month_dir.is_dir():
            continue
        name = month_dir.name
        if "trades" in name:
            zip_path = month_dir.parent / f"{name}.zip"
            root = zip_path if zip_path.is_file() else month_dir
            for d in trade_dates_for_trades_batch(root):
                jobs.append(Job(d.isoformat(), str(root), "trades"))
            continue
        if not (month_dir / "batch/mbo").exists():
            continue
        try:
            src = mbo_source(month_dir)
        except FileNotFoundError:
            continue
        for d in list_mbo_trade_dates(src):
            jobs.append(Job(d.isoformat(), name, "mbo"))
    # de-dupe: prefer trades over mbo for the same date; between trades pulls, the later
    # (newer) month dir wins, since an older pull's month files can stop before month end.
    by_date: dict[str, Job] = {}
    for j in jobs:
        prev = by_date.get(j.session)
        if prev is None or j.kind == "trades":
            by_date[j.session] = j
    return [by_date[k] for k in sorted(by_date)]


def ensure_mci() -> Path:
    exe = HERE / "mci"
    src = HERE / "mci.c"
    if exe.exists():
        kind = subprocess.run(["file", "-b", str(exe)], capture_output=True, text=True).stdout
        if "Mach-O" not in kind and "ELF" not in kind:
            exe.unlink()
    if not exe.exists() or exe.stat().st_mtime < src.stat().st_mtime:
        subprocess.run(["cc", "-O2", "-o", str(exe), str(src)], check=True)
    return exe


def load_completed(out_dir: Path) -> list[dict]:
    rows: list[dict] = []
    root = out_dir / "sessions"
    if not root.is_dir():
        return rows
    for meta_path in sorted(root.glob("*/meta.json")):
        try:
            rows.append(json.loads(meta_path.read_text()))
        except json.JSONDecodeError:
            continue
    return rows


def rebuild_index(out_dir: Path) -> None:
    rows = load_completed(out_dir)
    write_index(rows, out_dir)


FAIL_FIELDS = ["session", "kind", "source", "error"]


def load_failed(out_dir: Path) -> set[str]:
    path = out_dir / "failures.csv"
    if not path.is_file():
        return set()
    with open(path, newline="") as fh:
        return {row["session"] for row in csv.DictReader(fh)}


def record_failure(out_dir: Path, job: Job, error: str) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "failures.csv"
    write_header = not path.exists() or path.stat().st_size == 0
    with open(path, "a", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FAIL_FIELDS)
        if write_header:
            w.writeheader()
        w.writerow({"session": job.session, "kind": job.kind, "source": job.source, "error": error})


def clean_partial(session_dir: Path) -> None:
    """Drop a crashed session so the next run starts clean."""
    if (session_dir / "meta.json").exists():
        return
    for name in ("z_all.csv", "z_30pct.csv", "p.bin", "cum.bin", "trades.csv"):
        (session_dir / name).unlink(missing_ok=True)


def run_session(job: Job, out_dir: Path, *, keep_trades: bool) -> dict | None:
    session_dir = out_dir / "sessions" / job.session
    meta_path = session_dir / "meta.json"
    if meta_path.exists():
        return json.loads(meta_path.read_text())

    clean_partial(session_dir)
    session_dir.mkdir(parents=True, exist_ok=True)
    trades_path = session_dir / "trades.csv"
    t0 = time.time()

    if job.kind == "mbo":
        month_dir = MONTHS / job.source
        exp = export_from_mbo(mbo_source(month_dir), datetime.date.fromisoformat(job.session), trades_path)
    else:
        exp = export_from_trades_csv(Path(job.source), datetime.date.fromisoformat(job.session), trades_path)
    if exp is None:
        return None

    seg = prep_trades(trades_path, session_dir)
    floor_30 = int(seg["contracts"] * 0.30)
    mci = ensure_mci()

    print("    export+prep done, running mci (z_all) ...", flush=True)
    subprocess.run(
        [str(mci), "0", str(session_dir / "z_all.csv")],
        cwd=session_dir,
        check=True,
        timeout=600,
    )
    print("    mci z_all done, running mci (z_30pct) ...", flush=True)
    subprocess.run(
        [str(mci), str(floor_30), str(session_dir / "z_30pct.csv")],
        cwd=session_dir,
        check=True,
        timeout=600,
    )

    z_all = sum(1 for _ in open(session_dir / "z_all.csv")) - 1
    z_30 = sum(1 for _ in open(session_dir / "z_30pct.csv")) - 1

    (session_dir / "p.bin").unlink(missing_ok=True)
    (session_dir / "cum.bin").unlink(missing_ok=True)
    if not keep_trades:
        trades_path.unlink(missing_ok=True)

    meta = {
        "session": job.session,
        "source": job.source,
        "kind": job.kind,
        "prints": seg["prints"],
        "contracts": seg["contracts"],
        "p_min": seg["p_min"],
        "p_max": seg["p_max"],
        "floor_30pct": floor_30,
        "zones_all": z_all,
        "zones_30pct": z_30,
        "seconds": round(time.time() - t0, 1),
        **exp,
    }
    meta_path.write_text(json.dumps(meta, indent=2))
    return meta


def write_index(rows: list[dict], out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    index = out_dir / "index.csv"
    fields = [
        "session", "kind", "source", "prints", "contracts", "p_min", "p_max",
        "floor_30pct", "zones_all", "zones_30pct", "seconds",
    ]
    with open(index, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for r in sorted(rows, key=lambda x: x["session"]):
            w.writerow(r)
    print(f"\nWrote {index}  ({len(rows)} sessions)")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=OUT_ROOT)
    ap.add_argument("--keep-trades", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--from-date", default="")
    ap.add_argument("--to-date", default="")
    ap.add_argument("--mbo-only", action="store_true")
    ap.add_argument("--trades-only", action="store_true")
    ap.add_argument("--rebuild-index", action="store_true", help="rebuild index.csv from meta.json only")
    args = ap.parse_args()

    if args.rebuild_index:
        rebuild_index(args.out)
        return 0

    jobs = discover_jobs()
    if args.mbo_only:
        jobs = [j for j in jobs if j.kind == "mbo"]
    if args.trades_only:
        jobs = [j for j in jobs if j.kind == "trades"]
    if args.from_date:
        jobs = [j for j in jobs if j.session >= args.from_date]
    if args.to_date:
        jobs = [j for j in jobs if j.session <= args.to_date]
    if args.limit:
        jobs = jobs[: args.limit]

    print(f"CL.v.0 mci batch: {len(jobs)} sessions -> {args.out}")
    done = {m["session"] for m in load_completed(args.out)}
    failed = load_failed(args.out)
    print(f"  already complete: {len(done)}")
    if failed:
        print(f"  previously failed (will skip): {len(failed)}")
    ensure_mci()

    rows = load_completed(args.out)
    n_fail = 0
    for i, job in enumerate(jobs, 1):
        if job.session in done:
            print(f"[{i}/{len(jobs)}] {job.session} cached", flush=True)
            continue
        if job.session in failed:
            print(f"[{i}/{len(jobs)}] {job.session} failed (cached skip)", flush=True)
            continue
        print(f"[{i}/{len(jobs)}] {job.session} ({job.kind}) ...", flush=True)
        try:
            meta = run_session(job, args.out, keep_trades=args.keep_trades)
        except subprocess.TimeoutExpired:
            clean_partial(args.out / "sessions" / job.session)
            record_failure(args.out, job, "mci timeout")
            failed.add(job.session)
            n_fail += 1
            print("  FAILED (mci timeout)", flush=True)
            continue
        except subprocess.CalledProcessError as exc:
            clean_partial(args.out / "sessions" / job.session)
            record_failure(args.out, job, str(exc))
            failed.add(job.session)
            n_fail += 1
            print(f"  FAILED ({exc})", flush=True)
            continue
        except Exception as exc:
            clean_partial(args.out / "sessions" / job.session)
            record_failure(args.out, job, f"{type(exc).__name__}: {exc}")
            failed.add(job.session)
            n_fail += 1
            print(f"  FAILED ({type(exc).__name__}: {exc})", flush=True)
            continue
        if meta:
            if job.session not in done:
                rows.append(meta)
                done.add(job.session)
            print(
                f"  {meta['contracts']:,} contracts  zones={meta['zones_all']}/{meta['zones_30pct']}  "
                f"{meta['p_min']:.2f}-{meta['p_max']:.2f}  {meta['seconds']}s",
                flush=True,
            )
        else:
            print("  skip", flush=True)

    rebuild_index(args.out)
    if n_fail:
        print(f"\nRecorded {n_fail} new failure(s) -> {args.out / 'failures.csv'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
