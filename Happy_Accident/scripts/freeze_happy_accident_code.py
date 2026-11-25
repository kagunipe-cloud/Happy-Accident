#!/usr/bin/env python3
"""Snapshot canonical Happy Accident *source* into Happy_Accident/frozen_code/.

Re-run after intentional ship changes; then commit frozen_code + MANIFEST.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FROZEN = ROOT / "Happy_Accident/frozen_code"

# Paths that define ship Happy Accident (export mirror, append runner, live NT, spec).
ENTRIES: list[tuple[str, str]] = [
    ("Happy_Accident/SPEC.md", "SPEC.md"),
    ("Happy_Accident/scripts/mirror_leg.py", "scripts/mirror_leg.py"),
    ("Happy_Accident/scripts/mirror_base_book.py", "scripts/mirror_base_book.py"),
    ("Happy_Accident/scripts/verify_frozen_mirror.py", "scripts/verify_frozen_mirror.py"),
    ("Happy_Accident/scripts/inv_parity_lib.py", "scripts/inv_parity_lib.py"),
    ("Happy_Accident/scripts/mirror_check.py", "scripts/mirror_check.py"),
    ("acceptance_zones_locator/run_through_hvn.py", "acceptance_zones_locator/run_through_hvn.py"),
    ("acceptance_zones_locator/through_hvn.py", "acceptance_zones_locator/through_hvn.py"),
    ("acceptance_zones_locator/zone_book.py", "acceptance_zones_locator/zone_book.py"),
    ("acceptance_zones_locator/structural_formation.py", "acceptance_zones_locator/structural_formation.py"),
    ("acceptance_zones_locator/mci_runner.py", "acceptance_zones_locator/mci_runner.py"),
    ("acceptance_zones_locator/mci_stitched.py", "acceptance_zones_locator/mci_stitched.py"),
    ("acceptance_zones_locator/mci_append.c", "acceptance_zones_locator/mci_append.c"),
    ("acceptance_zones_locator/backtest_revisit.py", "acceptance_zones_locator/backtest_revisit.py"),
    ("acceptance_zones_locator/trade_export.py", "acceptance_zones_locator/trade_export.py"),
    ("Happy_Accident/scripts/compare_formation_slice.py", "scripts/compare_formation_slice.py"),
    ("Happy_Accident/scripts/run_formation_cut_parity.sh", "scripts/run_formation_cut_parity.sh"),
    ("Happy_Accident/ninjatrader/ThroughHvnInv.cs", "ninjatrader/ThroughHvnInv.cs"),
    ("Happy_Accident/ninjatrader/ThroughHvnBrackets.cs", "ninjatrader/ThroughHvnBrackets.cs"),
]


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def git_head() -> str | None:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            cwd=ROOT,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        return out.strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        return None


def main() -> int:
    frozen_on = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    files: list[dict] = []

    if FROZEN.exists():
        shutil.rmtree(FROZEN)
    FROZEN.mkdir(parents=True)

    for src_rel, dst_rel in ENTRIES:
        src = ROOT / src_rel
        dst = FROZEN / dst_rel
        if not src.is_file():
            print(f"missing: {src_rel}", file=sys.stderr)
            return 1
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        digest = sha256(dst)
        files.append({"source": src_rel, "frozen": dst_rel, "sha256": digest, "bytes": dst.stat().st_size})

    manifest = {
        "product": "Happy Accident",
        "role": "frozen_ship_source",
        "frozen_on": frozen_on,
        "git_head": git_head(),
        "note": "Canonical green / through_hvn_inv + append. Warm replay: STRUCTURAL_CUT=1. Compile mci_append from mci_append.c. Red jig: ../frozen_red_play/",
        "files": files,
    }
    (FROZEN / "MANIFEST.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(json.dumps({"frozen_on": frozen_on, "files": len(files), "dir": str(FROZEN)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())