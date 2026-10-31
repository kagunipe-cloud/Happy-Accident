"""Build daily conviction indicator from downloaded Databento batch DBN files."""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from pathlib import Path

import databento as db
import pandas as pd

from pipeline.compute import compute_daily, compute_prem_by_expiry_side, daily_to_row
from pipeline.expiry_filter import strip_expiring_oi_delta
from pipeline.opex_adjust import (
    DEFAULT_OPEX_ADJUST,
    OpexAdjustMethod,
    OpexOiSamples,
    adjust_oi_delta_opex,
    is_opex_friday,
)
from pipeline.config import PRODUCTS, ProductConfig, option_definition_groups
from pipeline.databento_io import (
    STAT_OPEN_INTEREST,
    STAT_SETTLEMENT,
    _oi_delta,
    _sigma_yday,
)
from pipeline.session import (
    filter_statistics_to_trade_date,
    filter_to_trade_date,
    session_bounds_utc,
)

_FILENAME_DAY = re.compile(r"glbx-mdp3-(\d{8})\.")


def _read_dbn(path: Path) -> pd.DataFrame:
    df = db.DBNStore.from_file(path).to_df()
    if df.empty:
        return df
    if "ts_event" not in df.columns and df.index.name == "ts_event":
        df = df.reset_index()
    if "ts_event" in df.columns:
        df["ts_event"] = pd.to_datetime(df["ts_event"], utc=True)
    return df


def _index_dbn_files(job_root: Path) -> dict[date, Path]:
    out: dict[date, Path] = {}
    for p in job_root.rglob("glbx-mdp3-*.dbn.zst"):
        m = _FILENAME_DAY.search(p.name)
        if not m:
            continue
        d = datetime.strptime(m.group(1), "%Y%m%d").date()
        out[d] = p
    return out


def _utc_calendar_days_for_session(trade_date: date) -> set[date]:
    start, end = session_bounds_utc(trade_date)
    days: set[date] = {start.date(), end.date()}
    d = start.date()
    while d <= end.date():
        days.add(d)
        d += timedelta(days=1)
    return days


def _paths_for_session(file_index: dict[date, Path], trade_date: date) -> list[Path]:
    days = _utc_calendar_days_for_session(trade_date)
    return [file_index[d] for d in sorted(days) if d in file_index]


def _stat_paths_for_trade_date(file_index: dict[date, Path], trade_date: date) -> list[Path]:
    """EOD statistics often land in the UTC file after the CME trade date (ts_ref == trade_date)."""
    days = set(_utc_calendar_days_for_session(trade_date))
    days.add(trade_date + timedelta(days=1))
    days.add(trade_date + timedelta(days=2))
    return [file_index[d] for d in sorted(days) if d in file_index]


def _filter_options(def_df: pd.DataFrame, cfg: ProductConfig) -> pd.DataFrame:
    df = def_df.copy()
    if "group" in df.columns:
        allowed = option_definition_groups(cfg)
        df = df[df["group"].isin(allowed)]
    if "instrument_class" in df.columns:
        df = df[df["instrument_class"].isin(["C", "P", "K", "J"])]
    return df


def _side_from_row(row: pd.Series) -> str:
    ic = str(row.get("instrument_class", "")).upper()
    if ic in {"C", "CALL"}:
        return "call"
    if ic in {"P", "PUT"}:
        return "put"
    if row.get("put_call") == "C":
        return "call"
    if row.get("put_call") == "P":
        return "put"
    return "call" if " C" in str(row.get("raw_symbol", "")) else "put"


def instrument_table_from_definitions(def_df: pd.DataFrame, cfg: ProductConfig) -> pd.DataFrame:
    """Batch DBN definitions use pretty prices (points), not fixed-point."""
    opts = _filter_options(def_df, cfg)
    if opts.empty:
        return pd.DataFrame(columns=["instrument_id", "expiry", "strike", "side", "multiplier"])

    rows: list[dict] = []
    for _, r in opts.iterrows():
        expiry = pd.to_datetime(r.get("expiration"), utc=True)
        raw_strike = r.get("strike_price")
        if raw_strike is None or pd.isna(raw_strike):
            continue
        strike = float(raw_strike)
        rows.append(
            {
                "instrument_id": int(r["instrument_id"]),
                "expiry": expiry,
                "strike": strike,
                "side": _side_from_row(r),
                "multiplier": cfg.option_multiplier,
            }
        )
    if not rows:
        return pd.DataFrame(columns=["instrument_id", "expiry", "strike", "side", "multiplier"])
    return pd.DataFrame(rows).drop_duplicates(subset=["instrument_id"], keep="last")


