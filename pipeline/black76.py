"""Black-76 (options on futures) pricing and IV helpers."""

from __future__ import annotations

import math

from scipy.stats import norm


def _d1_d2(f: float, k: float, t: float, sigma: float) -> tuple[float, float]:
    if t <= 0 or sigma <= 0 or f <= 0 or k <= 0:
        return float("nan"), float("nan")
    vol_sqrt_t = sigma * math.sqrt(t)
    d1 = (math.log(f / k) + 0.5 * sigma * sigma * t) / vol_sqrt_t
    d2 = d1 - vol_sqrt_t
    return d1, d2


def black76_price(
    f: float,
    k: float,
    t: float,
    sigma: float,
    *,
    is_call: bool,
    r: float = 0.05,
) -> float:
    """Undiscounted Black-76 option price (exp(-rT) factored)."""
    if t <= 0 or sigma <= 0:
        return max(0.0, (f - k) if is_call else (k - f))
    d1, d2 = _d1_d2(f, k, t, sigma)
    disc = math.exp(-r * t)
    if is_call:
        return disc * (f * norm.cdf(d1) - k * norm.cdf(d2))
    return disc * (k * norm.cdf(-d2) - f * norm.cdf(-d1))


def implied_vol(
    price: float,
    f: float,
    k: float,
    t: float,
    *,
    is_call: bool,
    r: float = 0.05,
    lo: float = 1e-4,
    hi: float = 5.0,
) -> float | None:
    """Invert Black-76; returns None if no bracket."""
    if price <= 0 or f <= 0 or k <= 0 or t <= 0:
        return None

    intrinsic = max(0.0, (f - k) if is_call else (k - f))
    if price < intrinsic * 0.5:
        return None

    def objective(sig: float) -> float:
        return black76_price(f, k, t, sig, is_call=is_call, r=r) - price

    try:
        f_lo, f_hi = objective(lo), objective(hi)
        if f_lo * f_hi > 0:
            return None
        from scipy.optimize import brentq

        return brentq(objective, lo, hi, maxiter=200)
    except (ValueError, RuntimeError):
        return None
