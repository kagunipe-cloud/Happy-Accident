#!/usr/bin/env python3
"""Assert frozen red parquet mirrors via mirror_base_book (same play, flipped)."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from inv_parity_lib import parity_report  # noqa: E402
import pandas as pd  # noqa: E402

RED = ROOT / "out/mci_clv0/through_hvn/brt_L20/edges.parquet"
GREEN = ROOT / "Happy_Accident/results/mirrored_from_nov13/edges.parquet"
STATS = ROOT / "out/mci_clv0/through_hvn/brt_L20/run_stats.json"


def main() -> int:
  if not GREEN.exists():
    subprocess.run([sys.executable, str(HERE / "mirror_base_book.py"), "--base", str(RED)], check=True)
  base = pd.read_parquet(RED)
  inv = pd.read_parquet(GREEN)
  report = parity_report(base, inv, tol_ticks=0.0)
  red_stats = json.loads(STATS.read_text()) if STATS.exists() else {}
  report["frozen_red_rows"] = int(len(base))
  report["expected_red_rows"] = red_stats.get("edges", {}).get("legs")
  report["red_parquet"] = str(RED)
  report["green_parquet"] = str(GREEN)
  print(json.dumps(report, indent=2))
  ok = (
      report.get("matched", 0) > 0
      and report.get("pct_pnl_mirror", 0) >= 99.9
      and report.get("pct_opposite_side", 0) >= 99.9
      and len(base) == len(inv)
  )
  return 0 if ok else 1


if __name__ == "__main__":
  raise SystemExit(main())