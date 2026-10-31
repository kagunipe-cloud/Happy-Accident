"""Load DATABENTO_API_KEY from project .env (gitignored)."""

from __future__ import annotations

import os
from pathlib import Path

_ENV_LOADED = False


def load_project_env() -> None:
    global _ENV_LOADED
    if _ENV_LOADED:
        return
    env_file = Path(__file__).resolve().parents[1] / ".env"
    if not env_file.exists():
        _ENV_LOADED = True
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip("'\"")
        # Project .env wins over stale shell exports (e.g. pasted placeholders).
        if key:
            os.environ[key] = value
    _ENV_LOADED = True
