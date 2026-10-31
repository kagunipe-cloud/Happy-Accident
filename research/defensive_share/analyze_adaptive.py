#!/usr/bin/env python3
"""Joint adaptive K+W backtest: regime models + chop spike vs oracle."""
from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

from analyze_spike import WORK_W, WORK_Z, grid_spike, latest_fit_csv
from backtest_core import WORK_K, backtest_kw
from paths import SWEEPS_DIR
from regime_core import (
    K_GRID,
    LPV_CUT_DEFAULT,
    MICRO_MONTH,
    TEST_MONTH,
    THICK_MONTHS,
    W_GRID,
    apply_chop_spike,
    fit_bivariate_regime,
    fit_bivariate_regime_w,
    metrics,
    predict_regime,
    snap_grid,
)


def build_predictions(df: pd.DataFrame, cut: float) -> pd.DataFrame:
    micro_k, thick_k = fit_bivariate_regime(df, cut)
    micro_w, thick_w = fit_bivariate_regime_w(df)

    out = df.copy()
    out["K_base"] = snap_grid(predict_regime(out, micro_k, thick_k, cut), K_GRID)
    out["W_base"] = snap_grid(predict_regime(out, micro_w, thick_w, cut), W_GRID)

    march = out[out["month"] == MICRO_MONTH]
    spike = grid_spike(march, out.loc[march.index, "K_base"].values, cut)
    assert spike
    out["K_spike"] = apply_chop_spike(
        out["K_base"].values,
        out,
        vol_thr=spike["vol_thr"],
        rv_thr=spike["rv_thr"],
        k_floor=spike["k_floor"],
        micro_only=True,
        lpv_cut=cut,
    )
    out["K_spike"] = snap_grid(out["K_spike"].values, K_GRID)
    out.attrs["spike"] = spike
    out.attrs["micro_k"] = micro_k
    out.attrs["thick_k"] = thick_k
    out.attrs["micro_w"] = micro_w
    out.attrs["thick_w"] = thick_w
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--csv", default="")
    ap.add_argument("--cut", type=float, default=LPV_CUT_DEFAULT)
    args = ap.parse_args()

    df = pd.read_csv(args.csv or latest_fit_csv())
    df = df.dropna(subset=["K_star", "W_star", "lots_per_visit", "visits_per_1k", "session_vol", "rv_ticks"])
    df = df[(df["lots_per_visit"] > 0) & (df["K_star"] > 0) & (df["W_star"] > 0)]

    pred = build_predictions(df, args.cut)
    spike = pred.attrs["spike"]
    micro_k = pred.attrs["micro_k"]
    thick_k = pred.attrs["thick_k"]
    micro_w = pred.attrs["micro_w"]
    thick_w = pred.attrs["thick_w"]

    print(f"bivariate regime  cut={args.cut}")
    print(f"  K micro:  {micro_k.describe()}")
    print(f"  K thick:  {thick_k.describe()}")
    print(f"  W micro:  {micro_w.describe()}")
    print(f"  W thick:  {thick_w.describe()}")
    print(
        f"  chop: vol >= {spike['vol_thr']:.0f} & rv >= {spike['rv_thr']:.1f} "
        f"→ K >= {spike['k_floor']:.0f}\n"
    )

    for month_label in (MICRO_MONTH, TEST_MONTH):
        part = pred[pred["month"] == month_label]
        mk = metrics(part["K_star"].values, part["K_spike"].values)
        mw = metrics(part["W_star"].values, part["W_base"].values)
        print(f"{month_label} param fit — K MAE={mk['mae']:.1f} r={mk['r']:.3f}  "
              f"W MAE={mw['mae']:.1f} r={mw['r']:.3f}")

    print("\n=== adaptive backtest (tercile, Z=15) ===")
    rows = []
    for month_label in (TEST_MONTH, MICRO_MONTH):
        part = pred[pred["month"] == month_label].copy()
        month = month_label[:7]
        scenarios = [
            ("fixed K=2000 W=1200", {s: (WORK_K, WORK_W) for s in part["session"]}),
            ("regime K W=1200", {s: (int(r.K_base), 1200) for s, r in zip(part["session"], part.itertuples())}),
            (
                "regime K+spike W=1200",
                {s: (int(r.K_spike), 1200) for s, r in zip(part["session"], part.itertuples())},
            ),
            (
                "regime K+spike + W",
                {s: (int(r.K_spike), int(r.W_base)) for s, r in zip(part["session"], part.itertuples())},
            ),
            (
                "oracle K* W*",
                {s: (int(r.K_star), int(r.W_star)) for s, r in zip(part["session"], part.itertuples())},
            ),
        ]
        print(f"\n  {month_label}")
        for label, params in scenarios:
            stats = backtest_kw(month, params)
            if stats:
                rows.append(dict(model=label, month=month_label, **stats))
                print(
                    f"    {label:26s}  gap={stats['gap']:7.2f}  gap_sd={stats['gap_sd']:.3f}  "
                    f"n={int(stats['n'])}  mean_pnl={stats['mean_pnl']:.2f}"
                )
            else:
                print(f"    {label:26s}  (too few trades)")

    print("\n=== session gate (fixed K=2000 W=1200) ===")
    train = df[df["month"].isin(THICK_MONTHS)]
    div_thr = float(train["frac_div_pos"].median()) if len(train) else float("nan")
    print(f"  train frac_div_pos median = {div_thr:.3f}")
    for month_label in (TEST_MONTH, MICRO_MONTH):
        part = df[df["month"] == month_label]
        month = month_label[:7]
        gates = [
            ("all sessions", part),
            (f"frac_div_pos < train med", part[part["frac_div_pos"] < div_thr]),
            ("frac_div_pos < month med", part[part["frac_div_pos"] < part["frac_div_pos"].median()]),
        ]
        print(f"\n  {month_label}")
        for label, sub in gates:
            params = {s: (WORK_K, WORK_W) for s in sub["session"]}
            stats = backtest_kw(month, params)
            if stats:
                rows.append(dict(model=f"gate:{label}", month=month_label, **stats))
                print(
                    f"    {label:28s}  gap={stats['gap']:7.2f}  gap_sd={stats['gap_sd']:.3f}  "
                    f"n={int(stats['n'])}  sessions={len(sub)}"
                )
            else:
                print(f"    {label:28s}  (too few trades, sessions={len(sub)})")

    tag = Path(args.csv or latest_fit_csv()).stem.replace("session_fit_", "")
    pred.to_csv(SWEEPS_DIR / f"adaptive_pred_{tag}.csv", index=False)
    pd.DataFrame(rows).to_csv(SWEEPS_DIR / f"adaptive_bt_kw_{tag}.csv", index=False)
    print(f"\nwrote adaptive_pred_{tag}.csv, adaptive_bt_kw_{tag}.csv")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
