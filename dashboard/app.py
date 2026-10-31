"""Conviction OI indicator — Streamlit dashboard (v0)."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Literal

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"

INDICATOR_CSV = "daily.csv"
UNDERLYING_CSV = "underlying.csv"

LEG_COLS = ["C_add", "C_remove", "P_add", "P_remove"]
W_COLS = ["W_call_add", "W_call_remove", "W_put_add", "W_put_remove"]
W_ADD_COLS = ["W_call_add", "W_put_add"]
W_REMOVE_COLS = ["W_call_remove", "W_put_remove"]

LegWDisplayMode = Literal["expiry_buckets", "net_day_exclusive"]


def _mixed_w_day_mask(df: pd.DataFrame) -> pd.Series:
    """Rich edge-$ in both ΔOI>0 and ΔOI<0 W buckets same session (raw CSV columns)."""
    up = (df["W_call_add"] > 0) | (df["W_put_add"] > 0)
    dn = (df["W_call_remove"] > 0) | (df["W_put_remove"] > 0)
    return up & dn


def _mixed_w_day_mask_from_components(
    w_ca: pd.Series,
    w_pa: pd.Series,
    w_cr: pd.Series,
    w_pr: pd.Series,
) -> pd.Series:
    """Mixed-W gate using the same W components shown in the up/down panes."""
    ca = pd.to_numeric(w_ca, errors="coerce").fillna(0.0)
    pa = pd.to_numeric(w_pa, errors="coerce").fillna(0.0)
    cr = pd.to_numeric(w_cr, errors="coerce").fillna(0.0)
    pr = pd.to_numeric(w_pr, errors="coerce").fillna(0.0)
    up = (ca > 0) | (pa > 0)
    dn = (cr > 0) | (pr > 0)
    return up & dn


def _only_mixed_w_days(series: pd.Series, mask: pd.Series) -> pd.Series:
    s = pd.to_numeric(series, errors="coerce")
    return s.where(mask, np.nan)


def _mixed_bucket_share(vis: pd.DataFrame, *, mode: LegWDisplayMode) -> tuple[float, float]:
    """Share of days where both OI-up and OI-down buckets are nonzero (legs / W)."""
    leg_mixed = ((vis["C_add"] > 0) & (vis["C_remove"] < 0)) | ((vis["P_add"] > 0) & (vis["P_remove"] < 0))
    w_ca, w_pa, w_cr, w_pr = _w_components_for_mode(vis, mode=mode)
    w_mixed = _mixed_w_day_mask_from_components(w_ca, w_pa, w_cr, w_pr)
    n = max(len(vis), 1)
    return float(leg_mixed.sum()) / n, float(w_mixed.sum()) / n


def _leg_mirror_from_view(
    plot_view: pd.DataFrame,
    vis: pd.DataFrame,
    *,
    mode: LegWDisplayMode,
) -> tuple[pd.Series, pd.Series, pd.Series, pd.Series, pd.DataFrame, pd.DataFrame]:
    """Calls above / puts below for OI-up and OI-down panes. Returns y series + hover frames."""
    if mode == "net_day_exclusive":
        net_c = plot_view["C_add"] + plot_view["C_remove"]
        net_p = plot_view["P_add"] + plot_view["P_remove"]
        y_call_up = net_c.clip(lower=0)
        y_put_up = (-net_p).where(net_p > 0, 0.0)
        y_call_down = (-net_c).where(net_c < 0, 0.0)
        y_put_down = net_p.where(net_p < 0, 0.0)
        hover_up = vis.assign(net_call=vis["C_add"] + vis["C_remove"], net_put=vis["P_add"] + vis["P_remove"])
        hover_down = hover_up
        return y_call_up, y_put_up, y_call_down, y_put_down, hover_up, hover_down

    y_call_up = plot_view["C_add"]
    y_put_up = -plot_view["P_add"]
    y_call_down = -plot_view["C_remove"]
    y_put_down = plot_view["P_remove"]
    return y_call_up, y_put_up, y_call_down, y_put_down, vis, vis


def _w_components_for_mode(vis: pd.DataFrame, *, mode: LegWDisplayMode) -> tuple[pd.Series, pd.Series, pd.Series, pd.Series]:
    if mode == "net_day_exclusive":
        net_c = vis["C_add"] + vis["C_remove"]
        net_p = vis["P_add"] + vis["P_remove"]
        return (
            vis["W_call_add"].where(net_c >= 0, 0.0),
            vis["W_put_add"].where(net_p >= 0, 0.0),
            vis["W_call_remove"].where(net_c < 0, 0.0),
            vis["W_put_remove"].where(net_p < 0, 0.0),
        )
    return vis["W_call_add"], vis["W_put_add"], vis["W_call_remove"], vis["W_put_remove"]


OHLC_COLS = ["open", "high", "low", "close"]

Y_PAD = 0.08


def _file_mtime(path: Path) -> float:
    return path.stat().st_mtime if path.exists() else 0.0


def _sanitize_indicator(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    for col in LEG_COLS + W_COLS:
        if col in out.columns:
            out[col] = pd.to_numeric(out[col], errors="coerce").replace([np.inf, -np.inf], np.nan).fillna(0.0)
    return out


def _date_series(view: pd.DataFrame) -> pd.Series:
    return pd.to_datetime(view["date"])


def _normalize_for_view(ts: Any, view: pd.DataFrame) -> pd.Timestamp:
    """Match timezone convention of view['date'] (CSV dates are usually naive)."""
    t = pd.Timestamp(pd.to_datetime(ts, utc=True))
    ref = _date_series(view)
    if ref.dt.tz is None:
        if t.tzinfo is not None:
            t = t.tz_convert("UTC").tz_localize(None)
        return t
    tz = ref.dt.tz
    if t.tzinfo is None:
        t = t.tz_localize("UTC")
    return t.tz_convert(tz)


def _view_date_bounds(view: pd.DataFrame) -> tuple[pd.Timestamp, pd.Timestamp]:
    d = _date_series(view)
    return d.min(), d.max()


def _slice_for_x(view: pd.DataFrame, x_range: tuple[Any, Any] | None) -> pd.DataFrame:
    if not x_range:
        return view
    dates = _date_series(view)
    x0 = _normalize_for_view(x_range[0], view)
    x1 = _normalize_for_view(x_range[1], view)
    if x0 > x1:
        x0, x1 = x1, x0
    return view.loc[(dates >= x0) & (dates <= x1)]


def _y_limits(values: pd.Series | np.ndarray, *, pad: float = Y_PAD) -> list[float] | None:
    s = pd.to_numeric(pd.Series(values), errors="coerce").replace([np.inf, -np.inf], np.nan).dropna()
    if s.empty:
        return None
    lo, hi = float(s.min()), float(s.max())
    if lo == hi:
        margin = abs(lo) * 0.05 + 1.0
        return [lo - margin, hi + margin]
    span = hi - lo
    return [lo - pad * span, hi + pad * span]


def _ohlc_y_limits(vis: pd.DataFrame) -> list[float] | None:
    if not all(c in vis.columns for c in OHLC_COLS):
        return None
    ul = vis.dropna(subset=["low", "high"])
    if ul.empty:
        return None
    return _y_limits(pd.concat([ul["low"], ul["high"]]))


def _mirror_leg_y_limits(call_y: pd.Series, put_y: pd.Series, *, pad: float = Y_PAD) -> list[float] | None:
    """Symmetric Y for calls-above / puts-below panes."""
    c = pd.to_numeric(call_y, errors="coerce").replace([np.inf, -np.inf], np.nan).dropna()
    p = pd.to_numeric(put_y, errors="coerce").replace([np.inf, -np.inf], np.nan).dropna()
    if c.empty and p.empty:
        return None
    hi = float(c.max()) if not c.empty else 0.0
    lo = float(p.min()) if not p.empty else 0.0
    hi = max(hi, 0.0)
    lo = min(lo, 0.0)
    extent = max(hi, abs(lo), 1.0)
    margin = extent * pad
    return [-extent - margin, extent + margin]


def _add_daily_bar(
    fig: go.Figure,
    dates: pd.Series,
    values: pd.Series,
    customdata: pd.Series,
    *,
    hover_label: str,
    row: int,
    col: int = 1,
    color: str = "#22c55e",
    series_key: str = "a",
) -> None:
    """Single-color daily bar from zero; shared x for linked hover/spikes."""
    v = pd.to_numeric(values, errors="coerce")
    mask = np.isfinite(v.to_numpy()) & (v.to_numpy() != 0)
    if not mask.any():
        return
    fig.add_trace(
        go.Bar(
            x=dates[mask],
            y=v[mask],
            customdata=customdata[mask],
            marker_color=color,
            # offsetgroup must be unique per subplot — Plotly groups globally when barmode=group.
            offsetgroup=f"row{row}-{series_key}",
            hovertemplate="%{x|%Y-%m-%d}<br>"
            + hover_label
            + "=%{customdata:,.0f}<extra></extra>",
            showlegend=False,
        ),
        row=row,
        col=col,
    )


def _add_daily_x_spine(fig: go.Figure, dates: pd.Series, row: int) -> None:
    """Invisible x-only hover targets so linked crosshair works on each pane."""
    if dates.empty:
        return
    fig.add_trace(
        go.Scatter(
            x=dates,
            y=np.zeros(len(dates), dtype=float),
            mode="markers",
            marker=dict(size=0.001, color="rgba(0,0,0,0)"),
            hoverinfo="x",
            hovertemplate="%{x|%Y-%m-%d}<extra></extra>",
            showlegend=False,
        ),
        row=row,
        col=1,
    )


CALL_COLOR = "#16a34a"
PUT_COLOR = "#dc2626"


def _append_x_coord(xs: list[pd.Timestamp], raw: Any) -> None:
    if raw is None:
        return
    if isinstance(raw, (pd.DatetimeIndex, pd.Series, np.ndarray, list, tuple)):
        for item in raw:
            xs.append(pd.Timestamp(pd.to_datetime(item, utc=True)))
        return
    xs.append(pd.Timestamp(pd.to_datetime(raw, utc=True)))


def _x_range_iso_pair(xs: list[pd.Timestamp]) -> tuple[str, str]:
    if not xs:
        raise ValueError("empty")
    lo = min(xs)
    hi = max(xs)
    if lo > hi:
        lo, hi = hi, lo
    return lo.isoformat(), hi.isoformat()


def _x_range_from_plotly_state(state: Any) -> tuple[str, str] | None:
    """Horizontal box select → x window (Streamlit plotly_chart on_select)."""
    if state is None:
        return None
    selection = state.get("selection") if isinstance(state, dict) else getattr(state, "selection", None)
    if selection is None:
        return None
    boxes = selection.get("box") if isinstance(selection, dict) else getattr(selection, "box", None)
    if boxes:
        xs: list[pd.Timestamp] = []
        for box in boxes:
            if not isinstance(box, dict):
                continue
            for key in ("x0", "x1"):
                if key in box:
                    _append_x_coord(xs, box[key])
        if xs:
            return _x_range_iso_pair(xs)

    points = selection.get("points") if isinstance(selection, dict) else getattr(selection, "points", None)
    if not points:
        return None
    xs = []
    for pt in points:
        raw = pt.get("x") if isinstance(pt, dict) else getattr(pt, "x", None)
        _append_x_coord(xs, raw)
    if not xs:
        return None
    return _x_range_iso_pair(xs)


def _effective_x_window(
    view: pd.DataFrame, x_range: tuple[Any, Any] | None
) -> tuple[pd.Timestamp, pd.Timestamp]:
    dmin, dmax = _view_date_bounds(view)
    if not x_range:
        return dmin, dmax
    x0 = _normalize_for_view(x_range[0], view)
    x1 = _normalize_for_view(x_range[1], view)
    if x0 > x1:
        x0, x1 = x1, x0
    x0 = max(dmin, x0)
    x1 = min(dmax, x1)
    if x0 > x1:
        return dmin, dmax
    return x0, x1


def _zoom_x_range(
    view: pd.DataFrame,
    x_range: tuple[Any, Any] | None,
    *,
    factor: float,
) -> tuple[str, str] | None:
    """factor < 1 zooms in (narrower), factor > 1 zooms out (wider). Returns None for full range."""
    dmin, dmax = _view_date_bounds(view)
    x0, x1 = _effective_x_window(view, x_range)
    span = (x1 - x0).total_seconds()
    if span <= 0:
        return None
    mid = x0 + (x1 - x0) / 2
    half = span / 2 * factor
    new0 = mid - pd.Timedelta(seconds=half)
    new1 = mid + pd.Timedelta(seconds=half)
    if new0 <= dmin and new1 >= dmax:
        return None
    new0 = max(dmin, new0)
    new1 = min(dmax, new1)
    return (new0.isoformat(), new1.isoformat())


def discover_symbols() -> list[str]:
    symbols: list[str] = []
    for sub in sorted(DATA_DIR.iterdir()):
        if not sub.is_dir():
            continue
        has_daily = (sub / INDICATOR_CSV).exists()
        has_ul = (sub / UNDERLYING_CSV).exists()
        if has_daily or has_ul:
            symbols.append(sub.name)
    return symbols


@st.cache_data
def load_indicator(symbol: str, daily_mtime: float, ul_mtime: float) -> pd.DataFrame:
    path = DATA_DIR / symbol / INDICATOR_CSV
    ul_path = DATA_DIR / symbol / UNDERLYING_CSV
    if path.exists():
        df = pd.read_csv(path)
        df["date"] = pd.to_datetime(df["date"])
        return _sanitize_indicator(df.sort_values("date").reset_index(drop=True))
    if ul_path.exists():
        ul = pd.read_csv(ul_path)
        ul["date"] = pd.to_datetime(ul["date"])
        stub = ul[["date"]].copy()
        for col in LEG_COLS + W_COLS:
            stub[col] = 0.0
        return stub
    raise FileNotFoundError(path)


@st.cache_data
def load_underlying(symbol: str, ul_mtime: float) -> pd.DataFrame | None:
    path = DATA_DIR / symbol / UNDERLYING_CSV
    if not path.exists():
        return None
    df = pd.read_csv(path)
    df["date"] = pd.to_datetime(df["date"])
    return df.sort_values("date").reset_index(drop=True)


def merge_views(indicator: pd.DataFrame, underlying: pd.DataFrame | None) -> pd.DataFrame:
    if underlying is None:
        return indicator
    return indicator.merge(underlying, on="date", how="left")


def window_sums(df: pd.DataFrame, cols: list[str]) -> pd.Series:
    return df[cols].sum()


def ratio_log(num: float, den: float, eps: float = 1.0) -> float | None:
    if num <= 0 or den <= 0:
        return None
    return math.log((num + eps) / (den + eps))


def _has_ohlc(view: pd.DataFrame) -> bool:
    if not all(c in view.columns for c in OHLC_COLS):
        return False
    return not view.dropna(subset=OHLC_COLS).empty


def linked_dashboard_figure(
    view: pd.DataFrame,
    symbol: str,
    *,
    x_range: tuple[Any, Any] | None = None,
    display_mode: LegWDisplayMode = "expiry_buckets",
) -> go.Figure:
    """Shared x-axis; y scales to data visible in the current x window; x-only zoom."""
    show_price = _has_ohlc(view)
    if show_price:
        row_price, row_mixed_w, row_oi_up, row_oi_down, row_w_up, row_w_down = 1, 2, 3, 4, 5, 6
    else:
        row_price, row_mixed_w, row_oi_up, row_oi_down, row_w_up, row_w_down = None, 1, 2, 3, 4, 5
    n_rows = 6 if show_price else 5
    titles: list[str] = []
    if show_price:
        titles.append(f"{symbol} — daily")
    titles.append("Mixed W · rich in both ΔOI buckets")
    if display_mode == "net_day_exclusive":
        leg_up_t = "Legs · net ΔOI up"
        leg_dn_t = "Legs · net ΔOI down"
        w_up_t = "W · net ΔOI up"
        w_dn_t = "W · net ΔOI down"
    else:
        leg_up_t = "Legs · ΔOI up bucket"
        leg_dn_t = "Legs · ΔOI down bucket"
        w_up_t = "W · ΔOI up bucket"
        w_dn_t = "W · ΔOI down bucket"
    titles.extend([leg_up_t, leg_dn_t, w_up_t, w_dn_t])

    vis = _slice_for_x(view, x_range)
    w_ca_raw, w_pa_raw, w_cr_raw, w_pr_raw = _w_components_for_mode(vis, mode=display_mode)
    mixed_w_mask = _mixed_w_day_mask_from_components(w_ca_raw, w_pa_raw, w_cr_raw, w_pr_raw)

    if show_price:
        fig = make_subplots(
            rows=n_rows,
            cols=1,
            shared_xaxes=True,
            vertical_spacing=0.08,
            row_heights=[0.26, 0.148, 0.148, 0.148, 0.148, 0.148],
            subplot_titles=titles,
        )
        ul = view.dropna(subset=OHLC_COLS)
        fig.add_trace(
            go.Candlestick(
                x=ul["date"],
                open=ul["open"],
                high=ul["high"],
                low=ul["low"],
                close=ul["close"],
                name=symbol,
                showlegend=False,
                increasing_line_color="#22c55e",
                decreasing_line_color="#ef4444",
            ),
            row=row_price,
            col=1,
        )
        fig.add_trace(
            go.Scatter(
                x=ul["date"],
                y=ul["close"],
                mode="lines",
                line=dict(width=0),
                marker=dict(size=0.1, color="rgba(0,0,0,0)"),
                showlegend=False,
                hovertemplate="%{x|%Y-%m-%d}<br>close=%{y:,.2f}<extra></extra>",
            ),
            row=row_price,
            col=1,
        )
        fig.update_yaxes(title_text="Price", row=row_price, col=1)
    else:
        fig = make_subplots(
            rows=n_rows,
            cols=1,
            shared_xaxes=True,
            vertical_spacing=0.08,
            row_heights=[0.2, 0.2, 0.2, 0.2, 0.2],
            subplot_titles=titles,
        )

    y_mx_ca = _only_mixed_w_days(w_ca_raw, mixed_w_mask)
    y_mx_pa = -_only_mixed_w_days(w_pa_raw, mixed_w_mask)
    y_mx_cr = _only_mixed_w_days(w_cr_raw, mixed_w_mask)
    y_mx_pr = -_only_mixed_w_days(w_pr_raw, mixed_w_mask)
    _add_daily_bar(
        fig, vis["date"], y_mx_ca, w_ca_raw,
        hover_label="W_call_add", row=row_mixed_w, color=CALL_COLOR, series_key="ca",
    )
    _add_daily_bar(
        fig, vis["date"], y_mx_pa, w_pa_raw,
        hover_label="W_put_add", row=row_mixed_w, color=PUT_COLOR, series_key="pa",
    )
    _add_daily_bar(
        fig, vis["date"], y_mx_cr, w_cr_raw,
        hover_label="W_call_remove", row=row_mixed_w, color=CALL_COLOR, series_key="cr",
    )
    _add_daily_bar(
        fig, vis["date"], y_mx_pr, w_pr_raw,
        hover_label="W_put_remove", row=row_mixed_w, color=PUT_COLOR, series_key="pr",
    )

    y_call_up, y_put_up, y_call_down, y_put_down, hover_up, hover_down = _leg_mirror_from_view(
        vis, vis, mode=display_mode
    )

    if display_mode == "net_day_exclusive":
        net_call = hover_up["C_add"] + hover_up["C_remove"]
        net_put = hover_up["P_add"] + hover_up["P_remove"]
        _add_daily_bar(
            fig, vis["date"], y_call_up, net_call,
            hover_label="net_call", row=row_oi_up, color=CALL_COLOR, series_key="call",
        )
        _add_daily_bar(
            fig, vis["date"], y_put_up, net_put,
            hover_label="net_put", row=row_oi_up, color=PUT_COLOR, series_key="put",
        )
        _add_daily_bar(
            fig, vis["date"], y_call_down, net_call,
            hover_label="net_call", row=row_oi_down, color=CALL_COLOR, series_key="call",
        )
        _add_daily_bar(
            fig, vis["date"], y_put_down, net_put,
            hover_label="net_put", row=row_oi_down, color=PUT_COLOR, series_key="put",
        )
    else:
        _add_daily_bar(
            fig, vis["date"], y_call_up, vis["C_add"],
            hover_label="C_add", row=row_oi_up, color=CALL_COLOR, series_key="call",
        )
        _add_daily_bar(
            fig, vis["date"], y_put_up, vis["P_add"],
            hover_label="P_add", row=row_oi_up, color=PUT_COLOR, series_key="put",
        )
        _add_daily_bar(
            fig, vis["date"], y_call_down, vis["C_remove"],
            hover_label="C_remove", row=row_oi_down, color=CALL_COLOR, series_key="call",
        )
        _add_daily_bar(
            fig, vis["date"], y_put_down, vis["P_remove"],
            hover_label="P_remove", row=row_oi_down, color=PUT_COLOR, series_key="put",
        )

    y_w_call_up = w_ca_raw
    y_w_put_up = -w_pa_raw
    _add_daily_bar(
        fig, vis["date"], y_w_call_up, w_ca_raw,
        hover_label="W_call_add", row=row_w_up, color=CALL_COLOR, series_key="call",
    )
    _add_daily_bar(
        fig, vis["date"], y_w_put_up, w_pa_raw,
        hover_label="W_put_add", row=row_w_up, color=PUT_COLOR, series_key="put",
    )

    y_w_call_down = w_cr_raw
    y_w_put_down = -w_pr_raw
    _add_daily_bar(
        fig, vis["date"], y_w_call_down, w_cr_raw,
        hover_label="W_call_remove", row=row_w_down, color=CALL_COLOR, series_key="call",
    )
    _add_daily_bar(
        fig, vis["date"], y_w_put_down, w_pr_raw,
        hover_label="W_put_remove", row=row_w_down, color=PUT_COLOR, series_key="put",
    )

    if show_price:
        _add_daily_x_spine(fig, ul["date"], row_price)
    _add_daily_x_spine(fig, vis["date"], row_mixed_w)
    _add_daily_x_spine(fig, vis["date"], row_oi_up)
    _add_daily_x_spine(fig, vis["date"], row_oi_down)
    _add_daily_x_spine(fig, vis["date"], row_w_up)
    _add_daily_x_spine(fig, vis["date"], row_w_down)
    fig.add_trace(
        go.Scatter(
            x=vis["date"],
            y=np.zeros(len(vis), dtype=float),
            mode="markers",
            marker=dict(size=0.001, color="rgba(0,0,0,0)"),
            hoverinfo="skip",
            showlegend=False,
        ),
        row=row_w_down,
        col=1,
    )

    x0, x1 = _effective_x_window(view, x_range)
    rb = [dict(bounds=["sat", "mon"])]
    spike = dict(
        showspikes=True,
        spikemode="across+toaxis",
        spikesnap="cursor",
        spikedash="solid",
        spikethickness=1,
        spikecolor="rgba(148, 163, 184, 0.85)",
    )
    y_rows: list[tuple[int, list[float] | None]] = []
    if show_price:
        y_rows.append((row_price, _ohlc_y_limits(_slice_for_x(ul, (x0, x1)))))
    y_rows.append(
        (
            row_mixed_w,
            _mirror_leg_y_limits(
                pd.concat([y_mx_ca, y_mx_cr], ignore_index=True),
                pd.concat([y_mx_pa, y_mx_pr], ignore_index=True),
            ),
        )
    )
    y_rows.append((row_oi_up, _mirror_leg_y_limits(y_call_up, y_put_up)))
    y_rows.append((row_oi_down, _mirror_leg_y_limits(y_call_down, y_put_down)))
    y_rows.append((row_w_up, _mirror_leg_y_limits(y_w_call_up, y_w_put_up)))
    y_rows.append((row_w_down, _mirror_leg_y_limits(y_w_call_down, y_w_put_down)))

    for r in range(1, n_rows + 1):
        xkw: dict = {
            **spike,
            "showticklabels": (r == n_rows),
            "range": [x0, x1],
            "fixedrange": False,
            "showgrid": True,
        }
        if r == n_rows:
            xkw["rangebreaks"] = rb
        fig.update_xaxes(**xkw, row=r, col=1)
        ylim = next((lim for row, lim in y_rows if row == r), None)
        ykw = {"fixedrange": True, "showspikes": False, "zeroline": True, "zerolinecolor": "rgba(148,163,184,0.6)"}
        if ylim:
            ykw["range"] = ylim
        fig.update_yaxes(**ykw, row=r, col=1)

    # Same spike + match on every linked daily x-axis (price + all indicator rows).
    fig.update_xaxes(
        showspikes=True,
        spikemode="across+toaxis",
        spikesnap="cursor",
        spikedash="solid",
        spikethickness=1,
        spikecolor="rgba(148, 163, 184, 0.85)",
    )
    for r in range(2, n_rows + 1):
        fig.update_xaxes(matches="x", row=r, col=1)

    height = 1240 if show_price else 1040
    fig.update_layout(
        height=height,
        margin=dict(t=72, b=36, l=52, r=16),
        showlegend=False,
        barmode="group",
        bargap=0.2,
        bargroupgap=0.08,
        xaxis_rangeslider_visible=False,
        hovermode="x",
        hoversubplots="axis",
        hoversort="trace",
        hoverdistance=80,
        spikedistance=-1,
        dragmode="select",
        selectdirection="h",
        hoverlabel=dict(align="left", namelength=-1, font_size=12),
    )
    fig.update_annotations(font_size=11, yshift=6)
    fig.update_traces(xhoverformat="%Y-%m-%d", selector=dict(type="bar"))
    fig.update_traces(xhoverformat="%Y-%m-%d", selector=dict(type="scatter"))
    fig.update_traces(xhoverformat="%Y-%m-%d", selector=dict(type="candlestick"))
    return fig


def main() -> None:
    st.set_page_config(page_title="Conviction OI", layout="wide")
    st.title("Conviction OI Indicator")
    st.caption("Underlying daily bars + four legs + edge-dollar weights · see DECISIONS.md")

    symbols = discover_symbols()
    if not symbols:
        st.error(f"No symbol folders with `{INDICATOR_CSV}` under `{DATA_DIR}`.")
        return

    if st.sidebar.button("Reload CSVs from disk"):
        st.cache_data.clear()
        st.rerun()

    col1, col2, col3 = st.columns([1, 1, 2])
    with col1:
        symbol = st.selectbox("Symbol", symbols)
    daily_path = DATA_DIR / symbol / INDICATOR_CSV
    ul_path = DATA_DIR / symbol / UNDERLYING_CSV
    indicator = load_indicator(
        symbol, _file_mtime(daily_path), _file_mtime(ul_path)
    )
    underlying = load_underlying(symbol, _file_mtime(ul_path))
    merged = merge_views(indicator, underlying)

    with col2:
        min_d, max_d = merged["date"].min().date(), merged["date"].max().date()
        picked = st.date_input("Range", value=(min_d, max_d), min_value=min_d, max_value=max_d)
        if isinstance(picked, tuple) and len(picked) == 2:
            start, end = picked
        else:
            start = end = picked

    mask = (merged["date"].dt.date >= start) & (merged["date"].dt.date <= end)
    view = merged.loc[mask].copy()
    if view.empty:
        st.warning("No rows in selected range.")
        return

    range_key = (symbol, str(start), str(end))
    xkey = f"chart_xrange_{symbol}"
    if st.sidebar.button("Reset chart zoom"):
        st.session_state[xkey] = None
        st.rerun()

    if st.session_state.get("_range_key") != range_key:
        st.session_state[xkey] = None
        st.session_state["_range_key"] = range_key

    with col3:
        close = view["close"].iloc[-1] if "close" in view.columns and view["close"].notna().any() else None
        c1, c2 = st.columns(2)
        c1.metric("Trading days", len(view))
        c2.metric("UL close (last)", f"{close:.2f}" if close is not None else "—")

    zoom_cols = st.columns([1, 1, 1, 3])
    if zoom_cols[0].button("Zoom in", help="Narrow the visible time window (Y rescales to this window)"):
        st.session_state[xkey] = _zoom_x_range(view, st.session_state.get(xkey), factor=0.5)
        st.rerun()
    if zoom_cols[1].button("Zoom out", help="Widen the visible window toward the full Range"):
        st.session_state[xkey] = _zoom_x_range(view, st.session_state.get(xkey), factor=2.0)
        st.rerun()
    if zoom_cols[2].button("Fit range", help="Show the full sidebar date Range on the chart"):
        st.session_state[xkey] = None
        st.rerun()

    dates_ord = view["date"].sort_values().reset_index(drop=True)
    n_days = len(dates_ord)
    if n_days >= 2:
        wx0, wx1 = _effective_x_window(view, st.session_state.get(xkey))
        i0 = int(dates_ord.searchsorted(wx0, side="left"))
        i1 = int(dates_ord.searchsorted(wx1, side="right")) - 1
        i0 = max(0, min(i0, n_days - 1))
        i1 = max(i0, min(i1, n_days - 1))
        span = zoom_cols[3].slider(
            "Chart window (day index in Range)",
            min_value=0,
            max_value=n_days - 1,
            value=(i0, i1),
            help="Drag ends to zoom the chart; synced with box-select.",
        )
        wx0, wx1 = dates_ord.iloc[span[0]].date(), dates_ord.iloc[span[1]].date()
        zoom_cols[3].caption(f"Visible: **{wx0}** → **{wx1}** ({span[1] - span[0] + 1} days)")
        if span != (i0, i1):
            if span[0] <= 0 and span[1] >= n_days - 1:
                st.session_state[xkey] = None
            else:
                st.session_state[xkey] = (
                    dates_ord.iloc[span[0]].isoformat(),
                    dates_ord.iloc[span[1]].isoformat(),
                )
            st.rerun()

    if underlying is None and "close" not in view.columns:
        st.info(f"Add `{DATA_DIR / symbol / UNDERLYING_CSV}` for candlesticks.")
    elif (view[LEG_COLS] == 0).all().all():
        st.info("Legs are placeholder zeros — ingest trades/statistics or run `pipeline.run_daily`.")
    else:
        nz = (view[LEG_COLS].abs().sum(axis=1) > 0).mean()
        st.caption(f"Indicator rows: {len(indicator):,} · window days with nonzero legs: {100 * nz:.0f}%")

    st.caption(
        "Use **Zoom in / out / Fit range**, the **Chart window** slider, or a **horizontal box** on the chart. "
        "All panes share the same x window; Y axes rescale to that window. "
        "Indicator panes: **green = calls**, **red = puts** (grouped daily bars). Subplot titles describe the bucket."
    )

    display_mode: LegWDisplayMode = st.radio(
        "Chart bucketing",
        options=("expiry_buckets", "net_day_exclusive"),
        format_func=lambda k: {
            "expiry_buckets": "Per expiry (DECISIONS) — up & down buckets same day OK",
            "net_day_exclusive": "Net day — one side per pane (roll splits hidden on W)",
        }[k],
        horizontal=True,
        help="Roll days: front expiry ΔOI<0 and back month ΔOI>0 ⇒ both buckets fire same session in CSV/spec.",
    )
    vis_window = _slice_for_x(view, st.session_state.get(xkey))
    leg_mix, w_mix = _mixed_bucket_share(vis_window, mode=display_mode)
    w_ca, w_pa, w_cr, w_pr = _w_components_for_mode(vis_window, mode=display_mode)
    mixed_count = int(_mixed_w_day_mask_from_components(w_ca, w_pa, w_cr, w_pr).sum())
    st.caption(
        f"**Mixed-W days** (top pane): **{mixed_count}** of "
        f"**{len(vis_window)}** visible sessions (**{100 * w_mix:.0f}%**) — rich edge-$ in **both** "
        f"ΔOI-up and ΔOI-down W buckets (same bucketing as W panes below). "
        f"On those days, hover values match W up / W down rows."
    )
    if display_mode == "expiry_buckets":
        st.caption(
            f"In the visible window, **{100 * leg_mix:.0f}%** of days have **both** leg buckets active; "
            f"**{100 * w_mix:.0f}%** for W (typical on rolls — different expiries). "
            "Switch to **Net day** if you want mutually exclusive panes."
        )

    fig = linked_dashboard_figure(
        view,
        symbol,
        x_range=st.session_state.get(xkey),
        display_mode=display_mode,
    )
    st.caption(
        "**Legs** = ΔOI × prem; **W** = rich edge-$ (≥ 0). "
        "Per-expiry buckets can both fire when different expiries move opposite ways same session."
    )

    select_state = st.plotly_chart(
        fig,
        use_container_width=True,
        on_select="rerun",
        selection_mode="box",
        key=f"plotly_{symbol}",
        config={"scrollZoom": False, "displayModeBar": True},
    )
    new_x = _x_range_from_plotly_state(select_state)
    if new_x is not None and new_x != st.session_state.get(xkey):
        st.session_state[xkey] = new_x
        st.rerun()

    zoomed = _slice_for_x(view, st.session_state.get(xkey))
    leg_sum = window_sums(zoomed, LEG_COLS)
    w_sum = window_sums(zoomed, W_COLS)

    m1, m2, m3, m4 = st.columns(4)
    r_open = ratio_log(leg_sum["P_add"], leg_sum["C_add"])
    r_net_num = leg_sum["P_add"] + leg_sum["P_remove"]
    r_net_den = leg_sum["C_add"] + leg_sum["C_remove"]
    r_net = ratio_log(r_net_num, r_net_den) if r_net_num > 0 and r_net_den > 0 else None

    m1.metric("Σ P_add (visible)", f"{leg_sum['P_add']:,.0f}")
    m2.metric("Σ C_add (visible)", f"{leg_sum['C_add']:,.0f}")
    m3.metric("log(ΣP_add / ΣC_add)", f"{r_open:.3f}" if r_open is not None else "—")
    m4.metric("Σ W_put_add", f"{w_sum['W_put_add']:,.0f}")

    with st.expander("Window totals & derived ratios"):
        st.write("**Leg sums (visible x window)**")
        st.dataframe(leg_sum.to_frame("sum"), use_container_width=True)
        st.write("**W sums (visible x window)**")
        st.dataframe(w_sum.to_frame("sum"), use_container_width=True)
        st.write("**Derived (ratio of sums, not mean of ratios)**")
        st.json(
            {
                "log_Padd_over_Cadd": r_open,
                "log_net_P_over_C": r_net,
                "P_add_per_W_put_add": leg_sum["P_add"] / w_sum["W_put_add"] if w_sum["W_put_add"] else None,
            }
        )

    with st.expander("Raw table"):
        st.dataframe(zoomed, use_container_width=True, hide_index=True)


if __name__ == "__main__":
    main()
