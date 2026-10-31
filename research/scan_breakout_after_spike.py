"""
After a call/put flow spike day, wait for price to break that day's range, then measure
forward path over the next N sessions.

Call spike → first close **above** spike day's **high** → max drawdown from breakout close
over forward window (how far price trades below breakout).

Put spike → first close **below** spike day's **low** → max rally from breakout close.

  python -m research.scan_breakout_after_spike --symbol ES --forward-days 30
"""

from __future__ import annotations

import argparse

import numpy as np
import pandas as pd

from research.load_data import add_derived_columns, load_merged
from research.price_regimes import add_near_extreme_flags
from research.signals import add_flow_features, trailing_spike_mask


SPIKE_MAP = {
    "w_call": "w_call",
    "w_put": "w_put",
    "c_add": "C_add",
    "p_add": "P_add",
    "w_call_add": "W_call_add",
    "w_put_add": "W_put_add",
}


def _spike_series(df: pd.DataFrame, key: str) -> pd.Series:
    col = SPIKE_MAP[key]
    return trailing_spike_mask(df[col])


def _find_breakout_up(close: pd.Series, high: pd.Series, start_i: int) -> int | None:
    h = float(high.iloc[start_i])
    for j in range(start_i + 1, len(close)):
        if float(close.iloc[j]) > h:
            return j
    return None


def _find_breakout_down(close: pd.Series, low: pd.Series, start_i: int) -> int | None:
    lo = float(low.iloc[start_i])
    for j in range(start_i + 1, len(close)):
        if float(close.iloc[j]) < lo:
            return j
    return None


def _find_close_above_level(close: pd.Series, level: float, start_j: int) -> int | None:
    for j in range(start_j + 1, len(close)):
        if float(close.iloc[j]) > level:
            return j
    return None


def _find_close_below_level(close: pd.Series, level: float, start_j: int) -> int | None:
    for j in range(start_j + 1, len(close)):
        if float(close.iloc[j]) < level:
            return j
    return None


def _events_spike_bar_up_then_down(
    df: pd.DataFrame,
    spike: pd.Series,
    *,
    forward_days: int,
    max_wait_first: int,
    max_wait_second: int,
) -> pd.DataFrame:
    """Spike day i: first close > spike high, then close < spike low; clock from second break."""
    rows: list[dict] = []
    close = df["close"]
    high = df["high"]
    low = df["low"]
    for i in np.where(spike.fillna(False))[0]:
        i = int(i)
        spike_high = float(high.iloc[i])
        spike_low = float(low.iloc[i])
        j = _find_close_above_level(close, spike_high, i)
        if j is None or j - i > max_wait_first:
            continue
        k = _find_close_below_level(close, spike_low, j)
        if k is None or k - j > max_wait_second:
            continue
        if k + forward_days >= len(df):
            continue
        start_close = float(close.iloc[k])
        fwd_high = float(high.iloc[k : k + forward_days + 1].max())
        fwd_low = float(low.iloc[k : k + forward_days + 1].min())
        rows.append(
            {
                "spike_date": df["date"].iloc[i],
                "first_break_date": df["date"].iloc[j],
                "second_break_date": df["date"].iloc[k],
                "wait_first": j - i,
                "wait_second": k - j,
                "start_close": start_close,
                "max_rally_pct": (fwd_high - start_close) / start_close if start_close else np.nan,
                "max_drop_pct": (start_close - fwd_low) / start_close if start_close else np.nan,
            }
        )
    return pd.DataFrame(rows)


def _events_spike_bar_down_then_up(
    df: pd.DataFrame,
    spike: pd.Series,
    *,
    forward_days: int,
    max_wait_first: int,
    max_wait_second: int,
) -> pd.DataFrame:
    """Spike day i: first close < spike low, then close > spike high; clock from second break."""
    rows: list[dict] = []
    close = df["close"]
    high = df["high"]
    low = df["low"]
    for i in np.where(spike.fillna(False))[0]:
        i = int(i)
        spike_high = float(high.iloc[i])
        spike_low = float(low.iloc[i])
        j = _find_close_below_level(close, spike_low, i)
        if j is None or j - i > max_wait_first:
            continue
        k = _find_close_above_level(close, spike_high, j)
        if k is None or k - j > max_wait_second:
            continue
        if k + forward_days >= len(df):
            continue
        start_close = float(close.iloc[k])
        fwd_high = float(high.iloc[k : k + forward_days + 1].max())
        fwd_low = float(low.iloc[k : k + forward_days + 1].min())
        rows.append(
            {
                "spike_date": df["date"].iloc[i],
                "first_break_date": df["date"].iloc[j],
                "second_break_date": df["date"].iloc[k],
                "wait_first": j - i,
                "wait_second": k - j,
                "start_close": start_close,
                "max_rally_pct": (fwd_high - start_close) / start_close if start_close else np.nan,
                "max_drop_pct": (start_close - fwd_low) / start_close if start_close else np.nan,
            }
        )
    return pd.DataFrame(rows)


