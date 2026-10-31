#!/usr/bin/env python3
"""Scatter K*/W* vs features; hold-out fit train 2018+2019 → test 2021+March."""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import Callable

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from paths import SWEEPS_DIR

TRAIN_MONTHS = ("2018-04", "2019-11")
TEST_MONTHS = ("2021-02", "2022-03")
MARCH = "2022-03"
K_CLIP = (50.0, 5000.0)
COLORS = {
    "2018-04": "#2563eb",
    "2019-11": "#7c3aed",
    "2021-02": "#ea580c",
    "2022-03": "#dc2626",
}


def latest_fit_csv() -> Path:
    files = sorted(SWEEPS_DIR.glob("session_fit_*.csv"))
    if not files:
        raise SystemExit(f"no session_fit_*.csv in {SWEEPS_DIR} — run fit_session.py first")
    return files[-1]


def fit_linear(X: np.ndarray, y: np.ndarray) -> np.ndarray:
    X1 = np.column_stack([np.ones(len(X)), X])
    coef, _, _, _ = np.linalg.lstsq(X1, y, rcond=None)
    return coef


def predict_linear(coef: np.ndarray, X: np.ndarray) -> np.ndarray:
    if X.ndim == 1:
        X = X.reshape(-1, 1)
    X1 = np.column_stack([np.ones(len(X)), X])
    return X1 @ coef


def clip_k(k: np.ndarray) -> np.ndarray:
    return np.clip(k, K_CLIP[0], K_CLIP[1])


def metrics(y: np.ndarray, yhat: np.ndarray) -> dict[str, float]:
    err = yhat - y
    r = float(np.corrcoef(y, yhat)[0, 1]) if len(y) > 2 and np.std(yhat) > 0 else float("nan")
    return dict(mae=float(np.mean(np.abs(err))), rmse=float(np.sqrt(np.mean(err**2))), r=r)


def eval_model(name: str, fn: Callable, train: pd.DataFrame, test: pd.DataFrame) -> dict:
    pred_tr = clip_k(fn(train))
    pred_te = clip_k(fn(test))
    mt = metrics(train["K_star"].values, pred_tr)
    me = metrics(test["K_star"].values, pred_te)
    mm = metrics(test.loc[test["month"] == MARCH, "K_star"].values, clip_k(fn(test[test["month"] == MARCH])))
    return dict(
        name=name,
        train_mae=mt["mae"],
        test_mae=me["mae"],
        test_r=me["r"],
        march_mae=mm["mae"],
        march_r=mm["r"],
        pred_test=pred_te,
    )


