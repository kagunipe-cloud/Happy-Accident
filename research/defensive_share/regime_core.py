"""Shared two-regime K* models."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import numpy as np
import pandas as pd

K_CLIP = (50.0, 5000.0)
W_CLIP = (200.0, 4000.0)
W_GRID = (200, 400, 600, 900, 1200, 2000, 4000)
K_GRID = (50, 100, 200, 400, 800, 1500, 2000, 3000, 5000)
LPV_CUT_DEFAULT = 5.0
MICRO_MONTH = "2022-03"
THICK_MONTHS = ("2018-04", "2019-11")
TEST_MONTH = "2021-02"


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


def snap_grid(values: np.ndarray, grid: tuple[int, ...]) -> np.ndarray:
    g = np.asarray(grid, dtype=float)
    idx = np.abs(values.reshape(-1, 1) - g.reshape(1, -1)).argmin(axis=1)
    return g[idx]


@dataclass
class ParamModel:
    name: str
    target: str
    clip: tuple[float, float]
    features: Callable[[pd.DataFrame], np.ndarray]
    coef: np.ndarray | None = None

    def fit(self, train: pd.DataFrame) -> "ParamModel":
        y = np.log(train[self.target].values.astype(float))
        return ParamModel(self.name, self.target, self.clip, self.features, fit_linear(self.features(train), y))

    def predict(self, d: pd.DataFrame) -> np.ndarray:
        assert self.coef is not None
        return np.clip(np.exp(predict_linear(self.coef, self.features(d))), *self.clip)

    def describe(self) -> str:
        c = self.coef
        assert c is not None
        if len(c) == 2:
            return f"log {self.target} = {c[0]:.2f} + {c[1]:.2f} log(lpv)"
        return (
            f"log {self.target} = {c[0]:.2f} + {c[1]:.2f} log(lpv)"
            f" + {c[2]:.2f} log(vis/1k)"
        )


@dataclass
class KModel:
    name: str
    features: Callable[[pd.DataFrame], np.ndarray]
    coef: np.ndarray | None = None

    def fit(self, train: pd.DataFrame) -> "KModel":
        y = np.log(train["K_star"].values.astype(float))
        return KModel(self.name, self.features, fit_linear(self.features(train), y))

    def predict(self, d: pd.DataFrame) -> np.ndarray:
        assert self.coef is not None
        return np.clip(np.exp(predict_linear(self.coef, self.features(d))), *K_CLIP)

    def describe(self) -> str:
        c = self.coef
        assert c is not None
        if len(c) == 2:
            return f"log K = {c[0]:.2f} + {c[1]:.2f} log(lpv)"
        return f"log K = {c[0]:.2f} + {c[1]:.2f} log(lpv) + {c[2]:.2f} log(vis/1k)"


def feat_lpv(d: pd.DataFrame) -> np.ndarray:
    return np.log(d["lots_per_visit"].values).reshape(-1, 1)


def feat_lpv_vis(d: pd.DataFrame) -> np.ndarray:
    return np.column_stack([np.log(d["lots_per_visit"].values), np.log(d["visits_per_1k"].values)])


def fit_bivariate_regime(df: pd.DataFrame, lpv_cut: float = LPV_CUT_DEFAULT) -> tuple[KModel, KModel]:
    micro = KModel("micro", feat_lpv_vis).fit(df[df["month"] == MICRO_MONTH])
    thick = KModel("thick", feat_lpv_vis).fit(df[df["month"].isin(THICK_MONTHS)])
    return micro, thick


def fit_bivariate_regime_w(df: pd.DataFrame) -> tuple[ParamModel, ParamModel]:
    micro = ParamModel("micro_w", "W_star", W_CLIP, feat_lpv_vis).fit(df[df["month"] == MICRO_MONTH])
    thick = ParamModel("thick_w", "W_star", W_CLIP, feat_lpv_vis).fit(df[df["month"].isin(THICK_MONTHS)])
    return micro, thick


def predict_regime(d: pd.DataFrame, micro: KModel, thick: KModel, lpv_cut: float) -> np.ndarray:
    out = np.zeros(len(d))
    m = d["lots_per_visit"].values < lpv_cut
    if m.any():
        out[m] = micro.predict(d.loc[m])
    if (~m).any():
        out[~m] = thick.predict(d.loc[~m])
    return out


def apply_vol_spike(
    k_base: np.ndarray,
    d: pd.DataFrame,
    *,
    vol_thr: float,
    k_floor: float,
    micro_only: bool = True,
    lpv_cut: float = LPV_CUT_DEFAULT,
) -> np.ndarray:
    """Chop sessions: raise hold floor when session volume is high."""
    out = k_base.copy()
    vol = d["session_vol"].values
    mask = vol >= vol_thr
    if micro_only:
        mask &= d["lots_per_visit"].values < lpv_cut
    out[mask] = np.maximum(out[mask], k_floor)
    return np.clip(out, *K_CLIP)


def apply_chop_spike(
    k_base: np.ndarray,
    d: pd.DataFrame,
    *,
    vol_thr: float,
    rv_thr: float,
    k_floor: float,
    micro_only: bool = True,
    lpv_cut: float = LPV_CUT_DEFAULT,
) -> np.ndarray:
    out = k_base.copy()
    mask = (d["session_vol"].values >= vol_thr) & (d["rv_ticks"].values >= rv_thr)
    if micro_only:
        mask &= d["lots_per_visit"].values < lpv_cut
    out[mask] = np.maximum(out[mask], k_floor)
    return np.clip(out, *K_CLIP)