def _events_spike_breakout_up(
    df: pd.DataFrame,
    spike: pd.Series,
    *,
    forward_days: int,
    max_wait: int,
) -> pd.DataFrame:
    rows: list[dict] = []
    close = df["close"]
    high = df["high"]
    low = df["low"]
    for i in np.where(spike.fillna(False))[0]:
        i = int(i)
        if i + max_wait >= len(df):
            continue
        j = _find_breakout_up(close, high, i)
        if j is None or j - i > max_wait:
            continue
        if j + forward_days >= len(df):
            continue
        start_close = float(close.iloc[j])
        fwd_low = float(low.iloc[j : j + forward_days + 1].min())
        fwd_high = float(high.iloc[j : j + forward_days + 1].max())
        dd = (start_close - fwd_low) / start_close if start_close else np.nan
        rows.append(
            {
                "spike_date": df["date"].iloc[i],
                "breakout_date": df["date"].iloc[j],
                "wait_days": j - i,
                "start_close": start_close,
                "max_drawdown_pct": dd,
                "max_rally_pct": (fwd_high - start_close) / start_close,
            }
        )
    return pd.DataFrame(rows)


def _events_spike_breakout_down(
    df: pd.DataFrame,
    spike: pd.Series,
    *,
    forward_days: int,
    max_wait: int,
) -> pd.DataFrame:
    rows: list[dict] = []
    close = df["close"]
    high = df["high"]
    low = df["low"]
    for i in np.where(spike.fillna(False))[0]:
        i = int(i)
        if i + max_wait >= len(df):
            continue
        j = _find_breakout_down(close, low, i)
        if j is None or j - i > max_wait:
            continue
        if j + forward_days >= len(df):
            continue
        start_close = float(close.iloc[j])
        fwd_high = float(high.iloc[j : j + forward_days + 1].max())
        fwd_low = float(low.iloc[j : j + forward_days + 1].min())
        rows.append(
            {
                "spike_date": df["date"].iloc[i],
                "breakout_date": df["date"].iloc[j],
                "wait_days": j - i,
                "start_close": start_close,
                "max_rally_pct": (fwd_high - start_close) / start_close if start_close else np.nan,
                "max_drawdown_pct": (start_close - fwd_low) / start_close,
            }
        )
    return pd.DataFrame(rows)


def _events_call_breakout_up(
    df: pd.DataFrame,
    spike: pd.Series,
    *,
    forward_days: int,
    max_wait: int,
) -> pd.DataFrame:
    rows: list[dict] = []
    close = df["close"]
    high = df["high"]
    low = df["low"]
    for i in np.where(spike.fillna(False))[0]:
        i = int(i)
        if i + max_wait >= len(df):
            continue
        j = _find_breakout_up(close, high, i)
        if j is None or j - i > max_wait:
            continue
        if j + forward_days >= len(df):
            continue
        start_close = float(close.iloc[j])
        fwd_low = float(low.iloc[j : j + forward_days + 1].min())
        fwd_high = float(high.iloc[j : j + forward_days + 1].max())
        dd = (start_close - fwd_low) / start_close if start_close else np.nan
        rows.append(
            {
                "spike_date": df["date"].iloc[i],
                "breakout_date": df["date"].iloc[j],
                "wait_days": j - i,
                "start_close": start_close,
                "spike_day_high": float(high.iloc[i]),
                "fwd_min_low": fwd_low,
                "max_drawdown_pct": dd,
                "fwd_max_high": fwd_high,
                "max_rally_from_start_pct": (fwd_high - start_close) / start_close,
            }
        )
    return pd.DataFrame(rows)


def _events_put_breakout_down(
    df: pd.DataFrame,
    spike: pd.Series,
    *,
    forward_days: int,
    max_wait: int,
) -> pd.DataFrame:
    rows: list[dict] = []
    close = df["close"]
    high = df["high"]
    low = df["low"]
    for i in np.where(spike.fillna(False))[0]:
        i = int(i)
        if i + max_wait >= len(df):
            continue
        j = _find_breakout_down(close, low, i)
        if j is None or j - i > max_wait:
            continue
        if j + forward_days >= len(df):
            continue
        start_close = float(close.iloc[j])
        fwd_high = float(high.iloc[j : j + forward_days + 1].max())
        fwd_low = float(low.iloc[j : j + forward_days + 1].min())
        rally = (fwd_high - start_close) / start_close if start_close else np.nan
        rows.append(
            {
                "spike_date": df["date"].iloc[i],
                "breakout_date": df["date"].iloc[j],
                "wait_days": j - i,
                "start_close": start_close,
                "spike_day_low": float(low.iloc[i]),
                "fwd_max_high": fwd_high,
                "max_rally_pct": rally,
                "fwd_min_low": fwd_low,
                "max_drawdown_pct": (start_close - fwd_low) / start_close,
            }
        )
    return pd.DataFrame(rows)


