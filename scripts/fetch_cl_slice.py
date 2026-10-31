#!/usr/bin/env python3
"""Fetch a CL GLBX time slice from Databento (all core schemas, native DBN).

WARNING: This hits the Historical API and costs money. If you already downloaded
the parent range into data/raw/cl/cl_*.dbn.zst, use scripts/slice_cl_local.py instead.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import databento as db

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pipeline.env import load_project_env

DATASET = "GLBX.MDP3"
FUT_PARENT = "CL.FUT"
SINGLE_CONTRACT_SCHEMAS: tuple[tuple[str, str, str], ...] = (
    ("mbo", "CLV6", "raw_symbol"),
    ("status", "CLV6", "raw_symbol"),
    ("statistics", "CLV6", "raw_symbol"),
    ("definition", FUT_PARENT, "parent"),
)
ALL_OUTRIGHT_SCHEMAS: tuple[tuple[str, str, str], ...] = (
    ("mbo", FUT_PARENT, "parent"),
    ("status", FUT_PARENT, "parent"),
    ("statistics", FUT_PARENT, "parent"),
    ("definition", FUT_PARENT, "parent"),
)


def _client() -> db.Historical:
    load_project_env()
    key = os.environ.get("DATABENTO_API_KEY")
    if not key:
        raise SystemExit("Set DATABENTO_API_KEY in .env")
    return db.Historical(key)


def _parse_et_datetime(value: str) -> datetime:
    """Parse YYYY-MM-DD or YYYY-MM-DD HH:MM in US/Eastern."""
    value = value.strip()
    tz = ZoneInfo("America/New_York")
    if " " in value:
        return datetime.strptime(value, "%Y-%m-%d %H:%M").replace(tzinfo=tz)
    return datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=tz)


def fetch_slice(
    *,
    start_et: datetime,
    end_et: datetime,
    out_dir: Path,
    quote_only: bool = False,
    schemas: tuple[tuple[str, str, str], ...] | None = None,
) -> dict:
    start_utc = start_et.astimezone(ZoneInfo("UTC"))
    end_utc = end_et.astimezone(ZoneInfo("UTC"))
    start_iso = start_utc.strftime("%Y-%m-%dT%H:%M:%S") + "Z"
    end_iso = end_utc.strftime("%Y-%m-%dT%H:%M:%S") + "Z"

    client = _client()
    out_dir.mkdir(parents=True, exist_ok=True)

    manifest: dict = {
        "dataset": DATASET,
        "start_et": start_et.isoformat(),
        "end_et": end_et.isoformat(),
        "start_utc": start_iso,
        "end_utc": end_iso,
        "schemas": [],
    }

    print(f"Slice (ET):  {start_et} -> {end_et}")
    print(f"Slice (UTC): {start_iso} -> {end_iso}")
    print(f"Output dir:  {out_dir}\n")

    schema_list = schemas or SINGLE_CONTRACT_SCHEMAS
    total_cost = 0.0
    for schema, sym, stype in schema_list:
        cost = float(
            client.metadata.get_cost(
                dataset=DATASET,
                symbols=sym,
                schema=schema,
                start=start_iso,
                end=end_iso,
                stype_in=stype,
            )
        )
        total_cost += cost
        out_path = out_dir / f"{schema}.dbn.zst"
        entry = {
            "schema": schema,
            "symbols": sym,
            "stype_in": stype,
            "cost_usd": cost,
            "path": str(out_path),
        }
        manifest["schemas"].append(entry)
        print(f"  {schema:12} {sym:8} {stype:10}  ${cost:.4f}  -> {out_path.name}")

        if quote_only:
            continue

        print(f"    downloading -> {out_path.name} (watch size: ls -lah {out_path})", flush=True)
        # Stream straight to disk so the .dbn.zst grows while downloading (visible progress).
        client.timeseries.get_range(
            dataset=DATASET,
            schema=schema,
            symbols=sym,
            stype_in=stype,
            start=start_iso,
            end=end_iso,
            path=out_path,
        )

        size = out_path.stat().st_size
        store = db.DBNStore.from_file(out_path)
        n = sum(1 for _ in store)
        entry["bytes"] = size
        entry["records"] = n
        print(f"    downloaded {size:,} bytes, {n:,} records")

    manifest["total_cost_usd"] = total_cost
    manifest_path = out_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"\nTotal quoted cost: ${total_cost:.4f}")
    if quote_only:
        print("(quote only — no files downloaded)")
    else:
        print(f"Manifest: {manifest_path}")
    return manifest


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description="Download a CL Databento slice as native DBN.")
    parser.add_argument("--date", default="2026-08-28", help="Start date in US/Eastern (YYYY-MM-DD)")
    parser.add_argument("--to-date", default=None, help="End date YYYY-MM-DD (exclusive midnight ET)")
    parser.add_argument("--start", default="04:30", help="Start time HH:MM US/Eastern")
    parser.add_argument("--end", default="06:30", help="End time HH:MM US/Eastern (same-day slices)")
    parser.add_argument(
        "--month",
        default=None,
        help="Shorthand for full calendar month ET, e.g. 2026-08 (sets --date/--to-date)",
    )
    parser.add_argument(
        "--all-outrights",
        action="store_true",
        help="Use CL.FUT parent for all schemas (all outright contracts, rolls included)",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=None,
        help="Output directory (default: data/raw/cl/slices/<date>_<start>-<end>_et)",
    )
    parser.add_argument("--quote", action="store_true", help="Quote cost only")
    args = parser.parse_args()

    if args.month:
        y, m = map(int, args.month.split("-"))
        start_et = datetime(y, m, 1, 0, 0, tzinfo=ZoneInfo("America/New_York"))
        end_m = m + 1
        end_y = y
        if end_m == 13:
            end_m, end_y = 1, y + 1
        end_et = datetime(end_y, end_m, 1, 0, 0, tzinfo=ZoneInfo("America/New_York"))
        slug = f"{args.month}_all-outrights_et" if args.all_outrights else f"{args.month}_et"
    else:
        start_et = _parse_et_datetime(f"{args.date} {args.start}")
        if args.to_date:
            end_et = _parse_et_datetime(args.to_date)
        else:
            end_et = _parse_et_datetime(f"{args.date} {args.end}")
        slug = f"{args.date}_{args.start.replace(':', '')}-{args.end.replace(':', '')}_et"
        if args.to_date:
            slug = f"{args.date}_to_{args.to_date}_et"

    if end_et <= start_et:
        raise SystemExit("End must be after start")

    schemas = ALL_OUTRIGHT_SCHEMAS if args.all_outrights else SINGLE_CONTRACT_SCHEMAS
    if args.all_outrights:
        slug = slug.replace("_et", "_all-outrights_et") if "_all-outrights" not in slug else slug

    out_dir = args.out_dir or (root / "data" / "raw" / "cl" / "months" / slug)
    fetch_slice(
        start_et=start_et,
        end_et=end_et,
        out_dir=out_dir,
        quote_only=args.quote,
        schemas=schemas,
    )


if __name__ == "__main__":
    main()