def load_instruments_for_session(
    def_index: dict[date, Path],
    trade_date: date,
    cfg: ProductConfig,
) -> pd.DataFrame:
    paths = _paths_for_session(def_index, trade_date)
    if not paths:
        return pd.DataFrame(columns=["instrument_id", "expiry", "strike", "side", "multiplier"])

    _, session_end = session_bounds_utc(trade_date)
    frames: list[pd.DataFrame] = []
    for p in paths:
        df = _read_dbn(p)
        if df.empty:
            continue
        df = df[df["ts_event"] <= session_end]
        frames.append(df)
    if not frames:
        return pd.DataFrame(columns=["instrument_id", "expiry", "strike", "side", "multiplier"])

    merged = pd.concat(frames, ignore_index=True)
    merged = merged.sort_values("ts_event").drop_duplicates(subset=["instrument_id"], keep="last")
    return instrument_table_from_definitions(merged, cfg)


def _statistics_for_session(
    stat_index: dict[date, Path],
    trade_date: date,
    inst: pd.DataFrame,
    stat_type: int,
) -> pd.DataFrame:
    if inst.empty:
        return pd.DataFrame(columns=["instrument_id"])

    ids = set(inst["instrument_id"].astype(int))
    paths = _stat_paths_for_trade_date(stat_index, trade_date)
    frames: list[pd.DataFrame] = []
    for p in paths:
        df = _read_dbn(p)
        if df.empty:
            continue
        df = df[df["stat_type"] == stat_type]
        df = df[df["instrument_id"].isin(ids)]
        if df.empty:
            continue
        df = filter_statistics_to_trade_date(df, trade_date)
        if not df.empty:
            frames.append(df)

    if not frames:
        return pd.DataFrame(columns=["instrument_id"])

    stats = pd.concat(frames, ignore_index=True)
    stats = stats.sort_values("ts_event").groupby("instrument_id", as_index=False).last()
    return stats


def statistics_oi(
    stat_index: dict[date, Path], trade_date: date, inst: pd.DataFrame
) -> pd.DataFrame:
    stats = _statistics_for_session(stat_index, trade_date, inst, STAT_OPEN_INTEREST)
    if stats.empty:
        return pd.DataFrame(columns=["instrument_id", "oi"])
    return stats.rename(columns={"quantity": "oi"})[["instrument_id", "oi"]]


def statistics_settlement(
    stat_index: dict[date, Path], trade_date: date, inst: pd.DataFrame
) -> pd.DataFrame:
    stats = _statistics_for_session(stat_index, trade_date, inst, STAT_SETTLEMENT)
    if stats.empty:
        return pd.DataFrame(columns=["instrument_id", "settle"])
    stats["settle"] = stats["price"].astype(float)
    return stats[["instrument_id", "settle"]]


def load_trades_for_session(
    trade_index: dict[date, Path],
    trade_date: date,
    inst: pd.DataFrame,
) -> pd.DataFrame:
    if inst.empty:
        return pd.DataFrame(columns=["ts", "expiry", "strike", "side", "price", "size", "multiplier"])

    paths = _paths_for_session(trade_index, trade_date)
    frames: list[pd.DataFrame] = []
    for p in paths:
        df = _read_dbn(p)
        if df.empty:
            continue
        frames.append(df)
    if not frames:
        return pd.DataFrame(columns=["ts", "expiry", "strike", "side", "price", "size", "multiplier"])

    trades = pd.concat(frames, ignore_index=True)
    inst_cols = inst.rename(columns={"side": "opt_side"})
    # Only listed ES options (C/P); drops ES.FUT, spreads/combos, other GLBX symbols in the file.
    trades = trades.merge(inst_cols, on="instrument_id", how="inner")
    trades["side"] = trades["opt_side"]
    trades["ts"] = pd.to_datetime(trades["ts_event"], utc=True)
    trades["price"] = trades["price"].astype(float)
    trades["size"] = trades["size"].astype(float)
    trades = filter_to_trade_date(trades, trade_date, ts_col="ts")
    return trades[["ts", "expiry", "strike", "side", "price", "size", "multiplier"]]


