#!/usr/bin/env python3
"""Quote / submit / wait / download CL GLBX batch jobs.

Shows in the Databento download hub. Use for large MBO pulls (month+).

Examples:

    # All outrights (August-style)
    .venv/bin/python scripts/order_cl_batch.py --month 2026-08 --quote

    # Front month by volume (continuous)
    .venv/bin/python scripts/order_cl_batch.py --month 2022-03 --continuous CL.v.0 --quote
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import databento as db

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pipeline.env import load_project_env
from pipeline.order_batch import (
    DATASET,
    _client,
    _download_jobs,
    _get_cost_with_retry,
    _schema_end,
    _submit_job,
)

FUT_PARENT = "CL.FUT"
ROLL_CODES = {"calendar": "c", "volume": "v", "oi": "n"}


def _schema_list(continuous: str | None) -> tuple[tuple[str, str, str], ...]:
    if continuous:
        return (
            ("mbo", continuous, "continuous"),
            ("status", continuous, "continuous"),
            ("statistics", continuous, "continuous"),
            ("definition", FUT_PARENT, "parent"),
        )
    return (
        ("mbo", FUT_PARENT, "parent"),
        ("status", FUT_PARENT, "parent"),
        ("statistics", FUT_PARENT, "parent"),
        ("definition", FUT_PARENT, "parent"),
    )


def _month_window(month: str) -> tuple[str, str]:
    y, m = map(int, month.split("-"))
    tz = ZoneInfo("America/New_York")
    start_et = datetime(y, m, 1, 0, 0, tzinfo=tz)
    end_m, end_y = (m + 1, y) if m < 12 else (1, y + 1)
    end_et = datetime(end_y, end_m, 1, 0, 0, tzinfo=tz)
    start_iso = start_et.astimezone(ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%M:%S") + "Z"
    end_iso = end_et.astimezone(ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%M:%S") + "Z"
    return start_iso, end_iso


def _wait_for_jobs(client: db.Historical, job_ids: list[str], poll_sec: float = 30.0) -> None:
    pending = set(job_ids)
    while pending:
        for jid in list(pending):
            detail = client.batch.get_job_details(jid)
            state = detail.get("state", "unknown")
            schema = detail.get("schema", "?")
            print(f"  {schema:12} {jid}  {state}", flush=True)
            if state == "done":
                pending.discard(jid)
            elif state in ("expired", "failed"):
                raise RuntimeError(f"batch job {jid} ({schema}) ended: {state}")
        if pending:
            print(f"  … {len(pending)} job(s) still running (poll every {int(poll_sec)}s)", flush=True)
            time.sleep(poll_sec)


def _load_jobs(manifest_path: Path) -> list[dict]:
    if not manifest_path.exists():
        raise SystemExit(f"No jobs file: {manifest_path} — run with --submit first")
    return json.loads(manifest_path.read_text(encoding="utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser(description="CL GLBX Databento batch jobs")
    parser.add_argument("--month", required=True, help="Calendar month ET, e.g. 2022-03")
    parser.add_argument(
        "--continuous",
        metavar="SYM",
        help="Continuous symbol, e.g. CL.v.0 (volume front), CL.c.0 (calendar), CL.n.0 (OI)",
    )
    parser.add_argument(
        "--roll",
        choices=tuple(ROLL_CODES),
        help="Shorthand: build CL.[roll].0 (use instead of --continuous)",
    )
    parser.add_argument("--start", help="Override start ISO (instead of --month)")
    parser.add_argument("--end", help="Override exclusive end ISO (instead of --month)")
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=None,
        help="Batch download root (default: data/raw/cl/months/<slug>/batch)",
    )
    parser.add_argument("--split", default="day", choices=("day", "week", "month"))
    parser.add_argument("--quote", action="store_true")
    parser.add_argument("--submit", action="store_true")
    parser.add_argument("--wait", action="store_true", help="Poll until all jobs are done")
    parser.add_argument("--download", action="store_true", help="Download completed jobs to --out-dir")
    parser.add_argument("--download-workers", type=int, default=6)
    args = parser.parse_args()

    if not any((args.quote, args.submit, args.wait, args.download)):
        parser.error("Pick at least one of --quote, --submit, --wait, --download")

    if args.continuous and args.roll:
        parser.error("Use --continuous or --roll, not both")

    continuous = args.continuous
    if args.roll:
        continuous = f"CL.{ROLL_CODES[args.roll]}.0"

    if args.start and args.end:
        start, end = args.start, args.end
    else:
        start, end = _month_window(args.month)

    if continuous:
        slug = f"{args.month}_{continuous.replace('.', '')}_continuous"
    else:
        slug = f"{args.month}_all-outrights"

    schemas = _schema_list(continuous)
    month_dir = ROOT / "data" / "raw" / "cl" / "months" / slug
    batch_dir = args.out_dir or (month_dir / "batch")
    manifest_path = month_dir / "batch_jobs.json"

    load_project_env()
    client = _client()

    label = continuous or "CL.FUT all outrights"
    print(f"{label}  [{start}, {end})")
    print(f"Jobs manifest: {manifest_path}")
    print(f"Download dir:  {batch_dir}\n")

    if args.quote:
        total = 0.0
        for schema, sym, stype in schemas:
            schema_end = _schema_end(client, schema, end)
            cost = _get_cost_with_retry(
                client,
                schema=schema,
                symbols=sym,
                stype_in=stype,
                start=start,
                end=schema_end,
            )
            total += cost
            tag = "  *** large ***" if schema == "mbo" else ""
            print(f"  {schema:12} {sym:8}  ${cost:,.2f}{tag}")
        print(f"\n  {'TOTAL':12}          ${total:,.2f}")
        return 0

    submitted: list[dict] = []
    if args.submit:
        for schema, sym, stype in schemas:
            job = _submit_job(
                client,
                schema=schema,
                start=start,
                end=end,
                symbols=sym,
                stype_in=stype,
                split_duration=args.split,
                encoding="dbn",
            )
            submitted.append(job)
            print(f"submitted {schema:12}  id={job['id']}  (see Databento download hub)")

        prior: list[dict] = []
        if manifest_path.exists():
            prior = json.loads(manifest_path.read_text(encoding="utf-8"))
        replaced = {j.get("schema") for j in submitted}
        kept = [j for j in prior if j.get("schema") not in replaced]
        merged = kept + submitted
        month_dir.mkdir(parents=True, exist_ok=True)
        manifest_path.write_text(json.dumps(merged, indent=2), encoding="utf-8")
        print(f"\nmanifest: {manifest_path}")

    jobs = submitted if submitted else _load_jobs(manifest_path)

    if args.wait and jobs:
        print("\nwaiting for batch jobs (hub + status below)...")
        _wait_for_jobs(client, [j["id"] for j in jobs])

    if args.download and jobs:
        print(f"\ndownloading to {batch_dir}...")
        _download_jobs(client, jobs, batch_dir, workers=args.download_workers)
        print("\nMBO daily files (chronological):")
        mbo_dirs = sorted((batch_dir / "mbo").glob("*/")) if (batch_dir / "mbo").exists() else []
        for d in mbo_dirs[:1]:
            files = sorted(d.rglob("*.dbn.zst"))
            print(f"  {len(files)} file(s) under {d}")
            if files:
                print(f"  first: {files[0].name}")
                print(f"  last:  {files[-1].name}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