def _count_over_threshold(ev: pd.DataFrame, metric: str, threshold: float) -> tuple[int, int, float]:
    if ev.empty or metric not in ev.columns:
        return 0, 0, 0.0
    s = ev[metric].dropna()
    if s.empty:
        return 0, 0, 0.0
    n_over = int((s > threshold).sum())
    return len(s), n_over, n_over / len(s)


def _baseline_breakout_up_df(
    df: pd.DataFrame,
    *,
    forward_days: int,
    max_wait: int,
) -> pd.DataFrame:
    rows: list[dict] = []
    close, high, low = df["close"], df["high"], df["low"]
    for i in range(len(df) - max_wait - forward_days):
        j = _find_breakout_up(close, high, i)
        if j is None or j - i > max_wait:
            continue
        start_close = float(close.iloc[j])
        fwd_low = float(low.iloc[j : j + forward_days + 1].min())
        rows.append({"max_drawdown_pct": (start_close - fwd_low) / start_close})
    return pd.DataFrame(rows)


def _baseline_breakout_down_df(
    df: pd.DataFrame,
    *,
    forward_days: int,
    max_wait: int,
) -> pd.DataFrame:
    rows: list[dict] = []
    close, high, low = df["close"], df["high"], df["low"]
    for i in range(len(df) - max_wait - forward_days):
        j = _find_breakout_down(close, low, i)
        if j is None or j - i > max_wait:
            continue
        start_close = float(close.iloc[j])
        fwd_high = float(high.iloc[j : j + forward_days + 1].max())
        rows.append({"max_rally_pct": (fwd_high - start_close) / start_close})
    return pd.DataFrame(rows)


def _dual_threshold_row(
    label: str,
    ev: pd.DataFrame,
    metric: str,
    *,
    kind: str,
) -> dict:
    n1, o1, p1 = _count_over_threshold(ev, metric, 0.01)
    n3, o3, p3 = _count_over_threshold(ev, metric, 0.03)
    return {
        "setup": label,
        "n": n1,
        "kind": kind,
        "gt_1pct": o1,
        "pct_1": p1,
        "gt_3pct": o3,
        "pct_3": p3,
    }


def _threshold_row(label: str, ev: pd.DataFrame, metric: str, threshold: float, over_label: str) -> dict:
    n, n_over, pct = _count_over_threshold(ev, metric, threshold)
    return {
        "setup": label,
        "n": n,
        over_label: n_over,
        "pct": pct,
    }