def load_futures_close_series(data_dir: Path, root: str) -> pd.Series:
    """Daily F from ingested underlying.csv, indexed by CME trade date."""
    path = data_dir / root.upper() / "underlying.csv"
    if not path.exists():
        return pd.Series(dtype=float)
    ul = pd.read_csv(path, parse_dates=["date"])
    s = ul.set_index("date")["close"].astype(float).sort_index()
    s.index = pd.Index([ts.date() for ts in s.index], name="date")
    return s


def close_on_or_before(closes: pd.Series, trade_date: date) -> float | None:
    if closes.empty:
        return None
    idx = closes.index[closes.index <= trade_date]
    if len(idx) == 0:
        return None
    return float(closes.loc[idx[-1]])


def constant_fut_series(trade_date: date, close: float) -> pd.Series:
    start, end = session_bounds_utc(trade_date)
    return pd.Series([close, close], index=pd.DatetimeIndex([start, end], tz="UTC"))


def prior_trade_date_with_instruments(
    def_index: dict[date, Path],
    trade_date: date,
    cfg: ProductConfig,
    *,
    max_skip: int = 7,
) -> tuple[date | None, pd.DataFrame]:
    for offset in range(1, max_skip + 1):
        d_prev = trade_date - timedelta(days=offset)
        inst = load_instruments_for_session(def_index, d_prev, cfg)
        if not inst.empty:
            return d_prev, inst
    return None, pd.DataFrame(columns=["instrument_id", "expiry", "strike", "side", "multiplier"])


