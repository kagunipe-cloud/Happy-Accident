#!/usr/bin/env python3
"""Check zone ledger answers against the backtest kernels for random zones and break volumes."""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from backtest_revisit import (  # noqa: E402
    MCI_OUT,
    first_paired_revisit,
    first_valid_revisits_from_excursions,
    first_volume_excursions_multi,
    load_tape,
)
from stitch_chain import list_session_dirs  # noqa: E402
from zone_ledger import build_ledger, load_ledger, resolve  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", type=Path, default=Path("/tmp/zone_ledger_check"))
    ap.add_argument("--sessions", type=int, default=14)
    ap.add_argument("--later-sessions", type=int, default=6)
    ap.add_argument("--check-sessions", type=int, default=4)
    ap.add_argument("--geoms", type=int, default=80)
    ap.add_argument("--rounds", type=int, default=6)
    ap.add_argument("--seed", type=int, default=11)
    args = ap.parse_args()

    build_ledger(
        data_root=args.data_root, later_sessions=args.later_sessions, limit=args.sessions, force=True
    )
    led = load_ledger(args.data_root)
    dirs = list_session_dirs(MCI_OUT / "sessions")[: args.sessions]
    rng = random.Random(args.seed)
    checked = later_checked = 0

    for si in rng.sample(range(args.sessions - args.later_sessions), args.check_sessions):
        sdir = dirs[si]
        meta = json.loads((sdir / "meta.json").read_text())
        p, sz, _ = load_tape(sdir, meta)
        n = len(p)
        later = dirs[si + 1 : si + 1 + args.later_sessions]
        chain = np.concatenate([p] + [np.fromfile(d / "p.bin", dtype=np.int32) for d in later])
        starts = np.cumsum([n] + [(d / "p.bin").stat().st_size // 4 for d in later])[:-1]
        g = led.geoms[led.geoms["session_idx"] == si]
        g = g.sample(min(args.geoms, len(g)), random_state=rng.randrange(1 << 30))
        contracts = int(meta["contracts"])

        for _ in range(args.rounds):
            T = pd.Series(
                [rng.choice([1, rng.randint(1, contracts), rng.randint(1, contracts // 10 + 1)]) for _ in range(len(g))],
                index=g["geom_id"].to_numpy(),
            )
            res = resolve(led, T).set_index("geom_id")
            for gid, row in g.set_index("geom_id").iterrows():
                lo, hi, b, t = int(row.lo), int(row.hi), int(row.b), int(T[gid])
                excs = first_volume_excursions_multi(p, sz, lo, hi, b, [t])
                hits = first_valid_revisits_from_excursions(p, lo, hi, b, n, excs)
                r = res.loc[gid]
                exc = excs.get(max(1, t))
                want_side = exc[0] if exc else None
                got_side = r.break_side if isinstance(r.break_side, str) else None
                if want_side != got_side:
                    print(f"FAIL side {sdir.name} geom={gid} T={t}: kernel={want_side} ledger={got_side}")
                    return 1
                hit = hits.get(max(1, t))
                if hit is not None:
                    if r.status != "retested_same_day" or int(r.retest_i) != hit[0]:
                        print(f"FAIL same-day {sdir.name} geom={gid} T={t}: kernel={hit[0]} ledger={r.status} {r.retest_i}")
                        return 1
                elif want_side is not None:
                    j = first_paired_revisit(chain, lo, hi, want_side, n, len(chain))
                    if j is None:
                        ok = r.status == "untested"
                    else:
                        k = int(np.searchsorted(starts, j, side="right") - 1)
                        ok = (
                            r.status == "retested_later"
                            and r.retest_session == later[k].name
                            and int(r.retest_i) == int(j - starts[k])
                            and int(r.retest_sessions_after) == k + 1
                        )
                    if not ok:
                        print(f"FAIL later {sdir.name} geom={gid} T={t}: chain={j} ledger={r.status} {r.retest_session} {r.retest_i}")
                        return 1
                    later_checked += 1
                checked += 1
        print(f"  ok {sdir.name}: {len(g)} geoms x {args.rounds} break volumes", flush=True)

    print(f"ledger check OK: {checked} zone/break-volume cases ({later_checked} later-session retests)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
