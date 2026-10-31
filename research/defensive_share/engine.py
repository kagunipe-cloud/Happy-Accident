"""Defensive-share backtest engine — configurable hold, localization, signal."""
from __future__ import annotations

import bisect
import csv
import hashlib
import json
import math
import random
import statistics as st
import collections
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np

from paths import MO_DIR, SWEEPS_DIR, VISIT_PATHS

A_RATE_DEFAULT = 2 / 11.0
WARM_DEFAULT = 10
MINS_DEFAULT = 50
MIN_PRIOR_DEFAULT = 3
MINHOLD_LOTS_DEFAULT = 10_000
Z_DEFAULT = 20
W_LOTS_DEFAULT = 10_000
P_DEFAULT = 90
COL_DEFAULT = "absorption_norm"
ANCHOR_MONTH = "2018-04"
MIN_VISITS_LABEL = 20
COST_TICKS = 1.0


@dataclass(frozen=True)
class Config:
    col: str = COL_DEFAULT
    p: int = P_DEFAULT
    min_prior: int = MIN_PRIOR_DEFAULT
    mins: int = MINS_DEFAULT
    warm: int = WARM_DEFAULT
    a_rate: float = A_RATE_DEFAULT
    z: int = Z_DEFAULT
    w_lots: int | None = W_LOTS_DEFAULT
    w_visits: int | None = None
    hold_k: int | None = None
    hold_lots: int | None = MINHOLD_LOTS_DEFAULT
    entry: str = "zero"
    defense: str = "median"
    include_implied_visits: bool = True
    min_visits_label: int = MIN_VISITS_LABEL
    cost_ticks: float = COST_TICKS

    def __post_init__(self) -> None:
        if self.w_visits is not None:
            object.__setattr__(self, "w_lots", None)
        elif self.w_lots is None:
            object.__setattr__(self, "w_lots", W_LOTS_DEFAULT)
        if self.hold_k is not None:
            object.__setattr__(self, "hold_lots", None)
        elif self.hold_lots is None:
            object.__setattr__(self, "hold_lots", MINHOLD_LOTS_DEFAULT)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def config_id(self) -> str:
        blob = json.dumps(self.to_dict(), sort_keys=True)
        return hashlib.sha256(blob.encode()).hexdigest()[:12]


@dataclass
class MonthData:
    label: str
    by: dict[str, list[dict]]
    D: dict[str, list[dict]]
    vis: dict[str, list[tuple]]
    G: dict[str, tuple]


