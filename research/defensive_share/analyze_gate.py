#!/usr/bin/env python3
"""Hold-out session routing: lpv regime + frac_div_pos gate vs param adaptation."""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from analyze_spike import latest_fit_csv
from backtest_core import WORK_K, WORK_W, backtest_kw
from paths import SWEEPS_DIR
from regime_core import LPV_CUT_DEFAULT, MICRO_MONTH, TEST_MONTH, THICK_MONTHS

ALL_MONTHS = (*THICK_MONTHS, TEST_MONTH, MICRO_MONTH)


def calibrate_frac_threshold(train: pd.DataFrame) -> tuple[float, list[dict]]:
    """Pick frac_div_pos cutoff on train thick months by average gap_sd."""
    rows: list[dict] = []
    best_thr = float(train["frac_div_pos"].median())
    best_score = float("-inf")
    for thr in np.arange(0.48, 0.62, 0.01):
        scores = []
        for month in THICK_MONTHS:
            part = train[(train["month"] == month) & (train["frac_div_pos"] < thr)]
            if len(part) < 2:
                continue
            stats = backtest_kw(month, {s: (WORK_K, WORK_W) for s in part["session"]})
            if stats:
                scores.append(stats["gap_sd"])
        if len(scores) < 2:
            continue
        avg = float(np.mean(scores))
        rows.append(dict(thr=thr, avg_gap_sd=avg, n_months=len(scores)))
        if avg > best_score:
            best_score = avg
            best_thr = thr
    return best_thr, rows


def route_session(
    row,
    *,
    lpv_cut: float,
    frac_thr: float,
    k: int = WORK_K,
    w: int = WORK_W,
) -> tuple[int, int] | None:
    lpv = float(row.lots_per_visit)
    frac = float(row.frac_div_pos)
    if lpv >= lpv_cut:
        return k, w
    if frac < frac_thr:
        return k, w
    return None


def route_oracle(row) -> tuple[int, int]:
    return int(row.K_star), int(row.W_star)


def eval_routes(df: pd.DataFrame, frac_thr: float, lpv_cut: float) -> list[dict]:
    rows: list[dict] = []
    policies = [
        ("all fixed", lambda r: (WORK_K, WORK_W)),
        ("lpv>=cut fixed", lambda r: (WORK_K, WORK_W) if r.lots_per_visit >= lpv_cut else None),
        (
            "deploy: thick fixed | micro gated",
            lambda r: route_session(r, lpv_cut=lpv_cut, frac_thr=frac_thr),
        ),
        (
            "deploy + oracle on traded",
            lambda r: route_oracle(r)
            if route_session(r, lpv_cut=lpv_cut, frac_thr=frac_thr) is not None
            else None,
        ),
    ]
    for month in ALL_MONTHS:
        part = df[df["month"] == month]
        if part.empty:
            continue
        for name, fn in policies:
            params: dict[str, tuple[int, int]] = {}
            traded = 0
            for r in part.itertuples(index=False):
                out = fn(r)
                if out is None:
                    continue
                params[r.session] = out
                traded += 1
            stats = backtest_kw(month, params)
            rows.append(
                dict(
                    month=month,
                    policy=name,
                    traded_sessions=traded,
                    total_sessions=len(part),
                    **({} if stats is None else stats),
                )
            )
    return rows


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--csv", default="")
    ap.add_argument("--cut", type=float, default=LPV_CUT_DEFAULT)
    args = ap.parse_args()

    df = pd.read_csv(args.csv or latest_fit_csv())
    df = df.dropna(subset=["K_star", "W_star", "lots_per_visit", "frac_div_pos"])
    train = df[df["month"].isin(THICK_MONTHS)]

    frac_thr, cal = calibrate_frac_threshold(train)
    print(f"train frac_div_pos gate (thick months backtest grid): {frac_thr:.3f}")
    if cal:
        top = sorted(cal, key=lambda x: x["avg_gap_sd"], reverse=True)[:5]
        print("  top thresholds:")
        for r in top:
            print(f"    thr={r['thr']:.3f}  avg_gap_sd={r['avg_gap_sd']:.3f}")

    print(f"\ndeploy rule @ lpv_cut={args.cut}, frac_thr={frac_thr:.3f}:")
    print("  lpv >= cut  → trade fixed K=2000 W=1200")
    print("  lpv <  cut  → trade fixed only if frac_div_pos < thr; else skip\n")

    rows = eval_routes(df, frac_thr, args.cut)
    out = pd.DataFrame(rows)

    print("=== hold-out backtest by month (tercile, Z=15) ===")
    for month in ALL_MONTHS:
        sub = out[out["month"] == month]
        if sub.empty:
            continue
        print(f"\n  {month}")
        for _, r in sub.iterrows():
            gap_sd = r.get("gap_sd", float("nan"))
            gap = r.get("gap", float("nan"))
            n = r.get("n", float("nan"))
            if pd.isna(gap_sd):
                print(f"    {r['policy']:28s}  traded={int(r['traded_sessions'])}/{int(r['total_sessions'])}  (too few trades)")
            else:
                print(
                    f"    {r['policy']:28s}  traded={int(r['traded_sessions'])}/{int(r['total_sessions'])}  "
                    f"gap_sd={gap_sd:7.3f}  gap={gap:7.2f}  n={int(n)}"
                )

    holdout = out[out["month"].isin((TEST_MONTH, MICRO_MONTH))]
    deploy = holdout[holdout["policy"] == "deploy: thick fixed | micro gated"]
    baseline = holdout[holdout["policy"] == "all fixed"]
    if len(deploy) and len(baseline):
        print("\n=== hold-out summary (2021-02 + March) ===")
        for label, part in [("all fixed", baseline), ("deploy rule", deploy)]:
            w = part["n"].fillna(0)
            tot = w.sum()
            if tot > 0:
                avg = float(np.average(part["gap_sd"].dropna(), weights=w[part["gap_sd"].notna()]))
            else:
                avg = float("nan")
            print(f"  {label:14s}  weighted gap_sd={avg:.3f}  sessions={int(part['traded_sessions'].sum())}")

    tag = Path(args.csv or latest_fit_csv()).stem.replace("session_fit_", "")
    out.to_csv(SWEEPS_DIR / f"gate_bt_{tag}.csv", index=False)
    pd.DataFrame(cal).to_csv(SWEEPS_DIR / f"gate_cal_{tag}.csv", index=False)
    print(f"\nwrote gate_bt_{tag}.csv, gate_cal_{tag}.csv")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