def build_daily_rows(
    root: str,
    *,
    def_root: Path,
    stat_root: Path,
    trade_root: Path,
    start: date,
    end: date,
    underlying_closes: pd.Series,
    epsilon: float = 0.0,
    opex_adjust: OpexAdjustMethod | None = DEFAULT_OPEX_ADJUST,
    checkpoint_path: Path | None = None,
    resume: bool = False,
    checkpoint_every: int = 50,
) -> pd.DataFrame:
    cfg = PRODUCTS[root.upper()]
    def_index = _index_dbn_files(def_root)
    stat_index = _index_dbn_files(stat_root)
    trade_index = _index_dbn_files(trade_root)

    if underlying_closes.empty:
        trade_days: list[date] = []
    else:
        trade_days = [
            d for d in underlying_closes.index.tolist() if isinstance(d, date) and start <= d <= end
        ]

    rows: list[dict] = []
    skip_dates: set[date] = set()
    if resume and checkpoint_path is not None and checkpoint_path.exists():
        cp = pd.read_csv(checkpoint_path, parse_dates=["date"])
        rows = cp.to_dict("records")
        skip_dates = {pd.Timestamp(r["date"]).date() for r in rows}
        remaining = [d for d in trade_days if d not in skip_dates]
        print(f"  resume: loaded {len(rows)} rows from {checkpoint_path}", flush=True)
        if remaining:
            print(
                f"  resume: {len(skip_dates)} dates in checkpoint, "
                f"{len(remaining)} left; next {remaining[0].isoformat()}",
                flush=True,
            )

    n_days = len(trade_days)
    done = len(rows)

    opex_samples = OpexOiSamples()
    opex_baseline: dict[str, float] | None = None
    if opex_adjust:
        print(f"  OPEX adjust pass 1: collecting samples ({opex_adjust})...", flush=True)
        for cur in trade_days:
            if not is_opex_friday(cur):
                continue
            inst = load_instruments_for_session(def_index, cur, cfg)
            if inst.empty:
                continue
            d_prev, inst_prev = prior_trade_date_with_instruments(def_index, cur, cfg)
            if d_prev is None or inst_prev.empty:
                continue
            oi_t = statistics_oi(stat_index, cur, inst)
            oi_tm1 = statistics_oi(stat_index, d_prev, inst_prev)
            oi_delta = _oi_delta(inst, oi_t, inst_prev, oi_tm1)
            oi_delta = strip_expiring_oi_delta(oi_delta, cur)
            opex_samples.record(oi_delta)
        opex_baseline = opex_samples.baseline(opex_adjust)
        print(
            f"  OPEX samples: {len(opex_samples.side_sums)} Fridays, baseline={opex_baseline}",
            flush=True,
        )

    for i, cur in enumerate(trade_days, start=1):
        if cur in skip_dates:
            continue
        if done % 25 == 0 or i == n_days:
            print(
                f"  processing {cur.isoformat()} "
                f"(rows {done + 1}/{n_days}, calendar {i}/{n_days})",
                flush=True,
            )

        inst = load_instruments_for_session(def_index, cur, cfg)
        if inst.empty:
            continue

        d_prev, inst_prev = prior_trade_date_with_instruments(def_index, cur, cfg)
        if d_prev is None or inst_prev.empty:
            continue

        f_today = close_on_or_before(underlying_closes, cur)
        f_prev = close_on_or_before(underlying_closes, d_prev)
        if f_today is None or f_prev is None:
            continue

        oi_t = statistics_oi(stat_index, cur, inst)
        oi_tm1 = statistics_oi(stat_index, d_prev, inst_prev)
        oi_delta = _oi_delta(inst, oi_t, inst_prev, oi_tm1)
        oi_delta = strip_expiring_oi_delta(oi_delta, cur)
        if opex_adjust and is_opex_friday(cur) and opex_baseline is not None:
            oi_delta = adjust_oi_delta_opex(oi_delta, opex_adjust, opex_baseline)
        oi_expiry = (
            oi_delta.groupby(["expiry", "side"], as_index=False)["oi_delta"]
            .sum()
            .rename(columns={"oi_delta": "oi"})
        )

        settle_prev = statistics_settlement(stat_index, d_prev, inst_prev)
        fut_t = constant_fut_series(cur, f_today)
        fut_prev = constant_fut_series(d_prev, f_prev)
        sigma = _sigma_yday(inst_prev, settle_prev, fut_prev, d_prev, cfg.r)

        trades = load_trades_for_session(trade_index, cur, inst)
        prem_expiry = compute_prem_by_expiry_side(
            trades,
            sigma_yday=sigma,
            fut_by_ts=fut_t,
            r=cfg.r,
            epsilon=epsilon,
        )
        out = compute_daily(
            date=cur.isoformat(),
            root=root.upper(),
            oi_expiry=oi_expiry,
            prem_expiry=prem_expiry,
        )
        rows.append(daily_to_row(out))
        done += 1
        if checkpoint_path is not None and done % checkpoint_every == 0:
            pd.DataFrame(rows).to_csv(checkpoint_path, index=False)
            print(f"  checkpoint {done} rows -> {checkpoint_path}", flush=True)
        if done % 50 == 0 or i == n_days:
            print(f"  trade dates {done}/{n_days} (through {cur.isoformat()})", flush=True)

    if not rows:
        return pd.DataFrame(
            columns=[
                "date",
                "C_add",
                "C_remove",
                "P_add",
                "P_remove",
                "W_call_add",
                "W_call_remove",
                "W_put_add",
                "W_put_remove",
            ]
        )
    df = pd.DataFrame(rows)
    df["date"] = pd.to_datetime(df["date"])
    return df.sort_values("date").reset_index(drop=True)