def load_bkt(p: Path | str) -> dict[str, list[dict]]:
    by: dict[str, list[dict]] = {}
    with open(p, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            by.setdefault(r["session"], []).append(r)
    return by


def load_vis(
    paths: list[Path],
    want: set[str],
    *,
    include_implied: bool = True,
) -> dict[str, list[tuple]]:
    """(clock_close, price_ticks, side, defensive_flag)."""
    vis: dict[str, list[tuple]] = collections.defaultdict(list)
    for p in paths:
        with open(p, encoding="utf-8") as f:
            rd = csv.reader(f)
            h = next(rd)
            I = {k: i for i, k in enumerate(h)}
            for r in rd:
                s = r[I["session"]]
                if s not in want:
                    continue
                D = int(r[I["D"]])
                if not include_implied and D == 0:
                    continue
                V = int(r[I["V"]])
                vis[s].append(
                    (
                        int(r[I["clock_close"]]),
                        round(float(r[I["price"]]) * 100),
                        r[I["side"]],
                        1 if V > D else 0,
                    )
                )
    return vis


def visit_closes(paths: list[Path], want: set[str]) -> dict[str, list[int]]:
    out: dict[str, list[int]] = collections.defaultdict(list)
    for p in paths:
        with open(p, encoding="utf-8") as f:
            rd = csv.reader(f)
            h = next(rd)
            I = {k: i for i, k in enumerate(h)}
            for r in rd:
                s = r[I["session"]]
                if s not in want:
                    continue
                out[s].append(int(r[I["clock_close"]]))
    return {s: sorted(v) for s, v in out.items()}


def visits_between(closes: list[int], k0: int, k1: int) -> int:
    return bisect.bisect_right(closes, k1) - bisect.bisect_right(closes, k0)


def localize_k0(closes: list[int], k: int, cfg: Config) -> int:
    if cfg.w_visits is not None:
        hi = bisect.bisect_right(closes, k)
        lo = max(0, hi - cfg.w_visits)
        return closes[lo - 1] if lo > 0 else 0
    w = cfg.w_lots or W_LOTS_DEFAULT
    return max(0, k - w)


def median_lots_per_visit(paths: list[Path], sessions: set[str]) -> float | None:
    tot: dict[str, list[int]] = collections.defaultdict(lambda: [0, 0])
    for p in paths:
        with open(p, encoding="utf-8") as f:
            rd = csv.reader(f)
            h = next(rd)
            I = {k: i for i, k in enumerate(h)}
            for r in rd:
                s = r[I["session"]]
                if s not in sessions:
                    continue
                tot[s][0] += int(r[I["V"]])
                tot[s][1] += 1
    lpvs = [v / n for v, n in tot.values() if n > 0]
    return st.median(lpvs) if lpvs else None


def anchor_k_visits(
    visit_paths: list[Path] | None = None,
    mo_dir: Path = MO_DIR,
    anchor: str = ANCHOR_MONTH,
) -> tuple[int, float]:
    visit_paths = visit_paths or VISIT_PATHS
    mo = mo_dir / f"{anchor}.csv"
    if not mo.exists():
        raise SystemExit(f"missing anchor month: {mo}")
    by = load_bkt(mo)
    lpv = median_lots_per_visit(visit_paths, set(by))
    if not lpv:
        raise SystemExit(f"no visits for anchor month {anchor}")
    return round(MINHOLD_LOTS_DEFAULT / lpv), lpv


def build_grids(by: dict, vis: dict) -> dict:
    G = {}
    for s in by:
        pts = [(int(x["bucket_start_contracts"]), float(x["mid"]) * 100) for x in by[s]]
        nb = pts[-1][0] // 1000 + 2
        pmin = int(min(p for _, p in pts)) - 200
        npx = int(max(p for _, p in pts)) - pmin + 200 + 1
        N = {"B": np.zeros((npx, nb), np.int32), "A": np.zeros((npx, nb), np.int32)}
        S = {"B": np.zeros((npx, nb), np.int32), "A": np.zeros((npx, nb), np.int32)}
        for k, pt, sd, su in vis.get(s, []):
            j = min(k // 1000, nb - 1)
            i = pt - pmin
            if 0 <= i < npx:
                N[sd][i, j] += 1
                S[sd][i, j] += su
        for sd in "BA":
            N[sd] = np.cumsum(N[sd], 1)
            S[sd] = np.cumsum(S[sd], 1)
        G[s] = (N, S, pmin, npx, nb)
    return G


def prep(by: dict, cfg: Config) -> dict[str, list[dict]]:
    D: dict[str, list[dict]] = {}
    for s in sorted(by):
        eA = eP = 0.0
        pa = pp = None
        recs = []
        for i, r in enumerate(by[s]):
            a = float(r[cfg.col])
            mid = float(r["mid"])
            dA = 0.0 if pa is None else 4.0 * (a - pa)
            dP = 0.0 if pp is None else 4.0 * (mid - pp) * 100
            pa, pp = a, mid
            eA = (1 - cfg.a_rate) * eA + cfg.a_rate * dA
            eP = (1 - cfg.a_rate) * eP + cfg.a_rate * dP
            if i < cfg.warm:
                continue
            recs.append(dict(k=int(r["bucket_start_contracts"]), mid=mid, dA=eA, dP=eP))
        sa = sp = n = 0.0
        for j, x in enumerate(recs):
            sa += x["dA"] ** 2
            sp += x["dP"] ** 2
            n += 1
            x["div"] = (
                None
                if j < cfg.mins
                else x["dA"] / math.sqrt(sa / n) - x["dP"] / math.sqrt(sp / n)
            )
        D[s] = recs
    return D


def load_month(
    mo_path: Path | str,
    cfg: Config,
    *,
    visit_paths: list[Path] | None = None,
) -> MonthData:
    visit_paths = visit_paths or VISIT_PATHS
    label = Path(mo_path).stem
    by = load_bkt(mo_path)
    sessions = set(by)
    vis = load_vis(visit_paths, sessions, include_implied=cfg.include_implied_visits)
    return MonthData(
        label=label,
        by=by,
        D=prep(by, cfg),
        vis=vis,
        G=build_grids(by, vis),
    )


def load_all_months(
    mo_files: list[str],
    cfg: Config,
    *,
    visit_paths: list[Path] | None = None,
) -> tuple[list[MonthData], dict[str, list[int]]]:
    visit_paths = visit_paths or VISIT_PATHS
    months = [load_month(f, cfg, visit_paths=visit_paths) for f in mo_files]
    all_sess = set()
    for m in months:
        all_sess.update(m.by)
    vclose = visit_closes(visit_paths, all_sess)
    return months, vclose


def run(
    month: MonthData,
    cfg: Config,
    vclose: dict[str, list[int]],
    *,
    only_session: str | None = None,
) -> list[tuple[float | None, float]]:
    mode = cfg.entry

    def share(s: str, k: int, p: float, side: str) -> float | None:
        N, S, pmin, npx, nb = month.G[s]
        closes = vclose.get(s, [])
        k0 = localize_k0(closes, k, cfg)
        j = min(k // 1000, nb - 1)
        j0 = min(k0 // 1000, nb - 1)
        i0 = max(0, int(p * 100) - pmin - cfg.z)
        i1 = min(npx - 1, int(p * 100) - pmin + cfg.z)
        n = int(N[side][i0 : i1 + 1, j].sum() - N[side][i0 : i1 + 1, j0].sum())
        d = int(S[side][i0 : i1 + 1, j].sum() - S[side][i0 : i1 + 1, j0].sum())
        return d / n if n >= cfg.min_visits_label else None

    def held(k0: int, k1: int, sess: str) -> bool:
        if cfg.hold_k is not None:
            closes = vclose.get(sess, [])
            return visits_between(closes, k0, k1) >= cfg.hold_k
        lots = cfg.hold_lots or MINHOLD_LOTS_DEFAULT
        return k1 - k0 >= lots

    sess = sorted(month.D)
    hist: list[float] = []
    out: list[tuple[float | None, float]] = []
    for si, s in enumerate(sess):
        live = [x for x in month.D[s] if x["div"] is not None]
        if si >= cfg.min_prior and hist and live:
            if only_session is None or s == only_session:
                thr = sorted(hist)[int(cfg.p / 100 * (len(hist) - 1))]
                armed = 0.0
                pos = None
                for r in live:
                    d, k, mid = r["div"], r["k"], r["mid"]
                    if pos is None:
                        if abs(d) >= thr and (
                            armed == 0.0 or (d * armed > 0 and abs(d) > abs(armed))
                        ):
                            armed = d
                        fired = armed != 0.0 and (
                            d * armed <= 0
                            if mode == "zero"
                            else (d * armed < 0 and abs(d) >= thr)
                        )
                        if fired:
                            dr = 1 if armed > 0 else -1
                            pos = dict(
                                dir=dr,
                                k=k,
                                mid=mid,
                                sh=share(s, k, mid, "B" if dr > 0 else "A"),
                            )
                            armed = 0.0
                    elif held(pos["k"], k, s) and r["dA"] * pos["dir"] < 0:
                        out.append(
                            (pos["sh"], (mid - pos["mid"]) * 100 * pos["dir"] - cfg.cost_ticks)
                        )
                        pos = None
                if pos is not None:
                    out.append(
                        (
                            pos["sh"],
                            (live[-1]["mid"] - pos["mid"]) * 100 * pos["dir"] - cfg.cost_ticks,
                        )
                    )
        hist.extend(abs(x["div"]) for x in live)
    return [t for t in out if t[0] is not None]


def split_stats(
    trades: list[tuple[float | None, float]],
    defense: str = "median",
    *,
    min_trades: int = 30,
) -> dict[str, float] | None:
    if len(trades) < min_trades:
        return None
    shares = [x[0] for x in trades]
    pnls = [x[1] for x in trades]
    s_sorted = sorted(shares)
    n = len(s_sorted)

    if defense == "median":
        cut = st.median(shares)
        hi = [x[1] for x in trades if x[0] >= cut]
        lo = [x[1] for x in trades if x[0] < cut]
    elif defense == "tercile":
        cut = s_sorted[n // 3]
        cut2 = s_sorted[2 * n // 3]
        hi = [x[1] for x in trades if x[0] >= cut2]
        lo = [x[1] for x in trades if x[0] <= cut]
    elif defense == "quartile":
        cut = s_sorted[n // 4]
        cut2 = s_sorted[3 * n // 4]
        hi = [x[1] for x in trades if x[0] >= cut2]
        lo = [x[1] for x in trades if x[0] <= cut]
    elif defense == "extreme20":
        cut = s_sorted[n // 5]
        cut2 = s_sorted[4 * n // 5]
        hi = [x[1] for x in trades if x[0] >= cut2]
        lo = [x[1] for x in trades if x[0] <= cut]
    elif defense == "fixed55":
        hi = [x[1] for x in trades if x[0] >= 0.55]
        lo = [x[1] for x in trades if x[0] <= 0.45]
    elif defense == "fixed60":
        hi = [x[1] for x in trades if x[0] >= 0.60]
        lo = [x[1] for x in trades if x[0] <= 0.40]
    else:
        raise ValueError(f"unknown defense mode: {defense}")
    if len(hi) < 5 or len(lo) < 5:
        return None
    gap = st.mean(hi) - st.mean(lo)
    sd = st.pstdev(pnls)
    return dict(
        n=float(len(trades)),
        gap=gap,
        sd=sd,
        gap_sd=gap / sd if sd else 0.0,
        mean_pnl=st.mean(pnls),
    )


def march_minus_median_others(gaps: dict[str, float], march: str = "2022-03") -> float | None:
    if march not in gaps:
        return None
    others = [v for k, v in gaps.items() if k != march]
    if not others:
        return None
    return gaps[march] - st.median(others)


random.seed(101)


def boot(v: list[float]) -> tuple[float, float]:
    n = len(v)
    b = sorted(st.mean(random.choices(v, k=n)) for _ in range(6000))
    return st.mean(v), sum(1 for x in b if x <= 0) / 6000


def evaluate_config(
    cfg: Config,
    months: list[MonthData],
    vclose: dict[str, list[int]],
) -> list[dict[str, Any]]:
    cid = cfg.config_id()
    rows = []
    gaps: dict[str, float] = {}
    for month in months:
        trades = run(month, cfg, vclose)
        stats = split_stats(trades, cfg.defense)
        row: dict[str, Any] = {**cfg.to_dict(), "config_id": cid, "month": month.label}
        if stats:
            row.update(stats)
            gaps[month.label] = stats["gap"]
        else:
            row.update(n=float(len(trades)), gap=float("nan"), sd=float("nan"), gap_sd=float("nan"))
        rows.append(row)
    spread = march_minus_median_others(gaps)
    for row in rows:
        row["march_spread"] = spread if spread is not None else float("nan")
    return rows


def save_results(rows: list[dict[str, Any]], path: Path) -> Path:
    import pandas as pd

    path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_parquet(path, index=False)
    return path


def session_features(
    session: str,
    buckets: list[dict],
    vis: list[tuple],
    div_recs: list[dict],
) -> dict[str, float]:
    """Observables for outer-loop / explain-the-optima (no options IV)."""
    vol = int(buckets[-1]["bucket_start_contracts"]) if buckets else 0
    abs_sum = sum(abs(int(r["absorption"])) for r in buckets)
    imp_sum = sum(abs(int(r["implied"])) for r in buckets)
    mids = [float(r["mid"]) for r in buckets]
    dmid = [(mids[i] - mids[i - 1]) * 100 for i in range(1, len(mids))]

    n_vis = len(vis)

    live = [x for x in div_recs if x.get("div") is not None]
    divs = [x["div"] for x in live]
    frac_pos = sum(1 for d in divs if d > 0) / len(divs) if divs else float("nan")
    frac_inc = (
        sum(1 for i in range(1, len(divs)) if divs[i] > divs[i - 1]) / (len(divs) - 1)
        if len(divs) > 1
        else float("nan")
    )

    return dict(
        session_vol=float(vol),
        implied_ratio=imp_sum / abs_sum if abs_sum else float("nan"),
        rv_ticks=float(st.pstdev(dmid)) if len(dmid) > 1 else float("nan"),
        frac_div_pos=frac_pos,
        frac_div_inc=frac_inc,
        n_buckets=float(len(buckets)),
        n_visits=float(n_vis),
    )
