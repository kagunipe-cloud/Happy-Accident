#!/usr/bin/env python3
"""Per-session K×W grid → plateau optima + session features for outer-loop analysis."""
from __future__ import annotations

import argparse
import csv
import glob
import statistics as st
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from engine import Config, load_bkt, load_month, run, session_features, split_stats, visit_closes
from paths import MO_DIR, SWEEPS_DIR, VISIT_PATHS

WORK_Z = 15
DEFAULT_K = (50, 100, 200, 400, 800, 1500, 2000, 3000, 5000)
DEFAULT_W = (200, 400, 600, 900, 1200, 2000, 4000)
MIN_SESSION_TRADES = 15
PLATEAU_FRAC = 0.90


def visit_volume_stats(paths: list[Path], sessions: set[str]) -> dict[str, dict[str, float]]:
    tot: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])
    for p in paths:
        with open(p, encoding="utf-8") as f:
            rd = csv.reader(f)
            h = next(rd)
            I = {k: i for i, k in enumerate(h)}
            for r in rd:
                s = r[I["session"]]
                if s not in sessions:
                    continue
                tot[s][0] += int(r[I["V"]])
                tot[s][1] += 1
                if int(r[I["D"]]) == 0:
                    tot[s][2] += 1
    out = {}
    for s, (v, n, d0) in tot.items():
        out[s] = dict(
            lots_per_visit=v / n if n else float("nan"),
            visits_per_1k=float("nan"),
            d0_pct=100.0 * d0 / n if n else float("nan"),
            n_visits=float(n),
            visit_lots=float(v),
        )
    return out


def optimize_session(
    month,
    session: str,
    vclose: dict,
    ks: list[int],
    ws: list[int],
    base: Config,
) -> dict | None:
    cells = []
    for k in ks:
        for w in ws:
            cfg = Config(
                w_visits=w,
                hold_k=k,
                z=base.z,
                entry=base.entry,
                defense=base.defense,
                min_prior=base.min_prior,
            )
            trades = run(month, cfg, vclose, only_session=session)
            stats = split_stats(trades, cfg.defense, min_trades=MIN_SESSION_TRADES)
            if not stats:
                continue
            cells.append(
                dict(
                    hold_k=k,
                    w_visits=w,
                    score=stats["gap_sd"],
                    gap=stats["gap"],
                    gap_sd=stats["gap_sd"],
                    n=stats["n"],
                )
            )
    if not cells:
        return None
    scores = [c["score"] for c in cells]
    cutoff = sorted(scores)[int(max(0, len(scores) * PLATEAU_FRAC - 1))]
    top = [c for c in cells if c["score"] >= cutoff]
    return dict(
        K_star=int(st.median([c["hold_k"] for c in top])),
        W_star=int(st.median([c["w_visits"] for c in top])),
        gap_star=float(st.median([c["gap"] for c in top])),
        gap_sd_star=float(st.median([c["gap_sd"] for c in top])),
        n_star=float(st.median([c["n"] for c in top])),
        score_star=float(st.median([c["score"] for c in top])),
        n_cells=len(cells),
        n_plateau=len(top),
    )


def corr_table(df: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    rows = []
    for target in ("K_star", "W_star", "gap_sd_star"):
        for c in cols:
            sub = df[[target, c]].dropna()
            if len(sub) < 8:
                continue
            r = sub[target].corr(sub[c])
            rows.append(dict(target=target, feature=c, r=r, n=len(sub)))
    return pd.DataFrame(rows).sort_values("r", key=abs, ascending=False)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--k", type=int, nargs="+", default=list(DEFAULT_K))
    ap.add_argument("--w", type=int, nargs="+", default=list(DEFAULT_W))
    ap.add_argument("-o", type=str, default="")
    args = ap.parse_args()

    for p in VISIT_PATHS:
        if not p.exists():
            raise SystemExit(f"missing visits: {p}")
    mo_files = sorted(glob.glob(str(MO_DIR / "*.csv")))
    if not mo_files:
        raise SystemExit("no mo/*.csv")

    base = Config(
        w_visits=900,
        hold_k=1500,
        z=WORK_Z,
        defense="tercile",
        entry="zero",
    )
    ks = sorted(set(args.k))
    ws = sorted(set(args.w))

    all_sessions: set[str] = set()
    for f in mo_files:
        all_sessions.update(load_bkt(f))
    vstats = visit_volume_stats(VISIT_PATHS, all_sessions)

    rows = []
    done = 0
    for mo_path in mo_files:
        month = load_month(mo_path, base)
        vclose = visit_closes(VISIT_PATHS, set(month.by))
        sess_list = sorted(month.by)
        print(f"{month.label}: {len(sess_list)} sessions", flush=True)
        for si, session in enumerate(sess_list):
            if si < base.min_prior:
                continue
            opt = optimize_session(month, session, vclose, ks, ws, base)
            if not opt:
                continue
            feats = session_features(
                session,
                month.by[session],
                month.vis.get(session, []),
                month.D[session],
            )
            vs = vstats.get(session, {})
            vol = feats["session_vol"]
            row = dict(
                session=session,
                month=session[:7],
                month_file=month.label,
                session_idx=si,
                **opt,
                **feats,
                lots_per_visit=vs.get("lots_per_visit", float("nan")),
                d0_pct=vs.get("d0_pct", float("nan")),
            )
            if vol > 0:
                row["visits_per_1k"] = row["n_visits"] / (vol / 1000.0)
            rows.append(row)
            done += 1
            if done % 10 == 0:
                print(f"  fitted {done} sessions...", flush=True)

    df = pd.DataFrame(rows)
    out_csv = (
        Path(args.o)
        if args.o
        else SWEEPS_DIR / f"session_fit_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.csv"
    )
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(out_csv, index=False)
    print(f"\nwrote {out_csv}  ({len(df)} sessions)")

    feat_cols = [
        "lots_per_visit",
        "visits_per_1k",
        "implied_ratio",
        "d0_pct",
        "rv_ticks",
        "frac_div_pos",
        "frac_div_inc",
        "session_vol",
    ]
    print("\nPearson r vs optimal params (exploratory):\n")
    ct = corr_table(df, feat_cols)
    print(ct.head(20).to_string(index=False, float_format=lambda x: f"{x:6.3f}"))

    print("\nK_star vs lots_per_visit (by month):")
    for m, g in df.groupby("month"):
        sub = g[["lots_per_visit", "K_star"]].dropna()
        if len(sub) >= 5:
            print(f"  {m}  r={sub['K_star'].corr(sub['lots_per_visit']):6.3f}  n={len(sub)}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
