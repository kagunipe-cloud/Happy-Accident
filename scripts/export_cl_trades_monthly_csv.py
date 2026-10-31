#!/usr/bin/env python3
"""Export CL batch trades DBN (daily files) to one CSV per calendar month."""

from __future__ import annotations

import argparse
import json
import re
import zipfile
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import databento as db

ROOT = Path(__file__).resolve().parents[1]
COLS = ["ts_event", "symbol", "instrument_id", "price", "size", "side"]
DAY_RE = re.compile(r"(\d{8})\.trades\.dbn")


def _month_key(path: Path) -> str:
    m = DAY_RE.search(path.name)
    if not m:
        raise ValueError(f"unexpected trades filename: {path.name}")
    ymd = m.group(1)
    return f"{ymd[:4]}-{ymd[4:6]}"


def export_monthly(month_dir: Path, out_dir: Path, zip_path: Path | None) -> dict:
    files = sorted(month_dir.glob("batch/trades/**/*.trades.dbn.zst"))
    if not files:
        raise FileNotFoundError(f"No trades DBN under {month_dir}/batch/trades")

    by_month: dict[str, list[Path]] = defaultdict(list)
    for p in files:
        by_month[_month_key(p)].append(p)

    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_months: list[dict] = []

    for month in sorted(by_month):
        csv_path = out_dir / f"CL_trades_{month}.csv"
        rows = 0
        header = True
        if csv_path.exists():
            csv_path.unlink()
        for day_path in by_month[month]:
            df = db.DBNStore.from_file(day_path).to_df()
            if df.empty:
                continue
            chunk = df[COLS]
            chunk.to_csv(csv_path, mode="a", header=header, index=False)
            header = False
            rows += len(chunk)
            print(f"  {month}  {day_path.name}: {len(chunk):,} rows", flush=True)
        size = csv_path.stat().st_size if csv_path.exists() else 0
        manifest_months.append(
            {
                "month": month,
                "csv": str(csv_path),
                "days": len(by_month[month]),
                "rows": rows,
                "bytes": size,
            }
        )
        print(f"  -> {csv_path.name}: {rows:,} rows, {size / 1e6:.1f} MB", flush=True)

    manifest = {
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "source": str(month_dir),
        "columns": COLS,
        "months": manifest_months,
        "total_rows": sum(m["rows"] for m in manifest_months),
        "total_bytes": sum(m["bytes"] for m in manifest_months),
    }
    manifest_path = out_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    if zip_path:
        zip_path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            for m in manifest_months:
                p = Path(m["csv"])
                zf.write(p, arcname=p.name)
            zf.write(manifest_path, arcname="manifest.json")
        manifest["zip"] = str(zip_path)
        manifest["zip_bytes"] = zip_path.stat().st_size
        manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        print(f"\nzip: {zip_path} ({manifest['zip_bytes'] / 1e6:.1f} MB)", flush=True)

    return manifest


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--month-dir",
        type=Path,
        default=ROOT / "data/raw/cl/months/2025-09_2026-09_CLv0_trades",
    )
    ap.add_argument("--out-dir", type=Path, default=None, help="default: <month-dir>/csv")
    ap.add_argument("--zip", type=Path, default=None, help="default: <month-dir>.zip in months/")
    args = ap.parse_args()

    month_dir = args.month_dir.resolve()
    out_dir = args.out_dir or (month_dir / "csv")
    zip_path = args.zip or (month_dir.parent / f"{month_dir.name}.zip")

    print(f"Source: {month_dir}")
    print(f"CSV out: {out_dir}\n")
    manifest = export_monthly(month_dir, out_dir, zip_path)
    print(
        f"\nDone: {len(manifest['months'])} months, "
        f"{manifest['total_rows']:,} rows, {manifest['total_bytes'] / 1e6:.1f} MB CSV",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
