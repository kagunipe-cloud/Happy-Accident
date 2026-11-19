#!/usr/bin/env python3
"""Cumulative P&L: through_hvn book vs spreadsheet flip (−pnl), unique trades only."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd

USD = 10.0
ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PARQUET = ROOT / "out/mci_clv0/through_hvn/brt_L20/edges.parquet"


def unique_trade_key(df: pd.DataFrame) -> pd.Series:
    """One row per physical entry (sweep may repeat break_floor_pct)."""
    return (
        df["entry_session"].astype(str)
        + "|"
        + df["origin_session"].astype(str)
        + "|"
        + df["floor_pct"].astype(str)
        + "|"
        + df["lo"].astype(str)
        + "|"
        + df["hi"].astype(str)
        + "|"
        + df["entry_i"].astype(str)
        + "|"
        + df["side"].astype(str)
    )


def load_closed(path: Path, lookback: int) -> pd.DataFrame:
    t = pd.read_parquet(path)
    t = t[t["outcome"].isin(["win", "loss"])].copy()
    if "lookback" in t.columns and lookback:
        t = t[t["lookback"] == lookback]
    if "roll_adjust" in t.columns and t["roll_adjust"].any():
        t = t[t["roll_adjust"] == True]  # noqa: E712
    return t


def dedupe_unique(t: pd.DataFrame) -> pd.DataFrame:
    t = t.assign(_k=unique_trade_key(t))
    if "exit_time" in t.columns:
        t = t.sort_values("exit_time", kind="mergesort")
    else:
        t = t.sort_values(["exit_i", "break_floor_pct"], kind="mergesort")
    return t.drop_duplicates("_k", keep="first").drop(columns="_k")


def cumulative_series(t: pd.DataFrame, flip: bool) -> list[dict]:
    usd = t["pnl_ticks"].astype(float) * USD
    if flip:
        usd = -usd
    t = t.assign(_usd=usd)
    if "exit_time" in t.columns:
        t = t.sort_values("exit_time", kind="mergesort")
    else:
        t = t.sort_values("exit_i", kind="mergesort")
    cum = usd.cumsum()
    out = []
    for i, row in enumerate(t.itertuples(), start=1):
        ts = row.exit_time.isoformat() if hasattr(row, "exit_time") and pd.notna(row.exit_time) else str(i)
        out.append({"i": i, "exit_time": ts, "cum_usd": round(float(cum.iloc[i - 1]), 2)})
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--parquet", type=Path, default=DEFAULT_PARQUET)
    ap.add_argument("--lookback", type=int, default=20)
    ap.add_argument("--out", type=Path, default=Path(__file__).resolve().parents[1] / "results" / "flip_cumulative")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    raw = load_closed(args.parquet, args.lookback)
    uni = dedupe_unique(raw)

    base_curve = cumulative_series(uni, flip=False)
    flip_curve = cumulative_series(uni, flip=True)

    stats = {
        "source": str(args.parquet),
        "lookback": args.lookback,
        "closed_raw": int(len(raw)),
        "unique_trades": int(len(uni)),
        "base_final_usd": base_curve[-1]["cum_usd"] if base_curve else 0,
        "flip_final_usd": flip_curve[-1]["cum_usd"] if flip_curve else 0,
        "base_win_pct": round(100 * (uni.pnl_ticks > 0).mean(), 2),
        "flip_win_pct": round(100 * (uni.pnl_ticks < 0).mean(), 2),
    }

    payload = {
        "stats": stats,
        "base_cumulative_usd": base_curve,
        "flip_cumulative_usd": flip_curve,
    }
    (args.out / "cumulative_pnl.json").write_text(json.dumps(payload, indent=2) + "\n")
    write_html(args.out / "cumulative_pnl.html", payload)
    print(json.dumps(stats, indent=2))
    return 0


def write_html(path: Path, payload: dict) -> None:
    stats = payload["stats"]
    path.write_text(
        f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<title>Happy Accident — flip cumulative P&L (unique trades)</title>
<style>
  body {{ font-family: system-ui, sans-serif; margin: 1.5rem; background: #111; color: #eee; }}
  h1 {{ font-size: 1.2rem; }}
  .meta {{ color: #9ab; margin-bottom: 1rem; }}
  canvas {{ background: #1a1a1a; border: 1px solid #333; max-width: 100%; }}
  .legend span {{ margin-right: 1.2rem; }}
  .orig {{ color: #f66; }}
  .flip {{ color: #6f6; }}
</style>
</head>
<body>
<h1>through_hvn vs spreadsheet flip (−pnl) — unique trades only</h1>
<p class="meta">
  Unique legs: <b>{stats["unique_trades"]:,}</b> (from {stats["closed_raw"]:,} closed after break-floor sweep) ·
  LB {stats["lookback"]} · final base <span class="orig">${stats["base_final_usd"]:,.0f}</span> ·
  final flip <span class="flip">${stats["flip_final_usd"]:,.0f}</span>
</p>
<div class="legend">
  <span class="orig">■ Original through_hvn</span>
  <span class="flip">■ Flip (−pnl)</span>
</div>
<canvas id="c" width="1100" height="420"></canvas>
<script>
const data = {json.dumps(payload)};
function draw() {{
  const c = document.getElementById("c");
  const ctx = c.getContext("2d");
  const base = data.base_cumulative_usd;
  const flip = data.flip_cumulative_usd;
  const n = Math.max(base.length, flip.length);
  const all = base.map(d => d.cum_usd).concat(flip.map(d => d.cum_usd));
  const yMin = Math.min(...all, 0);
  const yMax = Math.max(...all, 0);
  const pad = 48;
  const w = c.width - pad * 2;
  const h = c.height - pad * 2;
  ctx.clearRect(0, 0, c.width, c.height);
  ctx.strokeStyle = "#444";
  ctx.beginPath();
  ctx.moveTo(pad, pad);
  ctx.lineTo(pad, pad + h);
  ctx.lineTo(pad + w, pad + h);
  ctx.stroke();
  const y0 = pad + h * (yMax / (yMax - yMin || 1));
  ctx.strokeStyle = "#666";
  ctx.setLineDash([4,4]);
  ctx.beginPath();
  ctx.moveTo(pad, y0);
  ctx.lineTo(pad + w, y0);
  ctx.stroke();
  ctx.setLineDash([]);
  function line(series, color) {{
    if (!series.length) return;
    ctx.strokeStyle = color;
    ctx.lineWidth = 2;
    ctx.beginPath();
    series.forEach((d, i) => {{
      const x = pad + (i / Math.max(n - 1, 1)) * w;
      const y = pad + h * (1 - (d.cum_usd - yMin) / (yMax - yMin || 1));
      if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    }});
    ctx.stroke();
  }}
  line(base, "#e55");
  line(flip, "#5d5");
}}
draw();
</script>
</body>
</html>
"""
    )


if __name__ == "__main__":
    raise SystemExit(main())