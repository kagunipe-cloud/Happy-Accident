#!/usr/bin/env python3
"""Spike/chop layer on bivariate regime; adaptive backtest on held-out month."""
from __future__ import annotations

import argparse
import glob
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from engine import Config, load_month, run, split_stats, visit_closes
from paths import MO_DIR, SWEEPS_DIR, VISIT_PATHS
from regime_core import (
    LPV_CUT_DEFAULT,
    MICRO_MONTH,
    TEST_MONTH,
    apply_chop_spike,
    fit_bivariate_regime,
    metrics,
    predict_regime,
)

WORK_Z = 15
WORK_W = 1200
WORK_DEFENSE = "tercile"


def latest_fit_csv() -> Path:
    files = sorted(SWEEPS_DIR.glob("session_fit_*.csv"))
    if not files:
        raise SystemExit("run fit_session.py first")
    return files[-1]


def grid_spike(march: pd.DataFrame, k_base: np.ndarray, lpv_cut: float) -> dict | None:
    best = None
    vols = march["session_vol"].values
    for vol_pct in (0.6, 0.7, 0.8):
        vol_thr = float(np.quantile(vols, vol_pct))
        for rv_thr in (16.0, 18.0, 20.0):
            for k_floor in (1500, 2000, 3000):
                pred = apply_chop_spike(
                    k_base,
                    march,
                    vol_thr=vol_thr,
                    rv_thr=rv_thr,
                    k_floor=k_floor,
                    micro_only=True,
                    lpv_cut=lpv_cut,
                )
                m = metrics(march["K_star"].values, pred)
                if best is None or m["mae"] < best["mae"]:
                    best = dict(
                        vol_thr=vol_thr,
                        rv_thr=rv_thr,
                        k_floor=k_floor,
                        vol_pct=vol_pct,
                        **m,
                        pred_march=pred,
                    )
    return best


