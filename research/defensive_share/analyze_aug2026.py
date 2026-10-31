#!/usr/bin/env python3
"""Deploy-rule OOS test on 2026-08 (all-outrights batch)."""
from __future__ import annotations

import random
import statistics as st

import numpy as np
import pandas as pd

from analyze_gate import route_session
from backtest_core import WORK_DEFENSE, WORK_K, WORK_W, WORK_Z, backtest_kw
from engine import Config, load_month, run, session_features, split_stats, visit_closes
from fit_session import visit_volume_stats
from paths import MO_DIR, VISIT_PATHS, visit_paths
from regime_core import LPV_CUT_DEFAULT

FRAC_THR = 0.500
MONTH = "2026-08"
N_BOOT = 8000


def tercile_gap(trades: list[tuple[float, float]]) -> dict:
    if len(trades) < 15:
        return dict(gap=float("nan"), gap_sd=float("nan"), n=len(trades))
    s = sorted(t[0] for t in trades)
    n = len(s)
    hi = [p for sh, p in trades if sh >= s[2 * n // 3]]
    lo = [p for sh, p in trades if sh <= s[n // 3]]
    if len(hi) < 5 or len(lo) < 5:
        return dict(gap=float("nan"), gap_sd=float("nan"), n=len(trades))
    gap = st.mean(hi) - st.mean(lo)
    sd = st.pstdev([p for _, p in trades])
    return dict(gap=gap, gap_sd=gap / sd if sd else float("nan"), n=len(trades))


def session_table() -> pd.DataFrame:
    mo = str(MO_DIR / f"{MONTH}.csv")
    cfg = Config(w_visits=WORK_W, hold_k=500, z=WORK_Z, defense=WORK_DEFENSE, entry="zero")
    vpaths = visit_paths()
    month = load_month(mo, cfg, visit_paths=vpaths)
    vs = visit_volume_stats(vpaths, set(month.by))
    rows = []
    for si, session in enumerate(sorted(month.by)):
        if si < cfg.min_prior:
            continue
        feats = session_features(
            session, month.by[session], month.vis.get(session, []), month.D[session]
        )
        lpv = vs.get(session, {}).get("lots_per_visit", float("nan"))
        rows.append(dict(session=session, month=MONTH, lots_per_visit=lpv, **feats))
    return pd.DataFrame(rows)


def collect(params: dict[str, tuple[int, int]]) -> list[tuple[float, float]]:
    mo = str(MO_DIR / f"{MONTH}.csv")
    cfg = Config(w_visits=WORK_W, hold_k=500, z=WORK_Z, defense=WORK_DEFENSE, entry="zero")
    vpaths = visit_paths()
    month = load_month(mo, cfg, visit_paths=vpaths)
    vc = visit_closes(vpaths, set(month.by))
    trades = []
    for session in sorted(month.by):
        kw = params.get(session)
        if kw is None:
            continue
        k, w = kw
        scfg = Config(w_visits=int(w), hold_k=int(k), z=WORK_Z, defense=WORK_DEFENSE, entry="zero", min_prior=0)
        trades.extend(run(month, scfg, vc, only_session=session))
    return [(sh, p) for sh, p in trades if sh is not None]


def boot_p(trades: list[tuple[float, float]]) -> float:
    gaps = []
    for _ in range(N_BOOT):
        s = random.choices(trades, k=len(trades))
        g = tercile_gap(s)
        if not np.isnan(g["gap"]):
            gaps.append(g["gap"])
    return float(np.mean(np.array(gaps) <= 0))


def main() -> int:
    random.seed(42)
    if not (MO_DIR / f"{MONTH}.csv").exists():
        raise SystemExit(f"missing {MO_DIR / f'{MONTH}.csv'} — run scripts/run_aug2026.sh first")

    sess = session_table()
    all_p = {s: (WORK_K, WORK_W) for s in sess["session"]}
    dep_p = {}
    for r in sess.itertuples(index=False):
        class R:
            pass
        row = R()
        row.lots_per_visit = r.lots_per_visit
        row.frac_div_pos = r.frac_div_pos
        row.session = r.session
        kw = route_session(row, lpv_cut=LPV_CUT_DEFAULT, frac_thr=FRAC_THR)
        if kw:
            dep_p[r.session] = kw

    trades_all = collect(all_p)
    trades_dep = collect(dep_p)
    ga = tercile_gap(trades_all)
    gd = tercile_gap(trades_dep)

    print(f"=== {MONTH} deploy rule (volume front month) ===")
    print(f"  train-calibrated gate: lpv>={LPV_CUT_DEFAULT} or frac_div_pos<{FRAC_THR}")
    print(f"  sessions: all={len(all_p)}  deploy={len(dep_p)}")
    print()
    for label, g, trades, p in [
        ("all sessions fixed", ga, trades_all, boot_p(trades_all)),
        ("deploy rule", gd, trades_dep, boot_p(trades_dep)),
    ]:
        print(f"  {label:22s}  n={int(g['n']):4d}  gap={g['gap']:+.2f}  gap_sd={g['gap_sd']:+.3f}  p(gap<=0)={p:.3f}")

    print("\n  session routing:")
    show = sess[["session", "lots_per_visit", "frac_div_pos", "session_vol"]].copy()
    show["trade"] = show["session"].map(lambda s: "Y" if s in dep_p else "N")
    print(show.to_string(index=False, float_format=lambda x: f"{x:8.3f}"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
