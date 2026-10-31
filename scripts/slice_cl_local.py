#!/usr/bin/env python3
"""Slice CL DBN files already on disk — no Databento API, no extra cost."""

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

RAW = ROOT / "data" / "raw" / "cl"
DEFAULT_SOURCES: dict[str, Path] = {
    "mbo": RAW / "cl_mbo.dbn.zst",
    "statistics": RAW / "cl_statistics.dbn.zst",
    "status": RAW / "cl_status.dbn.zst",
    "definition": RAW / "cl_definition.dbn.zst",
}


def _parse_et_datetime(value: str) -> datetime:
    value = value.strip()
    tz = ZoneInfo("America/New_York")
    if " " in value:
        return datetime.strptime(value, "%Y-%m-%d %H:%M").replace(tzinfo=tz)
    return datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=tz)


def _record_ts(rec: object) -> int | None:
    ts = getattr(rec, "ts_event", None)
    if ts is None:
        return None
    return int(ts)


def _write_slice(
    src: Path,
    dst: Path,
    *,
    start_ns: int,
    end_ns: int,
    time_filter: bool,
) -> int:
    store = db.DBNStore.from_file(src)
    count = 0
    with tempfile.NamedTemporaryFile(suffix=".dbn", delete=False) as tmp:
        tmp_path = Path(tmp.name)
        with tmp_path.open("wb") as out:
            out.write(store.metadata.encode())
            for rec in store:
                if time_filter:
                    ts = _record_ts(rec)
                    if ts is None:
                        continue
                    if ts < start_ns:
                        continue
                    if ts >= end_ns:
                        break
                out.write(bytes(rec))
                count += 1
        with tmp_path.open("r+b") as fh:
            update_encoded_metadata(fh, start=start_ns, end=end_ns)
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(zstandard.compress(tmp_path.read_bytes()))
        tmp_path.unlink(missing_ok=True)
    return count


def slice_local(
    *,
    start_et: datetime,
    end_et: datetime,
    out_dir: Path,
    sources: dict[str, Path] | None = None,
) -> dict:
    if end_et <= start_et:
        raise ValueError("--end must be after --start")

    start_utc = start_et.astimezone(ZoneInfo("UTC"))
    end_utc = end_et.astimezone(ZoneInfo("UTC"))
    start_ns = int(start_utc.timestamp() * 1_000_000_000)
    end_ns = int(end_utc.timestamp() * 1_000_000_000)

    src_map = sources or DEFAULT_SOURCES
    out_dir.mkdir(parents=True, exist_ok=True)

    manifest: dict = {
        "source": "local",
        "cost_usd": 0.0,
        "start_et": start_et.isoformat(),
        "end_et": end_et.isoformat(),
        "start_utc": start_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "end_utc": end_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "owned_range_utc": "2026-08-25T00:00:00Z -> 2026-08-27T00:00:00Z",
        "schemas": [],
    }

    print(f"Slice (ET):  {start_et} -> {end_et}")
    print(f"Slice (UTC): {manifest['start_utc']} -> {manifest['end_utc']}")
    print(f"Output dir:  {out_dir}\n")

    for schema, src in src_map.items():
        if not src.exists():
            print(f"  skip {schema}: missing {src}")
            continue

        owned = db.DBNStore.from_file(src).metadata
        owned_start = int(owned.start)
        owned_end = int(owned.end) if owned.end is not None else owned_start
        if start_ns < owned_start or end_ns > owned_end:
            raise SystemExit(
                f"{schema}: slice outside owned file range.\n"
                f"  owned UTC: {owned_start} -> {owned_end}\n"
                f"  requested: {start_ns} -> {end_ns}\n"
                "Use scripts/fetch_cl_slice.py only for data you never downloaded."
            )

        out_path = out_dir / f"{schema}.dbn.zst"
        if schema == "definition":
            shutil.copy2(src, out_path)
            records = sum(1 for _ in db.DBNStore.from_file(out_path))
            note = "reference file copied whole (not time-filtered)"
        else:
            records = _write_slice(
                src,
                out_path,
                start_ns=start_ns,
                end_ns=end_ns,
                time_filter=True,
            )
            note = "time-filtered from local DBN"

        size = out_path.stat().st_size
        entry = {
            "schema": schema,
            "source": str(src),
            "path": str(out_path),
            "bytes": size,
            "records": records,
            "note": note,
        }
        manifest["schemas"].append(entry)
        print(f"  {schema:12} {records:>9,} records  {size:>10,} bytes  -> {out_path.name}")

    manifest_path = out_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"\nManifest: {manifest_path}")
    print("Cost: $0.00 (local slice)")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Slice CL DBN files you already downloaded (no API charges)."
    )
    parser.add_argument("--date", required=True, help="Date in US/Eastern (YYYY-MM-DD)")
    parser.add_argument("--start", required=True, help="Start time HH:MM US/Eastern")
    parser.add_argument("--end", required=True, help="End time HH:MM US/Eastern")
    parser.add_argument("--out-dir", type=Path, default=None)
    args = parser.parse_args()

    start_et = _parse_et_datetime(f"{args.date} {args.start}")
    end_et = _parse_et_datetime(f"{args.date} {args.end}")
    slug = f"{args.date}_{args.start.replace(':', '')}-{args.end.replace(':', '')}_et"
    out_dir = args.out_dir or (RAW / "slices" / slug)
    slice_local(start_et=start_et, end_et=end_et, out_dir=out_dir)


if __name__ == "__main__":
    main()
