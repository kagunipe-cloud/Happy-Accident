"""Shared session-level backtest helpers."""
from __future__ import annotations

from pathlib import Path

from engine import Config, load_month, run, split_stats, visit_closes
from paths import MO_DIR, VISIT_PATHS

WORK_Z = 15
WORK_DEFENSE = "tercile"
WORK_W = 1200
WORK_K = 2000


def backtest_kw(
    month_label: str,
    params: dict[str, tuple[int, int]],
    *,
    z: int = WORK_Z,
    defense: str = WORK_DEFENSE,
    min_trades: int = 15,
) -> dict[str, float] | None:
    mo = str(MO_DIR / f"{month_label}.csv")
    if not Path(mo).exists():
        return None
    cfg = Config(w_visits=WORK_W, hold_k=500, z=z, defense=defense, entry="zero")
    month = load_month(mo, cfg)
    vclose = visit_closes(VISIT_PATHS, set(month.by))
    trades = []
    for session in sorted(month.by):
        kw = params.get(session)
        if kw is None:
            continue
        k, w = kw
        scfg = Config(
            w_visits=int(w),
            hold_k=int(k),
            z=z,
            defense=defense,
            entry="zero",
            min_prior=0,
        )
        trades.extend(run(month, scfg, vclose, only_session=session))
    return split_stats(trades, defense, min_trades=min_trades)


def backtest_sessions(
    month_label: str,
    sessions: dict[str, tuple[int, int] | None],
    **kwargs,
) -> dict[str, float] | None:
    params = {s: kw for s, kw in sessions.items() if kw is not None}
    return backtest_kw(month_label, params, **kwargs)