def build_daily_rows_multi(
    root: str,
    *,
    def_root: Path,
    stat_root: Path,
    trade_root: Path,
    start: date,
    end: date,
    underlying_closes: pd.Series,
    epsilon: float = 0.0,
    opex_methods: tuple[OpexAdjustMethod | None, ...] = (),
) -> dict[str, pd.DataFrame]:
    """
    One pass over trade days; build daily legs for raw + several OPEX adjust methods.
    Keys: ``raw`` plus each non-None method name.
    """
    cfg = PRODUCTS[root.upper()]
    def_index = _index_dbn_files(def_root)
    stat_index = _index_dbn_files(stat_root)
    trade_index = _index_dbn_files(trade_root)

    if underlying_closes.empty:
        trade_days: list[date] = []
    else:
        trade_days = [
            d for d in underlying_closes.index.tolist() if isinstance(d, date) and start <= d <= end
        ]

    labels: list[str] = ["raw"]
    adjust_methods: list[OpexAdjustMethod] = []
    for m in opex_methods:
        if m is None:
            continue
        labels.append(m)
        adjust_methods.append(m)

    opex_samples = OpexOiSamples()
    for cur in trade_days:
        if not is_opex_friday(cur):
            continue
        inst = load_instruments_for_session(def_index, cur, cfg)
        if inst.empty:
            continue
        d_prev, inst_prev = prior_trade_date_with_instruments(def_index, cur, cfg)
        if d_prev is None or inst_prev.empty:
            continue
        oi_t = statistics_oi(stat_index, cur, inst)
        oi_tm1 = statistics_oi(stat_index, d_prev, inst_prev)
        oi_delta = _oi_delta(inst, oi_t, inst_prev, oi_tm1)
        oi_delta = strip_expiring_oi_delta(oi_delta, cur)
        opex_samples.record(oi_delta)

    baselines = {m: opex_samples.baseline(m) for m in adjust_methods}
    print(
        f"  OPEX pass-1: {len(opex_samples.side_sums)} Fridays in range; baselines computed",
        flush=True,
    )

    row_lists: dict[str, list[dict]] = {lb: [] for lb in labels}
    n_days = len(trade_days)
    done = 0

    for i, cur in enumerate(trade_days, start=1):
        if i == 1 or i % 50 == 0 or i == n_days:
            print(f"  multi build {cur.isoformat()} ({i}/{n_days})", flush=True)

        inst = load_instruments_for_session(def_index, cur, cfg)
        if inst.empty:
            continue
        d_prev, inst_prev = prior_trade_date_with_instruments(def_index, cur, cfg)
        if d_prev is None or inst_prev.empty:
            continue
        f_today = close_on_or_before(underlying_closes, cur)
        f_prev = close_on_or_before(underlying_closes, d_prev)
        if f_today is None or f_prev is None:
            continue

        oi_t = statistics_oi(stat_index, cur, inst)
        oi_tm1 = statistics_oi(stat_index, d_prev, inst_prev)
        oi_delta = _oi_delta(inst, oi_t, inst_prev, oi_tm1)
        oi_delta = strip_expiring_oi_delta(oi_delta, cur)

        settle_prev = statistics_settlement(stat_index, d_prev, inst_prev)
        fut_t = constant_fut_series(cur, f_today)
        fut_prev = constant_fut_series(d_prev, f_prev)
        sigma = _sigma_yday(inst_prev, settle_prev, fut_prev, d_prev, cfg.r)
        trades = load_trades_for_session(trade_index, cur, inst)
        prem_expiry = compute_prem_by_expiry_side(
            trades,
            sigma_yday=sigma,
            fut_by_ts=fut_t,
            r=cfg.r,
            epsilon=epsilon,
        )

        def _row_for_delta(od: pd.DataFrame) -> dict:
            oi_exp = (
                od.groupby(["expiry", "side"], as_index=False)["oi_delta"]
                .sum()
                .rename(columns={"oi_delta": "oi"})
            )
            out = compute_daily(
                date=cur.isoformat(),
                root=root.upper(),
                oi_expiry=oi_exp,
                prem_expiry=prem_expiry,
            )
            return daily_to_row(out)

        if is_opex_friday(cur):
            for lb in labels:
                od = oi_delta
                if lb != "raw":
                    od = adjust_oi_delta_opex(oi_delta, lb, baselines[lb])
                row_lists[lb].append(_row_for_delta(od))
        else:
            row = _row_for_delta(oi_delta)
            for lb in labels:
                row_lists[lb].append(row)
        done += 1

    out: dict[str, pd.DataFrame] = {}
    cols = [
        "date",
        "C_add",
        "C_remove",
        "P_add",
        "P_remove",
        "W_call_add",
        "W_call_remove",
        "W_put_add",
        "W_put_remove",
    ]
    for lb, rows in row_lists.items():
        if not rows:
            out[lb] = pd.DataFrame(columns=cols)
        else:
            df = pd.DataFrame(rows)
            df["date"] = pd.to_datetime(df["date"])
            out[lb] = df.sort_values("date").reset_index(drop=True)
    return out
