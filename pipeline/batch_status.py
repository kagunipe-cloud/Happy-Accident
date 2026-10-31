"""Check Databento batch job status from jobs.json."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import databento as db

from pipeline.config import DATASET

from pipeline.env import load_project_env

load_project_env()

MANIFEST = Path(__file__).resolve().parents[1] / "data" / "raw" / "databento" / "jobs.json"


def main() -> int:
    key = os.environ.get("DATABENTO_API_KEY", "")
    if not key.startswith("db-") or len(key) < 24:
        print(
            "Set your real API key (from Portal → API keys → copy):\n"
            '  export DATABENTO_API_KEY="db-xxxxxxxx"',
            file=sys.stderr,
        )
        return 1

    if not MANIFEST.exists():
        print(f"No manifest at {MANIFEST}", file=sys.stderr)
        return 1

    jobs = json.loads(MANIFEST.read_text())
    client = db.Historical(key)
    print(f"Dataset: {DATASET}  jobs: {len(jobs)}\n")

    for j in jobs:
        jid = j["id"]
        try:
            d = client.batch.get_job_details(jid)
            schema = d.get("schema", j.get("schema", "?"))
            state = d.get("state", "?")
            size = d.get("package_size") or d.get("actual_size") or "—"
            print(f"{schema:12s}  {state:12s}  size={size}  {jid}")
        except Exception as exc:
            print(f"{'?':12s}  ERROR        {jid}  ({exc})")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
