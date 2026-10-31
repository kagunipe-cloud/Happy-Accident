#!/usr/bin/env python3
"""Overall directional edge + defense gap across all replayed months."""
from __future__ import annotations

import random
import statistics as st
from pathlib import Path

import numpy as np
import pandas as pd

from analyze_gate import route_session
from backtest_core import WORK_DEFENSE, WORK_K, WORK_W, WORK_Z
from engine import Config, load_month, run, session_features, visit_closes
from fit_session import visit_volume_stats
from paths import MO_DIR, visit_paths
from regime_core import LPV_CUT_DEFAULT, MICRO_MONTH, TEST_MONTH, THICK_MONTHS

FRAC_THR = 0.500
ALL_MONTHS = (*THICK_MONTHS, TEST_MONTH, MICRO_MONTH, "2026-08")
HOLDOUT = (TEST_MONTH, MICRO_MONTH)
TRAIN = THICK_MONTHS
N_BOOT = 4000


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


def overall(trades: list[tuple[float, float]]) -> dict:
    pnls = [p for _, p in trades]
    return dict(
        n=len(pnls),
        mean=st.mean(pnls),
        median=st.median(pnls),
        total=sum(pnls),
        win=100 * sum(1 for p in pnls if p > 0) / len(pnls),
    )


def load_cache() -> tuple[dict, dict[str, list[tuple[float, float]]], pd.DataFrame]:
    vpaths = visit_paths()
    cfg = Config(w_visits=WORK_W, hold_k=500, z=WORK_Z, defense=WORK_DEFENSE, entry="zero")
    months: dict[str, tuple] = {}
    trades_by_session: dict[str, list[tuple[float, float]]] = {}
    rows = []

    for month in ALL_MONTHS:
        mo = MO_DIR / f"{month}.csv"
        if not mo.exists():
            continue
        md = load_month(str(mo), cfg, visit_paths=vpaths)
        vc = visit_closes(vpaths, set(md.by))
        vs = visit_volume_stats(vpaths, set(md.by))
        months[month] = (md, vc)
        scfg = Config(
            w_visits=WORK_W, hold_k=WORK_K, z=WORK_Z, defense=WORK_DEFENSE, entry="zero", min_prior=0
        )
        for si, session in enumerate(sorted(md.by)):
            if si < cfg.min_prior:
                continue
            feats = session_features(session, md.by[session], md.vis.get(session, []), md.D[session])
            lpv = vs.get(session, {}).get("lots_per_visit", float("nan"))
            rows.append(
                dict(session=session, month=month, lots_per_visit=lpv, frac_div_pos=feats["frac_div_pos"])
            )
            ts = [(sh, p) for sh, p in run(md, scfg, vc, only_session=session) if sh is not None]
            trades_by_session[session] = ts

    return months, trades_by_session, pd.DataFrame(rows)


def routes(sub: pd.DataFrame) -> tuple[set[str], set[str]]:
    all_s = set(sub["session"])
    dep_s = set()
    for r in sub.itertuples(index=False):
        class R:
            pass

        row = R()
        row.lots_per_visit = r.lots_per_visit
        row.frac_div_pos = r.frac_div_pos
        row.session = r.session
        if route_session(row, lpv_cut=LPV_CUT_DEFAULT, frac_thr=FRAC_THR):
            dep_s.add(r.session)
    return all_s, dep_s


def collect(trades_by_session: dict, sessions: set[str]) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for s in sorted(sessions):
        out.extend(trades_by_session.get(s, []))
    return out


def boot_p(trades: list[tuple[float, float]], *, mean: bool, gap: bool) -> dict[str, float]:
    random.seed(42)
    p_mean = p_gap = float("nan")
    if mean:
        means = [st.mean([p for _, p in random.choices(trades, k=len(trades))]) for _ in range(N_BOOT)]
        p_mean = float(np.mean(np.array(means) <= 0))
    if gap:
        gaps = []
        for _ in range(N_BOOT):
            g = tercile_gap(random.choices(trades, k=len(trades)))
            if not np.isnan(g["gap"]):
                gaps.append(g["gap"])
        p_gap = float(np.mean(np.array(gaps) <= 0))
    return dict(p_mean=p_mean, p_gap=p_gap)


def report(label: str, trades: list[tuple[float, float]], *, boot: bool = False) -> None:
    o = overall(trades)
    g = tercile_gap(trades)
    line = (
        f"  n={o['n']:4d}  mean={o['mean']:+.2f}  median={o['median']:+.2f}  "
        f"total={o['total']:+.0f}  def_gap={g['gap']:+.2f}  win={o['win']:.0f}%"
    )
    print(f"{label}\n{line}")
    if boot:
        bp = boot_p(trades, mean=True, gap=True)
        print(f"  p(mean<=0)={bp['p_mean']:.3f}  p(gap<=0)={bp['p_gap']:.3f}")


def main() -> int:
    _, trades_by_session, df = load_cache()

    print("=== BY MONTH (all sessions | deploy) ===")
    hdr = f"{'month':<10} {'sess':>4} {'dep':>4} | {'n':>5} {'mean':>7} {'total':>8} {'gap':>7} | {'dn':>5} {'dmean':>7} {'dtotal':>8} {'dgap':>7}"
    print(hdr)
    print("-" * len(hdr))
    for month in ALL_MONTHS:
        sub = df[df.month == month]
        if sub.empty:
            continue
        all_s, dep_s = routes(sub)
        ta = collect(trades_by_session, all_s)
        td = collect(trades_by_session, dep_s)
        oa, od = overall(ta), overall(td)
        ga, gd = tercile_gap(ta), tercile_gap(td)
        print(
            f"{month:<10} {len(sub):4d} {len(dep_s):4d} | {oa['n']:5d} {oa['mean']:+7.2f} {oa['total']:+8.0f} {ga['gap']:+7.2f} | "
            f"{od['n']:5d} {od['mean']:+7.2f} {od['total']:+8.0f} {gd['gap']:+7.2f}"
        )

    print("\n=== POOLED ===")
    for label, months in [
        ("train (2018-04 + 2019-11)", TRAIN),
        ("hold-out (2021-02 + 2022-03)", HOLDOUT),
        ("Aug 2026", ("2026-08",)),
        ("all 5 months", ALL_MONTHS),
        ("hold-out + Aug 2026", (*HOLDOUT, "2026-08")),
    ]:
        sub = df[df.month.isin(months)]
        all_s, dep_s = routes(sub)
        ta = collect(trades_by_session, all_s)
        td = collect(trades_by_session, dep_s)
        print(f"\n{label}  ({len(sub)} sessions, {len(dep_s)} deploy)")
        report("  all:", ta)
        report("  deploy:", td)

    all_s, dep_s = routes(df)
    ta = collect(trades_by_session, all_s)
    td = collect(trades_by_session, dep_s)
    print("\n=== ALL 5 MONTHS BOOTSTRAP ===")
    report("all sessions:", ta, boot=True)
    report("deploy rule:", td, boot=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
