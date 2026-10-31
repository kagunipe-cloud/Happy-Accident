"""Session contract volume baselines for zone/break %% (live-friendly denominators)."""
from __future__ import annotations

import json
from pathlib import Path

def session_contracts(session_dir: Path) -> int:
    meta = json.loads((session_dir / "meta.json").read_text())
    return int(meta["contracts"])


def load_contracts_series(sessions: list[Path]) -> list[int]:
    return [session_contracts(p) for p in sessions]


def rolling_prior_baseline_from_series(contracts: list[int], session_index: int, lookback: int) -> int:
    lookback = max(1, int(lookback))
    start = max(0, session_index - lookback)
    prior = contracts[start:session_index]
    if not prior:
        return contracts[session_index]
    return max(1, int(round(sum(prior) / len(prior))))


def rolling_prior_baseline(sessions: list[Path], session_index: int, lookback: int) -> int:
    """Mean contracts from prior sessions only (no lookahead on current day)."""
    return rolling_prior_baseline_from_series(_contracts_cache(sessions), session_index, lookback)


_CONTRACTS_CACHE: dict[int, list[int]] = {}


def _contracts_cache(sessions: list[Path]) -> list[int]:
    key = id(sessions)
    if key not in _CONTRACTS_CACHE:
        _CONTRACTS_CACHE[key] = load_contracts_series(sessions)
    return _CONTRACTS_CACHE[key]


def baselines_for_day(
    contracts: list[int], session_index: int, lookbacks: list[int]
) -> dict[int, int]:
    return {
        lb: rolling_prior_baseline_from_series(contracts, session_index, lb) for lb in lookbacks
    }


def volume_baseline_for_day(
    sessions: list[Path],
    session_index: int,
    *,
    mode: str = "session_final",
    lookback: int = 20,
    contracts: list[int] | None = None,
) -> int:
    c = contracts if contracts is not None else _contracts_cache(sessions)
    if mode == "session_final":
        return c[session_index]
    if mode == "rolling_prior":
        return rolling_prior_baseline_from_series(c, session_index, lookback)
    raise ValueError(f"unknown volume basis mode: {mode}")