def backtest_month(
    month_label: str,
    session_k: dict[str, int],
    *,
    w_visits: int = WORK_W,
) -> dict[str, float] | None:
    mo = str(MO_DIR / f"{month_label}.csv")
    if not Path(mo).exists():
        return None
    cfg = Config(w_visits=w_visits, hold_k=500, z=WORK_Z, defense=WORK_DEFENSE, entry="zero")
    month = load_month(mo, cfg)
    vclose = visit_closes(VISIT_PATHS, set(month.by))
    trades = []
    for session in sorted(month.by):
        k = session_k.get(session)
        if k is None:
            continue
        scfg = Config(
            w_visits=w_visits,
            hold_k=int(k),
            z=WORK_Z,
            defense=WORK_DEFENSE,
            entry="zero",
            min_prior=0,
        )
        trades.extend(run(month, scfg, vclose, only_session=session))
    return split_stats(trades, WORK_DEFENSE, min_trades=15)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--csv", default="")
    ap.add_argument("--cut", type=float, default=LPV_CUT_DEFAULT)
    args = ap.parse_args()

    df = pd.read_csv(args.csv or latest_fit_csv())
    df = df.dropna(subset=["K_star", "lots_per_visit", "visits_per_1k", "session_vol", "rv_ticks"])
    df = df[(df["lots_per_visit"] > 0) & (df["K_star"] > 0)]

    micro, thick = fit_bivariate_regime(df, args.cut)
    march = df[df["month"] == MICRO_MONTH].copy()
    test = df[df["month"] == TEST_MONTH].copy()

    k_march = predict_regime(march, micro, thick, args.cut)
    k_test_base = predict_regime(test, micro, thick, args.cut)

    print(f"base bivariate  cut={args.cut}")
    print(f"  micro:  {micro.describe()}")
    print(f"  thick:  {thick.describe()}\n")

    mb = metrics(march["K_star"].values, k_march)
    tb = metrics(test["K_star"].values, k_test_base)
    print(f"K* predict — base only")
    print(f"  March:     MAE={mb['mae']:.1f}  r={mb['r']:.3f}")
    print(f"  {TEST_MONTH}: MAE={tb['mae']:.1f}  r={tb['r']:.3f}\n")

    spike = grid_spike(march, k_march, args.cut)
    assert spike
    print(
        f"chop rule (March): vol >= {spike['vol_thr']:.0f} & rv >= {spike['rv_thr']:.1f} "
        f"→ K >= {spike['k_floor']:.0f}"
    )
    print(f"  March MAE={spike['mae']:.1f}  r={spike['r']:.3f}\n")

    k_test = apply_chop_spike(
        k_test_base,
        test,
        vol_thr=spike["vol_thr"],
        rv_thr=spike["rv_thr"],
        k_floor=spike["k_floor"],
        micro_only=True,
        lpv_cut=args.cut,
    )
    ts = metrics(test["K_star"].values, k_test)
    print(f"K* predict — base + spike on {TEST_MONTH}")
    print(f"  MAE={ts['mae']:.1f}  r={ts['r']:.3f}\n")

    def session_k_map(part: pd.DataFrame, base: np.ndarray) -> dict[str, int]:
        k = apply_chop_spike(
            base,
            part,
            vol_thr=spike["vol_thr"],
            rv_thr=spike["rv_thr"],
            k_floor=spike["k_floor"],
            micro_only=True,
            lpv_cut=args.cut,
        )
        return {s: int(round(v)) for s, v in zip(part["session"], k)}

    # fixed working point for comparison
    fixed_k = 2000

    print("=== adaptive backtest (tercile split, Z=15, W=1200) ===")
    rows = []
    for label, month, k_by_sess in (
        (f"fixed K={fixed_k}", TEST_MONTH, {s: fixed_k for s in test["session"]}),
        (f"regime base", TEST_MONTH, session_k_map(test, k_test_base)),
        (f"regime+spike", TEST_MONTH, session_k_map(test, k_test)),
        ("March in-sample", MICRO_MONTH, session_k_map(march, spike["pred_march"])),
    ):
        stats = backtest_month(month, k_by_sess)
        if stats:
            rows.append(dict(model=label, month=month, **stats))
            print(
                f"  {label:18s}  gap={stats['gap']:7.2f}  gap_sd={stats['gap_sd']:.3f}  "
                f"n={int(stats['n'])}  mean_pnl={stats['mean_pnl']:.2f}"
            )
        else:
            print(f"  {label:18s}  (too few trades)")

    test_out = test.copy()
    test_out["K_base"] = k_test_base
    test_out["K_spike"] = k_test
    test_out["K_star"] = test_out["K_star"].astype(int)
    print(f"\n=== {TEST_MONTH} K routing ===")
    print(
        test_out[["session", "session_vol", "lots_per_visit", "K_star", "K_base", "K_spike"]].to_string(
            index=False, float_format=lambda x: f"{x:8.1f}"
        )
    )

    tag = Path(args.csv or latest_fit_csv()).stem.replace("session_fit_", "")
    out_dir = SWEEPS_DIR / "figures"
    out_dir.mkdir(parents=True, exist_ok=True)

    fig, ax = plt.subplots(figsize=(7, 5))
    ax.scatter(march["session_vol"] / 1000, march["K_star"], c="#dc2626", label="March K*", s=55)
    ax.scatter(test["session_vol"] / 1000, test["K_star"], c="#ea580c", label="2021-02 K*", s=55)
    ax.scatter(test["session_vol"] / 1000, test_out["K_spike"], facecolors="none", edgecolors="k", s=80, label="2021-02 K_pred")
    ax.axvline(spike["vol_thr"] / 1000, ls="--", c="k", alpha=0.5)
    ax.set_xlabel("session volume (1000 lots)")
    ax.set_ylabel("K (visit hold)")
    ax.set_title(f"Chop spike: K >= {spike['k_floor']:.0f} when vol high")
    ax.legend(fontsize=8)
    ax.grid(True, alpha=0.3)
    fig_path = out_dir / f"spike_{tag}.png"
    fig.tight_layout()
    fig.savefig(fig_path, dpi=140)
    plt.close(fig)
    print(f"\nwrote {fig_path}")

    pd.DataFrame(rows).to_csv(SWEEPS_DIR / f"adaptive_bt_{tag}.csv", index=False)
    test_out.to_csv(SWEEPS_DIR / f"spike_holdout_{tag}.csv", index=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
