#!/usr/bin/env python3
"""Live counter for run_rolling_volume_sweep progress.json (updates every session)."""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT = HERE.parent / "out/mci_clv0/rolling_volume_sweep_stack5/progress.json"


def bar(pct: float, width: int = 24) -> str:
    pct = max(0.0, min(1.0, pct))
    filled = int(round(pct * width))
    return "[" + "#" * filled + "-" * (width - filled) + "]"


def fmt_eta(elapsed: float, pct: float) -> str:
    if pct <= 0.01 or elapsed <= 0:
        return "eta: —"
    remaining = elapsed * (1.0 - pct) / pct
    m, s = divmod(int(remaining), 60)
    h, m = divmod(m, 60)
    if h:
        return f"eta: {h}h{m:02d}m"
    return f"eta: {m}m{s:02d}s"


def render(data: dict) -> str:
    phase = data.get("phase", "?")
    i = int(data.get("session_i", 0))
    n = int(data.get("session_total", 0))
    pct = float(data.get("pct_done", 0))
    sess = data.get("session", "")
    pending = data.get("pending", 0)
    legs = data.get("legs_total", 0)
    elapsed = float(data.get("elapsed_sec", 0))
    stack = data.get("stack_floor_offset", 0)
    m, s = divmod(int(elapsed), 60)
    h, m = divmod(m, 60)
    elapsed_s = f"{h}h{m:02d}m{s:02d}s" if h else f"{m}m{s:02d}s"
    if phase == "done":
        return f"DONE  legs={legs}  elapsed={elapsed_s}  out={data.get('out', '')}"
    if phase == "write_parquet":
        return f"Writing parquet…  legs={legs}  elapsed={elapsed_s}"
    line = (
        f"{bar(pct)} {100 * pct:5.1f}%  [{i}/{n}] {sess}  "
        f"pending={pending} legs={legs}  elapsed={elapsed_s}  {fmt_eta(elapsed, pct)}"
    )
    if stack:
        line += f"  stack_offset={stack}"
    return line


def main() -> int:
    ap = argparse.ArgumentParser(description="Watch sweep progress.json")
    ap.add_argument("progress", nargs="?", type=Path, default=DEFAULT)
    ap.add_argument("--interval", type=float, default=2.0)
    ap.add_argument("--once", action="store_true")
    args = ap.parse_args()
    path = args.progress
    if not path.exists():
        print(f"Waiting for {path} …", file=sys.stderr)
    while True:
        if path.exists():
            try:
                data = json.loads(path.read_text())
                sys.stdout.write("\r" + render(data) + "    ")
                sys.stdout.flush()
                if args.once or data.get("phase") == "done":
                    print()
                    return 0
            except (json.JSONDecodeError, OSError):
                pass
        elif args.once:
            return 1
        time.sleep(args.interval)


if __name__ == "__main__":
    raise SystemExit(main())
