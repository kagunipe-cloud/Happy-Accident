"""Read MBO day files from a Databento batch zip or a flat directory."""
from __future__ import annotations

import os
import subprocess

SCRATCH = os.environ.get("SCRATCH", "/tmp/clscratch")


def mbo_member(source: str, day: str) -> str | None:
    """Return zip internal member path or absolute file path for glbx-mdp3-{day}.mbo.dbn.zst."""
    name = f"glbx-mdp3-{day}.mbo.dbn.zst"
    if os.path.isdir(source):
        path = os.path.join(source, name)
        return path if os.path.isfile(path) else None
    out = subprocess.run(["unzip", "-l", source], capture_output=True, text=True).stdout
    for ln in out.splitlines():
        if name in ln and "__MACOSX" not in ln:
            return ln.split()[-1]
    return None


def mbo_path(source: str, day: str) -> str | None:
    """Local path to the day's MBO file (extract zip to SCRATCH if needed)."""
    member = mbo_member(source, day)
    if member is None:
        return None
    if os.path.isdir(source):
        return member
    os.makedirs(SCRATCH, exist_ok=True)
    dst = os.path.join(SCRATCH, f"{day}.zst")
    with open(dst, "wb") as f:
        subprocess.run(["unzip", "-p", source, member], stdout=f, check=True)
    return dst
