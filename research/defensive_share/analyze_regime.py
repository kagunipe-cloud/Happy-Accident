#!/usr/bin/env python3
"""Two-regime K*: route on lpv cut; compare simple log-log + rv micro model."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from paths import SWEEPS_DIR

K_CLIP = (50.0, 5000.0)
MICRO_MONTH = "2022-03"
THICK_MONTHS = ("2018-04", "2019-11")
TEST_MONTH = "2021-02"
COLORS = {
    "2018-04": "#2563eb",
    "2019-11": "#7c3aed",
    "2021-02": "#ea580c",
    "2022-03": "#dc2626",
}


def latest_fit_csv() -> Path:
    files = sorted(SWEEPS_DIR.glob("session_fit_*.csv"))
    if not files:
        raise SystemExit("run fit_session.py first")
    return files[-1]


def fit_linear(X: np.ndarray, y: np.ndarray) -> np.ndarray:
    return np.linalg.lstsq(np.column_stack([np.ones(len(X)), X]), y, rcond=None)[0]


def predict_linear(coef: np.ndarray, X: np.ndarray) -> np.ndarray:
    if X.ndim == 1:
        X = X.reshape(-1, 1)
    return np.column_stack([np.ones(len(X)), X]) @ coef


def metrics(y: np.ndarray, yhat: np.ndarray) -> dict[str, float]:
    err = yhat - y
    r = float(np.corrcoef(y, yhat)[0, 1]) if len(y) > 2 and np.std(yhat) > 0 else float("nan")
    return dict(mae=float(np.mean(np.abs(err))), rmse=float(np.sqrt(np.mean(err**2))), r=r)


@dataclass
class KModel:
    name: str
    features: Callable[[pd.DataFrame], np.ndarray]
    coef: np.ndarray | None = None

    def fit(self, train: pd.DataFrame) -> "KModel":
        y = np.log(train["K_star"].values.astype(float))
        coef = fit_linear(self.features(train), y)
        return KModel(self.name, self.features, coef)

    def predict(self, d: pd.DataFrame) -> np.ndarray:
        assert self.coef is not None
        return np.clip(np.exp(predict_linear(self.coef, self.features(d))), *K_CLIP)

    def describe(self) -> str:
        assert self.coef is not None
        c = self.coef
        if len(c) == 2:
            return f"{self.name}: log K = {c[0]:.2f} + {c[1]:.2f} log(lpv)"
        if len(c) == 3 and "rv" in self.name:
            return f"{self.name}: log K = {c[0]:.2f} + {c[1]:.2f} log(lpv) + {c[2]:.2f} rv"
        if len(c) == 3:
            return (
                f"{self.name}: log K = {c[0]:.2f} + {c[1]:.2f} log(lpv)"
                f" + {c[2]:.2f} log(vis/1k)"
            )
        return f"{self.name}: {len(c)-1} features"


def feat_lpv(d: pd.DataFrame) -> np.ndarray:
    return np.log(d["lots_per_visit"].values).reshape(-1, 1)


def feat_lpv_rv(d: pd.DataFrame) -> np.ndarray:
    return np.column_stack([np.log(d["lots_per_visit"].values), d["rv_ticks"].values])


def feat_lpv_vis(d: pd.DataFrame) -> np.ndarray:
    return np.column_stack([np.log(d["lots_per_visit"].values), np.log(d["visits_per_1k"].values)])


def predict_regime(d: pd.DataFrame, micro: KModel, thick: KModel, lpv_cut: float) -> np.ndarray:
    out = np.zeros(len(d))
    m = d["lots_per_visit"].values < lpv_cut
    if m.any():
        out[m] = micro.predict(d.loc[m])
    if (~m).any():
        out[~m] = thick.predict(d.loc[~m])
    return out


def eval_bundle(
    df: pd.DataFrame,
    micro: KModel,
    thick: KModel,
    lpv_cut: float,
    label: str,
) -> dict:
    micro_t = micro.fit(df[df["month"] == MICRO_MONTH])
    thick_t = thick.fit(df[df["month"].isin(THICK_MONTHS)])
    test = df[df["month"] == TEST_MONTH]
    march = df[df["month"] == MICRO_MONTH]

    pred_test = predict_regime(test, micro_t, thick_t, lpv_cut)
    pred_march = predict_regime(march, micro_t, thick_t, lpv_cut)

    mt = metrics(test["K_star"].values, pred_test)
    mm = metrics(march["K_star"].values, pred_march)

    test_out = test.copy()
    test_out["K_pred"] = pred_test
    test_out["regime"] = np.where(test_out["lots_per_visit"] < lpv_cut, "micro", "thick")

    return dict(
        label=label,
        lpv_cut=lpv_cut,
        micro=micro_t,
        thick=thick_t,
        test_mae=mt["mae"],
        test_r=mt["r"],
        march_mae=mm["mae"],
        march_r=mm["r"],
        test_out=test_out,
    )


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--csv", default="")
    args = ap.parse_args()

    df = pd.read_csv(args.csv or latest_fit_csv())
    need = ["K_star", "lots_per_visit", "visits_per_1k", "rv_ticks"]
    df = df.dropna(subset=need)
    df = df[(df["lots_per_visit"] > 0) & (df["visits_per_1k"] > 0) & (df["K_star"] > 0)]
    print(f"loaded {len(df)} sessions\n")

    bundles = []
    specs = [
        ("simple lpv | lpv", KModel("micro-lpv", feat_lpv), KModel("thick-lpv", feat_lpv)),
        ("micro lpv+rv | thick lpv", KModel("micro-lpv+rv", feat_lpv_rv), KModel("thick-lpv", feat_lpv)),
        ("bivariate (old)", KModel("micro-biv", feat_lpv_vis), KModel("thick-biv", feat_lpv_vis)),
    ]
    for cut in (5.0, 6.0):
        for label, micro, thick in specs:
            b = eval_bundle(df, micro, thick, cut, label)
            bundles.append(b)

    print("=== comparison (test=2021-02) ===")
    print(f"{'cut':>4s}  {'spec':28s}  {'teMAE':>7s}  {'te r':>6s}  {'MarMAE':>7s}  {'Mar r':>6s}")
    for b in bundles:
        print(
            f"{b['lpv_cut']:4.1f}  {b['label']:28s}  {b['test_mae']:7.1f}  {b['test_r']:6.3f}  "
            f"{b['march_mae']:7.1f}  {b['march_r']:6.3f}"
        )

    best = min(bundles, key=lambda x: x["test_mae"] + 0.3 * x["march_mae"])
    print(f"\n--- best blend: cut={best['lpv_cut']}  {best['label']} ---")
    print(best["micro"].describe())
    print(best["thick"].describe())
    print()

    show = best["test_out"]
    show["K_err"] = show["K_pred"] - show["K_star"]
    print(f"=== {TEST_MONTH} sessions (cut={best['lpv_cut']}) ===")
    print(
        show[["session", "lots_per_visit", "rv_ticks", "regime", "K_star", "K_pred", "K_err"]].to_string(
            index=False, float_format=lambda x: f"{x:8.1f}"
        )
    )

    tag = Path(args.csv or latest_fit_csv()).stem.replace("session_fit_", "")
    out_dir = SWEEPS_DIR / "figures"
    out_dir.mkdir(parents=True, exist_ok=True)
    lpv_cut = best["lpv_cut"]
    micro_t, thick_t = best["micro"], best["thick"]

    fig, ax = plt.subplots(figsize=(8, 6))
    for month, g in df.groupby("month"):
        ax.scatter(g["lots_per_visit"], g["K_star"], c=COLORS.get(month, "#666"), s=45, alpha=0.8, label=month)
    ax.axvline(lpv_cut, color="k", ls="--", alpha=0.5, label=f"cut={lpv_cut}")

    med_vis = df["visits_per_1k"].median()
    for grid, model, style in (
        (np.linspace(0.5, lpv_cut * 0.999, 50), micro_t, "r-"),
        (np.linspace(lpv_cut, df["lots_per_visit"].max(), 50), thick_t, "b-"),
    ):
        fake = pd.DataFrame(
            {
                "lots_per_visit": grid,
                "visits_per_1k": np.full(len(grid), med_vis),
                "rv_ticks": np.full(len(grid), df["rv_ticks"].median()),
            }
        )
        ax.plot(grid, model.predict(fake), style, lw=2)

    ax.scatter(
        show["lots_per_visit"],
        show["K_pred"],
        facecolors="none",
        edgecolors="black",
        s=90,
        linewidths=1.5,
        label=f"{TEST_MONTH} pred",
    )
    ax.set_xscale("log")
    ax.set_yscale("log")
    ax.set_xlabel("lots / visit")
    ax.set_ylabel("K (log scale)")
    ax.set_title(f"Best: cut={lpv_cut}  {best['label']}")
    ax.legend(fontsize=7)
    ax.grid(True, alpha=0.3, which="both")
    fig_path = out_dir / f"regime_best_{tag}.png"
    fig.tight_layout()
    fig.savefig(fig_path, dpi=140)
    plt.close(fig)
    print(f"\nwrote {fig_path}")

    csv_path = SWEEPS_DIR / f"regime_best_{tag}.csv"
    show.to_csv(csv_path, index=False)
    print(f"wrote {csv_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
