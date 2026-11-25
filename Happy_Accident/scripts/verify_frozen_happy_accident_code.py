#!/usr/bin/env python3
"""Fail if live Happy Accident ship sources differ from Happy_Accident/frozen_code/."""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FROZEN = ROOT / "Happy_Accident/frozen_code"
MANIFEST = FROZEN / "MANIFEST.json"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    if not MANIFEST.is_file():
        print(f"missing {MANIFEST}; run freeze_happy_accident_code.py", file=sys.stderr)
        return 1
    manifest = json.loads(MANIFEST.read_text())
    drift: list[str] = []
    missing: list[str] = []

    for row in manifest["files"]:
        src = ROOT / row["source"]
        fr = FROZEN / row["frozen"]
        if not src.is_file():
            missing.append(row["source"])
            continue
        if not fr.is_file():
            missing.append(row["frozen"])
            continue
        live_h = sha256(src)
        fr_h = sha256(fr)
        if live_h != fr_h:
            drift.append(row["source"])
        elif live_h != row["sha256"]:
            drift.append(f"{row['source']} (manifest stale)")

    if missing:
        print("missing:", *missing, sep="\n  ", file=sys.stderr)
    if drift:
        print("drift vs frozen_code:", *drift, sep="\n  ", file=sys.stderr)
        print("Re-freeze: .venv/bin/python3 Happy_Accident/scripts/freeze_happy_accident_code.py", file=sys.stderr)
        return 1

    print(
        json.dumps(
            {
                "ok": True,
                "product": manifest.get("product"),
                "frozen_on": manifest.get("frozen_on"),
                "files": len(manifest["files"]),
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())