def build_models(train: pd.DataFrame) -> list[tuple[str, Callable[[pd.DataFrame], np.ndarray]]]:
    lpv = train["lots_per_visit"].values
    K = train["K_star"].values.astype(float)
    models: list[tuple[str, Callable]] = []

    c1 = fit_linear(lpv.reshape(-1, 1), K)
    models.append(("linear: K ~ a + b*lpv", lambda d: predict_linear(c1, d["lots_per_visit"].values.reshape(-1, 1))))

    c2 = fit_linear((1.0 / lpv).reshape(-1, 1), K)
    models.append(("linear: K ~ a + b/lpv", lambda d: predict_linear(c2, (1.0 / d["lots_per_visit"].values).reshape(-1, 1))))

    log_lpv = np.log(lpv).reshape(-1, 1)
    log_K = np.log(K)
    c3 = fit_linear(log_lpv, log_K)
    a0, b0 = c3[0], c3[1]
    models.append(
        (
            f"power: K = {np.exp(a0):.0f} * lpv^{b0:.2f}",
            lambda d, c=c3: np.exp(predict_linear(c, np.log(d["lots_per_visit"].values).reshape(-1, 1))),
        )
    )

    v1k = np.log(train["visits_per_1k"].values).reshape(-1, 1)
    X4 = np.column_stack([log_lpv.ravel(), v1k.ravel()])
    c4 = fit_linear(X4, log_K)
    models.append(
        (
            "log-log: K ~ lpv^a * (vis/1k)^b",
            lambda d, c=c4: np.exp(
                predict_linear(
                    c,
                    np.column_stack(
                        [
                            np.log(d["lots_per_visit"].values),
                            np.log(d["visits_per_1k"].values),
                        ]
                    ),
                )
            ),
        )
    )

    X5 = np.column_stack([log_lpv.ravel(), train["implied_ratio"].values, train["rv_ticks"].values])
    c5 = fit_linear(X5, log_K)
    models.append(
        (
            "log K ~ log(lpv) + implied + rv",
            lambda d, c=c5: np.exp(
                predict_linear(
                    c,
                    np.column_stack(
                        [
                            np.log(d["lots_per_visit"].values),
                            d["implied_ratio"].values,
                            d["rv_ticks"].values,
                        ]
                    ),
                )
            ),
        )
    )

    # piecewise: lpv threshold at median train; separate log-log each side
    med = float(np.median(lpv))
    lo, hi = train[train["lots_per_visit"] <= med], train[train["lots_per_visit"] > med]

    def piecewise(d: pd.DataFrame) -> np.ndarray:
        out = np.zeros(len(d))
        mask_lo = d["lots_per_visit"].values <= med
        if len(lo) >= 3:
            c_lo = fit_linear(np.log(lo["lots_per_visit"].values).reshape(-1, 1), np.log(lo["K_star"].values))
            out[mask_lo] = np.exp(predict_linear(c_lo, np.log(d.loc[mask_lo, "lots_per_visit"].values).reshape(-1, 1)))
        if len(hi) >= 3:
            c_hi = fit_linear(np.log(hi["lots_per_visit"].values).reshape(-1, 1), np.log(hi["K_star"].values))
            out[~mask_lo] = np.exp(
                predict_linear(c_hi, np.log(d.loc[~mask_lo, "lots_per_visit"].values).reshape(-1, 1))
            )
        return out

    models.append((f"piecewise log-log @ lpv={med:.1f}", piecewise))

    return models


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--csv", type=str, default="")
    args = ap.parse_args()

    path = Path(args.csv) if args.csv else latest_fit_csv()
    df = pd.read_csv(path)
    df = df.dropna(subset=["K_star", "W_star", "lots_per_visit", "visits_per_1k", "implied_ratio", "rv_ticks"])
    df = df[(df["lots_per_visit"] > 0) & (df["visits_per_1k"] > 0) & (df["K_star"] > 0)]
    print(f"loaded {path}  ({len(df)} sessions)\n")

    train = df[df["month"].isin(TRAIN_MONTHS)]
    test = df[df["month"].isin(TEST_MONTHS)]
    print(f"train: {TRAIN_MONTHS}  n={len(train)}")
    print(f"test:  {TEST_MONTHS}  n={len(test)}  (March n={(test['month']==MARCH).sum()})\n")

    print("=== hold-out: predict K_star (clipped 50–5000) ===")
    print(f"{'model':42s}  {'trMAE':>7s}  {'teMAE':>7s}  {'te r':>6s}  {'MarMAE':>7s}  {'Mar r':>6s}")
    results = []
    for name, fn in build_models(train):
        r = eval_model(name, fn, train, test)
        results.append(r)
        print(
            f"  {name:42s}  {r['train_mae']:7.1f}  {r['test_mae']:7.1f}  {r['test_r']:6.3f}  "
            f"{r['march_mae']:7.1f}  {r['march_r']:6.3f}"
        )

    best = min(results, key=lambda x: x["march_mae"])
    print(f"\n  best on March MAE: {best['name']}\n")

    test = test.copy()
    test["K_pred"] = best["pred_test"]

    # W: log-log on visits/1k
    log_w = np.log(train["W_star"].values)
    cW = fit_linear(np.log(train["visits_per_1k"].values).reshape(-1, 1), log_w)
    test["W_pred"] = np.exp(predict_linear(cW, np.log(test["visits_per_1k"].values).reshape(-1, 1)))
    wm = metrics(test["W_star"].values, test["W_pred"].values)
    print(f"W power law ~ (vis/1k)^b  test MAE={wm['mae']:.1f}  r={wm['r']:.3f}\n")

    out_dir = SWEEPS_DIR / "figures"
    out_dir.mkdir(parents=True, exist_ok=True)
    tag = path.stem.replace("session_fit_", "")

    # log-log scatter + power-law curve (fit on train only)
    c_pow = fit_linear(np.log(train["lots_per_visit"].values).reshape(-1, 1), np.log(train["K_star"].values))
    grid = np.linspace(df["lots_per_visit"].min(), df["lots_per_visit"].max(), 100)
    curve = np.exp(predict_linear(c_pow, np.log(grid).reshape(-1, 1)))

    fig, axes = plt.subplots(1, 2, figsize=(12, 5))
    ax = axes[0]
    for month, g in df.groupby("month"):
        ax.scatter(g["lots_per_visit"], g["K_star"], c=COLORS.get(month, "#666"), label=month, alpha=0.75, s=40)
    ax.plot(grid, clip_k(curve), "k-", lw=2, label="train power law")
    ax.set_xscale("log")
    ax.set_yscale("log")
    ax.set_xlabel("lots / visit (log)")
    ax.set_ylabel("K_star (log)")
    ax.set_title("Log-log: optimal hold vs lots/visit")
    ax.legend(fontsize=7)
    ax.grid(True, alpha=0.3, which="both")

    ax = axes[1]
    for month, g in test.groupby("month"):
        ax.scatter(g["K_star"], g["K_pred"], c=COLORS.get(month, "#666"), label=month, alpha=0.85, s=50)
    lim = [50, max(test["K_star"].max(), test["K_pred"].max()) * 1.1]
    ax.plot(lim, lim, "k--", alpha=0.4)
    ax.set_xlim(lim)
    ax.set_ylim(lim)
    ax.set_xlabel("actual K_star")
    ax.set_ylabel("predicted K")
    ax.set_title(f"Test — {best['name'][:30]}")
    ax.legend(fontsize=8)
    ax.grid(True, alpha=0.3)
    fig.tight_layout()
    fig1 = out_dir / f"K_loglog_{tag}.png"
    fig.savefig(fig1, dpi=140)
    plt.close(fig)
    print(f"wrote {fig1}")

    pred_path = SWEEPS_DIR / f"holdout_{tag}.csv"
    test.to_csv(pred_path, index=False)
    print(f"wrote {pred_path}")

    print("\n=== March sessions (actual vs predicted K) ===")
    mar = test[test["month"] == MARCH][
        ["session", "lots_per_visit", "visits_per_1k", "implied_ratio", "K_star", "K_pred"]
    ].copy()
    mar["K_err"] = mar["K_pred"] - mar["K_star"]
    print(mar.to_string(index=False, float_format=lambda x: f"{x:8.1f}"))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