def main() -> None:
    p = argparse.ArgumentParser(description="Breakout after call/put spike, forward path")
    p.add_argument("--symbol", default="ES")
    p.add_argument("--forward-days", type=int, default=30, help="Sessions after breakout close")
    p.add_argument("--max-wait", type=int, default=60, help="Max sessions after spike to allow breakout")
    p.add_argument(
        "--call-spike-on",
        default="w_call",
        choices=list(SPIKE_MAP.keys()),
        help="Call-side spike column (trailing spike quantile, default 99th pct)",
    )
    p.add_argument(
        "--put-spike-on",
        default="w_put",
        choices=list(SPIKE_MAP.keys()),
    )
    p.add_argument(
        "--dd-threshold",
        type=float,
        default=0.01,
        help="Count events where max drawdown (or rally for puts) exceeds this (0.01 = 1%%)",
    )
    p.add_argument(
        "--tie-extremes",
        action="store_true",
        help=(
            "Put spike @ near high: close>spike high then close<spike low; "
            "call spike @ near low: close<spike low then close>spike high"
        ),
    )
    p.add_argument("--range-lookback", type=int, default=63)
    p.add_argument("--range-pct", type=float, default=0.02)
    args = p.parse_args()

    raw = load_merged(args.symbol)
    df = add_flow_features(raw)
    df = add_derived_columns(df)
    if args.tie_extremes:
        df = add_near_extreme_flags(df, lookback=args.range_lookback, pct=args.range_pct)
    if not all(c in df.columns for c in ("open", "high", "low", "close")):
        raise SystemExit("need underlying OHLC")

    call_spike = _spike_series(df, args.call_spike_on)
    put_spike = _spike_series(df, args.put_spike_on)

    call_up = _events_spike_breakout_up(
        df, call_spike, forward_days=args.forward_days, max_wait=args.max_wait
    )
    call_dn = _events_spike_breakout_down(
        df, call_spike, forward_days=args.forward_days, max_wait=args.max_wait
    )
    put_up = _events_spike_breakout_up(
        df, put_spike, forward_days=args.forward_days, max_wait=args.max_wait
    )
    put_dn = _events_spike_breakout_down(
        df, put_spike, forward_days=args.forward_days, max_wait=args.max_wait
    )

    baseline_up = _baseline_breakout_up_df(df, forward_days=args.forward_days, max_wait=args.max_wait)
    baseline_dn = _baseline_breakout_down_df(df, forward_days=args.forward_days, max_wait=args.max_wait)

    rows = [
        _dual_threshold_row(
            f"CALL spike ({args.call_spike_on}) → close>spike HIGH",
            call_up,
            "max_drawdown_pct",
            kind="DD after break up",
        ),
        _dual_threshold_row(
            f"PUT spike ({args.put_spike_on}) → close<spike LOW",
            put_dn,
            "max_rally_pct",
            kind="rally after break dn",
        ),
        _dual_threshold_row(
            f"PUT spike ({args.put_spike_on}) → close>spike HIGH [opposite]",
            put_up,
            "max_drawdown_pct",
            kind="DD after break up",
        ),
        _dual_threshold_row(
            f"CALL spike ({args.call_spike_on}) → close<spike LOW [opposite]",
            call_dn,
            "max_rally_pct",
            kind="rally after break dn",
        ),
        _dual_threshold_row("baseline: close > anchor HIGH", baseline_up, "max_drawdown_pct", kind="DD"),
        _dual_threshold_row("baseline: close < anchor LOW", baseline_dn, "max_rally_pct", kind="rally"),
    ]

    print(
        f"{args.symbol}  forward={args.forward_days} sessions from breakout close  "
        f"max_wait={args.max_wait}"
    )
    print()
    print(
        "After breakout close: DD = (close − min low in window)/close; "
        "rally = (max high − close)/close. gt_1pct / gt_3pct = share with move > 1% / 3%."
    )
    print()
    print(pd.DataFrame(rows).to_string(index=False, float_format=lambda x: f"{x:.4f}"))

    print()
    print(
        f"CALL spike days: {int(call_spike.sum())}  "
        f"break up {len(call_up)}  break down (opposite) {len(call_dn)}"
    )
    print(
        f"PUT spike days: {int(put_spike.sum())}  "
        f"break down {len(put_dn)}  break up (opposite) {len(put_up)}"
    )

    if args.tie_extremes:
        near_l = df["near_roll_low"].fillna(False)
        near_h = df["near_roll_high"].fillna(False)
        call_at_low = call_spike & near_l
        put_at_high = put_spike & near_h

        ph_up_dn = _events_spike_bar_up_then_down(
            df,
            put_at_high,
            forward_days=args.forward_days,
            max_wait_first=args.max_wait,
            max_wait_second=args.max_wait,
        )
        cl_dn_up = _events_spike_bar_down_then_up(
            df,
            call_at_low,
            forward_days=args.forward_days,
            max_wait_first=args.max_wait,
            max_wait_second=args.max_wait,
        )

        tied_rows = [
            _dual_threshold_row(
                f"PUT @ near_{args.range_lookback}d HIGH: >spike H then <spike L [favorable drop]",
                ph_up_dn,
                "max_drop_pct",
                kind="drop after 2nd break",
            ),
            _dual_threshold_row(
                f"PUT @ near_{args.range_lookback}d HIGH: >spike H then <spike L [adverse rally]",
                ph_up_dn,
                "max_rally_pct",
                kind="rally after 2nd break",
            ),
            _dual_threshold_row(
                f"CALL @ near_{args.range_lookback}d LOW: <spike L then >spike H [favorable rally]",
                cl_dn_up,
                "max_rally_pct",
                kind="rally after 2nd break",
            ),
            _dual_threshold_row(
                f"CALL @ near_{args.range_lookback}d LOW: <spike L then >spike H [adverse drop]",
                cl_dn_up,
                "max_drop_pct",
                kind="drop after 2nd break",
            ),
        ]
        print()
        print(
            f"--- Tied to extremes: two-step spike bar breaks "
            f"(near {args.range_lookback}d, ±{args.range_pct:.0%}); "
            f"forward from 2nd-break close, max_wait each leg={args.max_wait} ---"
        )
        print()
        print(pd.DataFrame(tied_rows).to_string(index=False, float_format=lambda x: f"{x:.4f}"))
        print()
        print(
            f"PUT spike @ near high: {int(put_at_high.sum())}  "
            f"completed up-then-down {len(ph_up_dn)}"
        )
        print(
            f"CALL spike @ near low: {int(call_at_low.sum())}  "
            f"completed down-then-up {len(cl_dn_up)}"
        )


if __name__ == "__main__":
    main()
