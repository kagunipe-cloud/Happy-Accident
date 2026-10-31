#!/usr/bin/env python3
"""Bootstrap / permutation significance for deploy rule vs all sessions (hold-out)."""
from __future__ import annotations

import random
import statistics as st

import numpy as np
import pandas as pd

from analyze_gate import route_session
from analyze_spike import latest_fit_csv
from backtest_core import WORK_DEFENSE, WORK_K, WORK_W, WORK_Z
from engine import Config, load_month, run, visit_closes
from paths import MO_DIR, VISIT_PATHS
from regime_core import LPV_CUT_DEFAULT, MICRO_MONTH, TEST_MONTH

FRAC_THR = 0.500
HOLDOUT = (TEST_MONTH, MICRO_MONTH)
N_BOOT = 8000
N_PERM = 10000


def tercile_gap(trades: list[tuple[float, float]]) -> dict[str, float]:
    if len(trades) < 15:
        return dict(gap=float("nan"), gap_sd=float("nan"), n=float(len(trades)))
    shares = [t[0] for t in trades]
    pnls = [t[1] for t in trades]
    s = sorted(shares)
    n = len(s)
    cut, cut2 = s[n // 3], s[2 * n // 3]
    hi = [p for sh, p in trades if sh >= cut2]
    lo = [p for sh, p in trades if sh <= cut]
    if len(hi) < 5 or len(lo) < 5:
        return dict(gap=float("nan"), gap_sd=float("nan"), n=float(len(trades)))
    gap = st.mean(hi) - st.mean(lo)
    sd = st.pstdev(pnls)
    return dict(gap=gap, gap_sd=gap / sd if sd else float("nan"), n=float(len(trades)))


def session_gap(trades: list[tuple[float, float]]) -> float | None:
    g = tercile_gap(trades)
    return None if np.isnan(g["gap"]) else g["gap"]


def session_trades(df: pd.DataFrame, policy_fn) -> list[tuple[float, float]]:
    trades: list[tuple[float, float]] = []
    for month in HOLDOUT:
        part = df[df["month"] == month]
        mo = str(MO_DIR / f"{month}.csv")
        cfg = Config(w_visits=WORK_W, hold_k=500, z=WORK_Z, defense=WORK_DEFENSE, entry="zero")
        md = load_month(mo, cfg)
        vc = visit_closes(VISIT_PATHS, set(md.by))
        for r in part.itertuples(index=False):
            kw = policy_fn(r)
            if kw is None:
                continue
            k, w = kw
            scfg = Config(
                w_visits=int(w), hold_k=int(k), z=WORK_Z, defense=WORK_DEFENSE, entry="zero", min_prior=0
            )
            trades.extend([(sh, p) for sh, p in run(md, scfg, vc, only_session=r.session) if sh is not None])
    return trades


def month_trades(df: pd.DataFrame, month: str, *, deploy: bool) -> list[tuple[float, float]]:
    part = df[df["month"] == month]
    mo = str(MO_DIR / f"{month}.csv")
    cfg = Config(w_visits=WORK_W, hold_k=500, z=WORK_Z, defense=WORK_DEFENSE, entry="zero")
    md = load_month(mo, cfg)
    vc = visit_closes(VISIT_PATHS, set(md.by))
    out: list[tuple[float, float]] = []
    for r in part.itertuples(index=False):
        if deploy:
            if route_session(r, lpv_cut=LPV_CUT_DEFAULT, frac_thr=FRAC_THR) is None:
                continue
        scfg = Config(w_visits=WORK_W, hold_k=WORK_K, z=WORK_Z, defense=WORK_DEFENSE, entry="zero", min_prior=0)
        out.extend([(sh, p) for sh, p in run(md, scfg, vc, only_session=r.session) if sh is not None])
    return out


def all_session_gaps(df: pd.DataFrame) -> list[dict]:
    rows: list[dict] = []
    for month in HOLDOUT:
        part = df[df["month"] == month]
        mo = str(MO_DIR / f"{month}.csv")
        cfg = Config(w_visits=WORK_W, hold_k=500, z=WORK_Z, defense=WORK_DEFENSE, entry="zero")
        md = load_month(mo, cfg)
        vc = visit_closes(VISIT_PATHS, set(md.by))
        for r in part.itertuples(index=False):
            scfg = Config(w_visits=WORK_W, hold_k=WORK_K, z=WORK_Z, defense=WORK_DEFENSE, entry="zero", min_prior=0)
            ts = [(sh, p) for sh, p in run(md, scfg, vc, only_session=r.session) if sh is not None]
            rows.append(
                dict(
                    session=r.session,
                    month=month,
                    gap=session_gap(ts),
                    gated=route_session(r, lpv_cut=LPV_CUT_DEFAULT, frac_thr=FRAC_THR) is not None,
                )
            )
    return rows


def boot_trade_stats(trades: list[tuple[float, float]], n: int = N_BOOT) -> tuple[np.ndarray, np.ndarray]:
    gaps, gaps_sd = [], []
    ntr = len(trades)
    for _ in range(n):
        samp = random.choices(trades, k=ntr)
        g = tercile_gap(samp)
        if not np.isnan(g["gap"]):
            gaps.append(g["gap"])
            gaps_sd.append(g["gap_sd"])
    return np.array(gaps), np.array(gaps_sd)


def ci_p(arr: np.ndarray, null: float = 0.0) -> dict[str, float]:
    lo, hi = np.percentile(arr, [2.5, 97.5])
    return dict(
        mean=float(np.mean(arr)),
        ci_lo=float(lo),
        ci_hi=float(hi),
        p_gt_null=float(np.mean(arr <= null)),
    )


def main() -> int:
    random.seed(42)
    df = pd.read_csv(latest_fit_csv()).dropna(subset=["lots_per_visit", "frac_div_pos"])

    trades_all = session_trades(df, lambda r: (WORK_K, WORK_W))
    trades_dep = session_trades(
        df, lambda r: route_session(r, lpv_cut=LPV_CUT_DEFAULT, frac_thr=FRAC_THR)
    )
    g_all = tercile_gap(trades_all)
    g_dep = tercile_gap(trades_dep)

    print("=" * 72)
    print("HOLD-OUT SIGNIFICANCE (2021-02 + March pooled, trade bootstrap n=8000)")
    print("=" * 72)

    for name, trades, g in [
        ("All sessions fixed", trades_all, g_all),
        ("Deploy rule", trades_dep, g_dep),
    ]:
        bg, bgs = boot_trade_stats(trades)
        cg = ci_p(bg)
        cs = ci_p(bgs)
        sig_gap = "***" if cg["p_gt_null"] < 0.01 else "**" if cg["p_gt_null"] < 0.05 else "*" if cg["p_gt_null"] < 0.10 else "ns"
        sig_sd = "***" if cs["p_gt_null"] < 0.01 else "**" if cs["p_gt_null"] < 0.05 else "*" if cs["p_gt_null"] < 0.10 else "ns"
        print(f"\n{name}  (n_trades={int(g['n'])})")
        print(
            f"  gap:    {g['gap']:+.2f}   95% CI [{cg['ci_lo']:+.2f}, {cg['ci_hi']:+.2f}]   "
            f"P(gap≤0)={cg['p_gt_null']:.3f} {sig_gap}"
        )
        print(
            f"  gap_sd: {g['gap_sd']:+.3f}  95% CI [{cs['ci_lo']:+.3f}, {cs['ci_hi']:+.3f}]  "
            f"P(gap_sd≤0)={cs['p_gt_null']:.3f} {sig_sd}"
        )

    # bootstrap difference deploy - all on pooled hold-out (same trade resampling structure is approximate)
    diffs = []
    for _ in range(N_BOOT):
        sa = random.choices(trades_all, k=len(trades_all))
        sd = random.choices(trades_dep, k=len(trades_dep))
        ga, gd = tercile_gap(sa), tercile_gap(sd)
        if not np.isnan(ga["gap"]) and not np.isnan(gd["gap"]):
            diffs.append(gd["gap"] - ga["gap"])
    cd = ci_p(np.array(diffs))
    print("\nApprox bootstrap: deploy gap − all-sessions gap (independent resamples)")
    print(f"  Δ = {g_dep['gap'] - g_all['gap']:+.2f}   95% CI [{cd['ci_lo']:+.2f}, {cd['ci_hi']:+.2f}]   P(Δ≤0)={cd['p_gt_null']:.3f}")

    sess = all_session_gaps(df)
    gated = [r["gap"] for r in sess if r["gated"] and r["gap"] is not None]
    excl = [r["gap"] for r in sess if not r["gated"] and r["gap"] is not None]

    print("\n" + "=" * 72)
    print(f"SESSION-LEVEL: gated (n={len(gated)}) vs excluded (n={len(excl)})")
    print("=" * 72)
    print(f"  gated mean:    {np.mean(gated):+.2f}   excluded mean: {np.mean(excl):+.2f}")

    sdiffs = []
    for _ in range(N_BOOT):
        sg = random.choices(gated, k=len(gated))
        se = random.choices(excl, k=len(excl))
        sdiffs.append(np.mean(sg) - np.mean(se))
    sd = ci_p(np.array(sdiffs))
    print(f"  Δ session gap: {np.mean(gated) - np.mean(excl):+.2f}   95% CI [{sd['ci_lo']:+.2f}, {sd['ci_hi']:+.2f}]   P(Δ≤0)={sd['p_gt_null']:.3f}")

    all_gaps = [r["gap"] for r in sess if r["gap"] is not None]
    deploy_mean = float(np.mean(gated))
    rand = [float(np.mean(random.sample(all_gaps, len(gated)))) for _ in range(N_PERM)]
    p_perm = float(np.mean(np.array(rand) >= deploy_mean))
    print("\n" + "=" * 72)
    print(f"PERMUTATION: deploy vs random {len(gated)}-of-{len(all_gaps)} session subsets")
    print("=" * 72)
    print(f"  deploy mean session gap: {deploy_mean:+.2f}")
    print(f"  random subset mean:      {np.mean(rand):+.2f}")
    print(f"  P(random ≥ deploy):      {p_perm:.3f}")

    print("\n" + "=" * 72)
    print("BY MONTH (deploy, trade bootstrap)")
    print("=" * 72)
    for month in HOLDOUT:
        t = month_trades(df, month, deploy=True)
        g = tercile_gap(t)
        bg, bgs = boot_trade_stats(t, n=6000)
        cg, cs = ci_p(bg), ci_p(bgs)
        print(
            f"  {month}  n={int(g['n'])}  gap={g['gap']:+.2f}  P(gap≤0)={cg['p_gt_null']:.3f}  "
            f"gap_sd={g['gap_sd']:+.3f}  P(gap_sd≤0)={cs['p_gt_null']:.3f}"
        )

    print("\nNotes: * p<0.10, ** p<0.05, *** p<0.01 (one-sided, H1: edge>0).")
    print("n=22 sessions / 11 gated → low power; treat session tests as suggestive.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
