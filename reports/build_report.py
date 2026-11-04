#!/usr/bin/env python3
"""Build reports/zone_research_report.html from the latest results.

Recomputes every table from the breakout-retest engine output, so rerunning it (forward_test.py
does this automatically) keeps the report current.

  .venv/bin/python3 reports/build_report.py
"""
from __future__ import annotations

import datetime as dt
import html
import json
import sys
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
V1 = ROOT / "breakout_retest_v1"
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(V1))
from policy import BREAK_GRID, CARRY_MAX, CARRY_MIN, LOOKBACK, POLICY, UNIQUE_TRADE_KEY  # noqa: E402
from research_log import DATA_FIXES, SPEND, TIMELINE, VERSIONS  # noqa: E402

ORIGINAL_BT_END = "2026-09-16"
FREEZE = POLICY["frozen"]["last_seen_session"]
FLOORS = [5, 10, 15, 20, 30, 40, 50, 60, 70, 80, 90, 100]
OUT = HERE / "zone_research_report.html"


def engine_trades() -> tuple[pd.DataFrame, str]:
    fwd = V1 / "forward" / "engine_trades.parquet"
    src = fwd if fwd.exists() else ROOT / "out/mci_clv0/clean_2026-11-03/brt_L20/edges.parquet"
    t = pd.read_parquet(src)
    t = t[t.closed & t.outcome.isin(["win", "loss"]) & (t.lookback == LOOKBACK) & t.break_floor_pct.isin(BREAK_GRID)]
    return t[t.entry_session >= "2025-09-01"], str(src.relative_to(ROOT))


def period(s: pd.Series) -> pd.Series:
    return pd.Series(
        ["Backtest" if x <= ORIGINAL_BT_END else "Seen window" if x <= FREEZE else "Forward" for x in s], index=s.index
    )


def lots_for(n: int) -> int:
    return 0 if n < 3 else min(max(n - 2, 1), 4)


def book(t: pd.DataFrame, floors, carry: tuple[int, int] | None = (CARRY_MIN, CARRY_MAX)) -> pd.DataFrame:
    d = t[t.floor_pct.isin(list(floors))]
    g = d.groupby(UNIQUE_TRADE_KEY, as_index=False).agg(
        n=("break_floor_pct", "nunique"), pnl=("pnl_ticks", "first"), outcome=("outcome", "first"),
        carry=("carry_age", "min"), entry_session=("entry_session", "first"),
        entry_time=("entry_time", "first"), exit_time=("exit_time", "first"),
    )
    if carry:
        g = g[(g.carry >= carry[0]) & (g.carry <= carry[1])]
    g["lots"] = g.n.map(lots_for)
    g["period"] = period(g.entry_session)
    return g.sort_values("exit_time")


def cell(d: pd.DataFrame, sized: bool = False) -> str:
    if d.empty:
        return "–"
    usd = d.pnl * (d.lots if sized else 1) * 10
    eq = usd.cumsum()
    dd = (eq - eq.cummax()).min()
    return f"{len(d):,} · {100 * (d.outcome == 'win').mean():.0f}% · {money(usd.sum())} · DD {money(dd)}"


def money(v: float) -> str:
    a = abs(v)
    s = f"${a / 1e6:.2f}M" if a >= 1e6 else f"${a / 1e3:.0f}k" if a >= 1e3 else f"${a:.0f}"
    return f"−{s}" if v < 0 else s


def table(headers: list[str], rows: list[list], cls: str = "") -> str:
    head = "".join(f"<th>{html.escape(h)}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{html.escape(str(c))}</td>" for c in r) + "</tr>" for r in rows)
    return f'<table class="{cls}"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>'


def periods_present(g: pd.DataFrame) -> list[str]:
    return [p for p in ("Backtest", "Seen window", "Forward") if (g.period == p).any() or p != "Forward"]


def equity_chart(g: pd.DataFrame) -> str:
    usd = g.pnl * 10
    eq = usd.cumsum()
    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.06, row_heights=[0.65, 0.35],
                        subplot_titles=("Cumulative P&L ($, 1 lot per trade)", "Drawdown from prior peak ($)"))
    fig.add_trace(go.Scatter(x=g.exit_time, y=eq, mode="lines", line=dict(width=2), name="equity"), row=1, col=1)
    fig.add_trace(go.Scatter(x=g.exit_time, y=eq - eq.cummax(), fill="tozeroy", mode="lines", name="drawdown"), row=2, col=1)
    for day, label in ((ORIGINAL_BT_END, "original backtest end"), (FREEZE, "v1 freeze")):
        x = pd.Timestamp(day, tz="UTC") + pd.Timedelta(hours=22)
        fig.add_vline(x=x.value / 1e6, line=dict(dash="dash", width=1), annotation_text=label, row="all", col=1)
    fig.update_layout(height=560, margin=dict(l=50, r=20, t=40, b=30), showlegend=False)
    return fig.to_html(full_html=False, include_plotlyjs=True)


