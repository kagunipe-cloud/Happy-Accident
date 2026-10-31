"""List Databento parent symbols for ES options-on-futures (refresh ES_OPTION_ASSETS).

Uses one day of GLBX definitions via the Historical API:

    python -m pipeline.discover_es_option_parents

Compare output to ``pipeline.config.ES_OPTION_ASSETS`` when CME adds new weekly roots.
"""

from __future__ import annotations

import os
import re

import databento as db

from pipeline.config import DATASET, es_option_parent_symbols
from pipeline.env import load_project_env

load_project_env()

_ES_UNDERLYING = re.compile(r"^ES[A-Z0-9]{1,2}$")


def main() -> None:
    key = os.environ.get("DATABENTO_API_KEY")
    if not key:
        raise SystemExit("Set DATABENTO_API_KEY")

    client = db.Historical(key)
    df = client.timeseries.get_range(
        dataset=DATASET,
        schema="definition",
        symbols="ALL_SYMBOLS",
        start="2024-07-02T00:00:00",
        end="2024-07-03T00:00:00",
    ).to_df()
    if "security_type" in df.columns:
        df = df[df["security_type"] == "OOF"]
    ul = df["underlying"].astype(str)
    df = df[ul.map(lambda x: bool(_ES_UNDERLYING.match(x)))]
    assets = sorted(df["asset"].dropna().unique())
    parents = [f"{a}.OPT" for a in assets]

    print(f"ES OOF assets ({len(assets)}):")
    print(", ".join(repr(a) for a in assets))
    print(f"\nParent symbols ({len(parents)}):")
    for p in parents:
        print(f"  {p}")
    print("\nConfig tuple:")
    print("ES_OPTION_ASSETS = (")
    for a in assets:
        print(f'    "{a}",')
    print(")")

    configured = set(es_option_parent_symbols())
    if set(parents) == configured:
        print("\nMatches pipeline.config.es_option_parent_symbols()")
    else:
        missing = set(parents) - configured
        extra = configured - set(parents)
        if missing:
            print("\nNEW (add to config):", missing)
        if extra:
            print("\nSTALE (remove from config):", extra)


if __name__ == "__main__":
    main()
