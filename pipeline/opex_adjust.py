"""Adjust OI deltas on monthly OPEX Fridays (3rd Friday) to reduce expiry-roll artifacts."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Literal

import numpy as np
import pandas as pd

OpexAdjustMethod = Literal[
    "side_total_mean_prop",
    "side_total_mean_uniform",
    "side_total_median_prop",
    "contract_side_pooled_mean",
    "contract_side_pooled_median",
    "net_total_mean_uniform",
]

DEFAULT_OPEX_ADJUST: OpexAdjustMethod | None = None

OPEX_ADJUST_METHODS: tuple[str, ...] = (
    "side_total_mean_prop",
    "side_total_mean_uniform",
    "side_total_median_prop",
    "contract_side_pooled_mean",
    "contract_side_pooled_median",
    "net_total_mean_uniform",
)


def is_opex_friday(trade_date: date) -> bool:
    """CME monthly index options: 3rd Friday of calendar month (trade date)."""
    if trade_date.weekday() != 4:
        return False
    return 15 <= trade_date.day <= 21


@dataclass
class OpexOiSamples:
    """Collected contract-level oi_delta on OPEX Fridays (pass 1)."""

    side_sums: list[tuple[float, float]] = field(default_factory=list)
    call_deltas: list[float] = field(default_factory=list)
    put_deltas: list[float] = field(default_factory=list)

    def record(self, oi_delta: pd.DataFrame) -> None:
        if oi_delta.empty:
            self.side_sums.append((0.0, 0.0))
            return
        call = oi_delta.loc[oi_delta["side"] == "call", "oi_delta"]
        put = oi_delta.loc[oi_delta["side"] == "put", "oi_delta"]
        c_sum = float(call.sum()) if len(call) else 0.0
        p_sum = float(put.sum()) if len(put) else 0.0
        self.side_sums.append((c_sum, p_sum))
        self.call_deltas.extend(float(x) for x in call.tolist())
        self.put_deltas.extend(float(x) for x in put.tolist())

    def baseline(self, method: OpexAdjustMethod) -> dict[str, float]:
        call_sums = [c for c, _ in self.side_sums]
        put_sums = [p for _, p in self.side_sums]
        net_sums = [c + p for c, p in self.side_sums]
        out: dict[str, float] = {}
        if method in ("side_total_mean_prop", "side_total_mean_uniform"):
            out["call"] = float(np.mean(call_sums)) if call_sums else 0.0
            out["put"] = float(np.mean(put_sums)) if put_sums else 0.0
        elif method == "side_total_median_prop":
            out["call"] = float(np.median(call_sums)) if call_sums else 0.0
            out["put"] = float(np.median(put_sums)) if put_sums else 0.0
        elif method == "contract_side_pooled_mean":
            out["call"] = float(np.mean(self.call_deltas)) if self.call_deltas else 0.0
            out["put"] = float(np.mean(self.put_deltas)) if self.put_deltas else 0.0
        elif method == "contract_side_pooled_median":
            out["call"] = float(np.median(self.call_deltas)) if self.call_deltas else 0.0
            out["put"] = float(np.median(self.put_deltas)) if self.put_deltas else 0.0
        elif method == "net_total_mean_uniform":
            out["net"] = float(np.mean(net_sums)) if net_sums else 0.0
        else:
            raise ValueError(method)
        return out


def adjust_oi_delta_opex(
    oi_delta: pd.DataFrame,
    method: OpexAdjustMethod,
    baselines: dict[str, float],
) -> pd.DataFrame:
    """
    On OPEX Friday: adjusted ΔOI = raw ΔOI minus OPEX baseline (method-specific).

    Does not mutate input.
    """
    if oi_delta.empty:
        return oi_delta.copy()

    out = oi_delta.copy()

    if method == "net_total_mean_uniform":
        net_b = baselines.get("net", 0.0)
        n = len(out)
        if n:
            out["oi_delta"] = out["oi_delta"] - net_b / n
        return out

    for side, key in (("call", "call"), ("put", "put")):
        b = baselines.get(key, 0.0)
        mask = out["side"] == side
        sub_idx = out.index[mask]
        if len(sub_idx) == 0:
            continue
        vals = out.loc[sub_idx, "oi_delta"]
        side_sum = float(vals.sum())
        n_side = len(sub_idx)

        if method in ("side_total_mean_prop", "side_total_median_prop"):
            if side_sum != 0.0:
                out.loc[sub_idx, "oi_delta"] = vals - vals / side_sum * b
            else:
                out.loc[sub_idx, "oi_delta"] = vals - b / n_side
        elif method == "side_total_mean_uniform":
            out.loc[sub_idx, "oi_delta"] = vals - b / n_side
        elif method in ("contract_side_pooled_mean", "contract_side_pooled_median"):
            out.loc[sub_idx, "oi_delta"] = vals - b
        else:
            raise ValueError(method)

    return out
