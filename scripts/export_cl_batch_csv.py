#!/usr/bin/env python3
"""Time-slice CL batch DBN (all outrights) and export each schema to CSV.

Uses data already downloaded under data/raw/cl/months/ — no API charges.

Example:

    .venv/bin/python scripts/export_cl_batch_csv.py \\
        --date 2026-08-25 --start 11:05 --end 13:05 \\
        --month-dir data/raw/cl/months/2026-08_all-outrights_et
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import databento as db
import zstandard
from databento_dbn import update_encoded_metadata

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SCHEMAS = ("mbo", "status", "statistics", "definition")


def _parse_et_datetime(value: str) -> datetime:
    value = value.strip()
    tz = ZoneInfo("America/New_York")
    if " " in value:
        return datetime.strptime(value, "%Y-%m-%d %H:%M").replace(tzinfo=tz)
    return datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=tz)


def _record_ts(rec: object) -> int | None:
    ts = getattr(rec, "ts_event", None)
    return int(ts) if ts is not None else None


def _day_file(batch_dir: Path, schema: str, yyyymmdd: str) -> Path:
    suffix = "mbo.dbn.zst" if schema == "mbo" else f"{schema}.dbn.zst"
    name = f"glbx-mdp3-{yyyymmdd}.{suffix}"
    matches = sorted((batch_dir / schema).glob(f"*/{name}"))
    if not matches:
        raise FileNotFoundError(f"No {schema} file for {yyyymmdd} under {batch_dir / schema}")
    return matches[0]


def _slice_dbn(
    src: Path,
    dst: Path,
    *,
    start_ns: int,
    end_ns: int,
    keep_ids: set[int] | None = None,
) -> int:
    store = db.DBNStore.from_file(src)
    count = 0
    with tempfile.NamedTemporaryFile(suffix=".dbn", delete=False) as tmp:
        tmp_path = Path(tmp.name)
        with tmp_path.open("wb") as out:
            out.write(store.metadata.encode())
            for rec in store:
                ts = _record_ts(rec)
                if ts is None:
                    continue
                if ts < start_ns:
                    continue
                if ts >= end_ns:
                    break
                if keep_ids is not None:
                    iid = getattr(rec, "instrument_id", None)
                    if iid is None or int(iid) not in keep_ids:
                        continue
                out.write(bytes(rec))
                count += 1
        with tmp_path.open("r+b") as fh:
            update_encoded_metadata(fh, start=start_ns, end=end_ns)
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(zstandard.compress(tmp_path.read_bytes()))
        tmp_path.unlink(missing_ok=True)
    return count


def export_csv(
    *,
    start_et: datetime,
    end_et: datetime,
    month_dir: Path,
    out_dir: Path,
    tz_label: str = "ET",
    keep_ids: set[int] | None = None,
) -> dict:
    if end_et <= start_et:
        raise ValueError("--end must be after --start")

    batch_dir = month_dir / "batch"
    if not batch_dir.is_dir():
        raise FileNotFoundError(f"Missing batch dir: {batch_dir}")

    start_utc = start_et.astimezone(ZoneInfo("UTC"))
    end_utc = end_et.astimezone(ZoneInfo("UTC"))
    start_ns = int(start_utc.timestamp() * 1_000_000_000)
    end_ns = int(end_utc.timestamp() * 1_000_000_000)
    yyyymmdd = start_et.strftime("%Y%m%d")

    out_dir.mkdir(parents=True, exist_ok=True)
    manifest: dict = {
        "source": "local_batch_slice",
        "cost_usd": 0.0,
        "symbols": "CL.FUT (all outrights)" if not keep_ids else f"instrument_id in {sorted(keep_ids)}",
        "time_zone": tz_label,
        "start_local": start_et.isoformat(),
        "end_local": end_et.isoformat(),
        "start_utc": start_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "end_utc": end_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "schemas": [],
    }

    print(f"Slice ({tz_label}): {start_et} -> {end_et}")
    print(f"Slice (UTC): {manifest['start_utc']} -> {manifest['end_utc']}")
    print(f"Batch:       {batch_dir}")
    print(f"Output:      {out_dir}\n")

    for schema in SCHEMAS:
        src = _day_file(batch_dir, schema, yyyymmdd)
        dbn_slice = out_dir / f"{schema}.dbn.zst"
        csv_path = out_dir / f"{schema}.csv"

        if schema == "definition":
            shutil.copy2(src, dbn_slice)
            store = db.DBNStore.from_file(dbn_slice)
            if keep_ids is not None:
                df = store.to_df()
                df = df[df["instrument_id"].isin(keep_ids)]
                df.to_csv(csv_path, index=False)
                records = len(df)
                note = "definition filtered to --keep instrument(s)"
            else:
                records = sum(1 for _ in store)
                store.to_csv(csv_path)
                note = "full-day definition (not time-filtered)"
        else:
            records = _slice_dbn(
                src, dbn_slice, start_ns=start_ns, end_ns=end_ns, keep_ids=keep_ids
            )
            note = "time-filtered from batch daily DBN"
            if keep_ids:
                note += f"; instrument_id in {sorted(keep_ids)}"
            db.DBNStore.from_file(dbn_slice).to_csv(csv_path)

        csv_size = csv_path.stat().st_size
        print(
            f"  {schema:12} {records:>9,} records  -> {csv_path.name}  ({csv_size:,} bytes)",
            flush=True,
        )

        manifest["schemas"].append(
            {
                "schema": schema,
                "source": str(src),
                "dbn_slice": str(dbn_slice),
                "csv": str(csv_path),
                "records": records,
                "csv_bytes": csv_size,
                "note": note,
            }
        )

    manifest_path = out_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"\nManifest: {manifest_path}")
    print("Cost: $0.00 (local slice from owned batch)")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Slice CL.FUT batch DBN to CSV (no API cost)."
    )
    parser.add_argument("--date", required=True, help="YYYY-MM-DD")
    parser.add_argument("--start", required=True, help="HH:MM")
    parser.add_argument("--end", required=True, help="HH:MM")
    parser.add_argument(
        "--utc",
        action="store_true",
        help="Interpret --date/--start/--end as UTC (default: US/Eastern)",
    )
    parser.add_argument(
        "--month-dir",
        type=Path,
        default=ROOT / "data/raw/cl/months/2026-08_all-outrights_et",
        help="Month folder containing batch/ (default: Aug 2026 all-outrights)",
    )
    parser.add_argument(
        "--keep",
        help="Comma-separated instrument_id(s) only (e.g. 716552 for CLV6)",
    )
    parser.add_argument("--out-dir", type=Path, default=None)
    args = parser.parse_args()

    tz = ZoneInfo("UTC") if args.utc else ZoneInfo("America/New_York")
    tz_label = "UTC" if args.utc else "ET"
    start_et = datetime.strptime(f"{args.date} {args.start}", "%Y-%m-%d %H:%M").replace(tzinfo=tz)
    end_et = datetime.strptime(f"{args.date} {args.end}", "%Y-%m-%d %H:%M").replace(tzinfo=tz)
    keep_ids = {int(x) for x in args.keep.split(",")} if args.keep else None
    tag = f"_keep{args.keep.replace(',', '-')}" if args.keep else ""
    slug = (
        f"{args.date}_{args.start.replace(':', '')}-{args.end.replace(':', '')}"
        f"_{'utc' if args.utc else 'et'}{tag}_csv"
    )
    out_dir = args.out_dir or (args.month_dir / "exports" / slug)
    export_csv(
        start_et=start_et,
        end_et=end_et,
        month_dir=args.month_dir,
        out_dir=out_dir,
        tz_label=tz_label,
        keep_ids=keep_ids,
    )


if __name__ == "__main__":
    main()