def main() -> int:
    t, src = engine_trades()
    v1 = book(t, range(30, 101))
    fwd_summary_path = V1 / "forward" / "forward_summary.json"
    fwd_summary = json.loads(fwd_summary_path.read_text()) if fwd_summary_path.exists() else {}
    per = periods_present(v1)

    status_rows = [[p, cell(v1[v1.period == p]), v1[v1.period == p].entry_session.nunique()] for p in per]
    floor_rows = []
    for f in FLOORS:
        g = book(t, [f])
        f1 = g[g.lots > 0]
        floor_rows.append([f"{f}%"] + [cell(g[g.period == p]) for p in per] + [cell(f1[f1.period == p]) for p in per]
                          + [cell(f1[f1.period == p], sized=True) for p in per])
    group_rows = []
    for name, fl in (("5–20%", [5, 10, 15, 20]), ("30%+ (v1)", range(30, 101)), ("all 5–100%", FLOORS)):
        for label, carry in (("carry 7–20", (CARRY_MIN, CARRY_MAX)), ("any carry", None)):
            g = book(t, fl, carry)
            group_rows.append([name, label] + [cell(g[g.period == p]) for p in per]
                              + [f"{g[g.period == p].entry_session.nunique()}" for p in per])

    bt = t[(t.entry_session <= ORIGINAL_BT_END)].copy()
    bt["usd"] = bt.pnl_ticks * 10
    brk_rows = []
    for bp in BREAK_GRID:
        x = bt[(bt.break_floor_pct == bp) & (bt.floor_pct >= 30)]
        r = [f"{bp}%"]
        for m in (x.carry_age == 0, (x.carry_age >= CARRY_MIN) & (x.carry_age <= CARRY_MAX)):
            y = x[m]
            r.append(f"{len(y)} · {100 * (y.outcome == 'win').mean():.0f}% · ${y.usd.mean():,.0f}/trade" if len(y) else "–")
        brk_rows.append(r)

    total_spend = sum(s[2] for s in SPEND)
    fwd_line = (f"{fwd_summary.get('sessions_after_freeze', 0)} sessions after the freeze · drift check "
                f"{'OK' if fwd_summary.get('drift_ok', True) else 'FAILED'}") if fwd_summary else "Forward test not run yet"
    css = """
    body{font-family:-apple-system,BlinkMacSystemFont,Segoe UI,Helvetica,Arial,sans-serif;max-width:1240px;margin:28px auto;padding:0 20px;color:#1f2328;line-height:1.45}
    h1{font-size:24px;margin:0 0 4px} h2{font-size:18px;margin:32px 0 8px} .sub{color:#59636e;font-size:13px}
    table{border-collapse:collapse;width:100%;font-size:13px;margin:6px 0} th,td{border-bottom:1px solid #d1d9e0;padding:6px 8px;text-align:left;vertical-align:top}
    th{background:#f6f8fa;font-weight:600} .note{background:#fff8c5;border:1px solid #d4a72c55;padding:10px 12px;border-radius:6px;font-size:13px}
    code{background:#f6f8fa;padding:1px 4px;border-radius:4px}
    """
    p_heads = [f"{p}" for p in per]
    doc = f"""<!doctype html><html><head><meta charset="utf-8"><title>Zone strategy research report</title><style>{css}</style></head><body>
<h1>Zone strategy research report</h1>
<div class="sub">Generated {dt.datetime.now().strftime('%Y-%m-%d %H:%M')} from <code>{html.escape(src)}</code> ·
CL futures · L20 · 1 lot, $10/tick · Backtest = entries Sep 2025 – {ORIGINAL_BT_END}; Seen window = {ORIGINAL_BT_END} – {FREEZE} (seen before freezing); Forward = after {FREEZE}</div>

<h2>Active version: {html.escape(POLICY['name'])} (frozen {POLICY['frozen']['frozen_on']})</h2>
<div class="sub">{html.escape(POLICY['setup'])}. 30%+ zones · carry {CARRY_MIN}–{CARRY_MAX} sessions · break sizes 5–50% · {fwd_line}</div>
{table(['Period', 'trades · win · P&L · max DD', 'Event days'], status_rows)}
<p class="note">Trades fire in bursts: one return to a level triggers every stacked zone there at once. Read event days as the number of independent bets.</p>
{equity_chart(v1)}

<h2>v1 rules on each zone floor</h2>
<div class="sub">Cells: trades · win rate · P&L · max drawdown. Overlap filter = AlgoRhythm rule (≥3 break sizes agree; sized 1–4 lots).</div>
{table(['Zone floor'] + [f'No filter — {p}' for p in p_heads] + [f'Filter, 1 lot — {p}' for p in p_heads] + [f'Filter + sizing — {p}' for p in p_heads], floor_rows)}

<h2>The 7–20 session wait vs any carry age</h2>
{table(['Zones', 'Carry'] + p_heads + [f'Event days — {p}' for p in p_heads], group_rows)}

<h2>Same-session vs 7–20 session retests by break size (30%+ zones, backtest)</h2>
{table(['Break %', 'Same session', '7–20 sessions'], brk_rows)}

<h2>Versions</h2>
{table(['Version', 'Engine', 'Rules', 'Result', 'Status'], [list(v) for v in VERSIONS])}

<h2>What we ran, in order</h2>
{table(['Run', 'What it showed', 'Outcome'], [list(r) for r in TIMELINE])}

<h2>Data and code issues</h2>
{table(['Issue', 'Cause', 'Fix', 'Status'], [list(r) for r in DATA_FIXES])}

<h2>Databento spend</h2>
{table(['Date', 'Pull', 'Cost'], [[d, w, f'${c:.2f}'] for d, w, c in SPEND] + [['', 'Total', f'${total_spend:.2f}']])}
</body></html>"""
    OUT.write_text(doc, encoding="utf-8")
    print(f"Wrote {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
