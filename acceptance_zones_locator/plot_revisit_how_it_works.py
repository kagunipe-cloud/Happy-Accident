#!/usr/bin/env python3
"""Idealized price chart explaining untested-zone revisit logic (not real tape)."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import plotly.graph_objects as go

OUT = Path(__file__).resolve().parents[1] / "out/mci_clv0/backtest_revisit/how_it_works_on_chart.html"

# Synthetic session path (print index vs price)
x = np.arange(0, 120)
y = np.full_like(x, 63.30, dtype=float)
y[0:25] = 63.10 + np.linspace(0, 0.45, 25)  # form acceptance
y[25:35] = 63.55 + np.sin(np.linspace(0, 2, 10)) * 0.08
y[35:50] = np.linspace(63.63, 64.05, 15)  # leave box upward (untested)
y[50:65] = np.linspace(64.05, 63.70, 15)  # revisit from above
y[65:85] = np.linspace(63.70, 63.25, 20)  # dip toward stop / bounce
y[85:120] = np.linspace(63.25, 63.62, 35)  # rally to target

lo, hi = 63.10, 63.63
node = 63.29
stop = lo - 0.01
target = node + (node - stop)
rev = 58
entry = 68
exit_i = 95

fig = go.Figure()

fig.add_trace(go.Scatter(x=x, y=y, mode="lines", name="price (schematic)", line=dict(color="#475569", width=2.5)))

# 1 Zone forms
fig.add_shape(type="rect", x0=5, x1=35, y0=lo, y1=hi, fillcolor="#fbcfe8", opacity=0.5, line=dict(color="#db2777"))
fig.add_annotation(x=20, y=hi + 0.06, text="① Zone forms — price accepts between lo & hi", showarrow=False, font=dict(size=12))

fig.add_hline(y=lo, line=dict(color="#db2777", dash="dot"))
fig.add_hline(y=hi, line=dict(color="#db2777", dash="dot"))
fig.add_annotation(x=0, y=lo, text="lo", showarrow=False, xanchor="right", font=dict(color="#db2777"))
fig.add_annotation(x=0, y=hi, text="hi", showarrow=False, xanchor="right", font=dict(color="#db2777"))

# 2 Leave
fig.add_annotation(x=42, y=64.08, text="② Leaves box — zone now UNTESTED<br>(no print inside until revisit)", showarrow=True, ax=0, ay=35, font=dict(size=12))

# 3 Revisit from above
fig.add_vline(x=rev, line=dict(color="#2563eb", width=2))
fig.add_annotation(x=rev, y=63.72, text="③ Revisit from ABOVE → BUY", showarrow=True, ay=30, font=dict(size=12, color="#1d4ed8"))

# 4 Entry at nodes
fig.add_hline(y=node, line=dict(color="#7c3aed", dash="dot"))
fig.add_trace(go.Scatter(x=[entry], y=[node], mode="markers+text", marker=dict(size=14, color="#7c3aed"),
                         text=["④ Entry at heavy node (1st / 2nd rank)"], textposition="top center", showlegend=False))

# 5 Stop / target
fig.add_hline(y=stop, line=dict(color="#dc2626", width=2, dash="dash"))
fig.add_hline(y=target, line=dict(color="#16a34a", width=2, dash="dash"))
fig.add_annotation(x=110, y=stop, text="stop = lo − 1 tick", showarrow=False, xanchor="left", font=dict(color="#dc2626"))
fig.add_annotation(x=110, y=target, text="target = 1R up", showarrow=False, xanchor="left", font=dict(color="#16a34a"))
fig.add_trace(go.Scatter(x=[exit_i], y=[target], mode="markers", marker=dict(size=14, color="#16a34a", symbol="star"), showlegend=False))
fig.add_annotation(x=exit_i, y=target, text="⑤ Exit", showarrow=True, ay=-25)

# Sell panel note as annotation block
fig.add_annotation(
    xref="paper", yref="paper", x=0.02, y=-0.22,
    showarrow=False, align="left",
    text=(
        "<b>Sell case (not drawn):</b> price leaves below the box → first print back inside from below → "
        "<b>SELL</b> at node; stop = hi + 1 tick; target = 1R down.<br>"
        "Backtest uses real tape + MCI zones; this chart is a schematic only."
    ),
    font=dict(size=11),
)

fig.update_layout(
    title="How the revisit backtest reads on a chart",
    xaxis_title="time / print sequence →",
    yaxis_title="price",
    template="plotly_white",
    height=620,
    margin=dict(b=120),
    yaxis=dict(range=[62.95, 64.2]),
)

OUT.parent.mkdir(parents=True, exist_ok=True)
fig.write_html(str(OUT), include_plotlyjs="cdn", auto_open=False)
print(OUT)
