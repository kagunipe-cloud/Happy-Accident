"""Compare stateful volume-crossover lead vs max-volume-per-day on ES ohlcv-1d DBN."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import databento as db
import pandas as pd

from pipeline.session import ts_to_trade_date

MONTH = {"F": 1, "G": 2, "H": 3, "J": 4, "K": 5, "M": 6, "N": 7, "Q": 8, "U": 9, "V": 10, "X": 11, "Z": 12}
ROOT = Path(__file__).resolve().parents[1] / "data/raw/databento/ohlcv-1d/GLBX-20260722-YU7AU47EQL"


def es_expiry_on(trade_date: date, symbol: str) -> date:
    td_y = trade_date.year
    yd = int(symbol[3:])
    m = MONTH[symbol[2]]
    year = td_y - (td_y % 10) + yd
    if year < td_y - 2:
        year += 10
    if year > td_y + 8:
        year -= 10
    return date(year, m, 15)


def load_per_contract() -> pd.DataFrame:
    paths = sorted(ROOT.glob("*.dbn.zst"))
    frames = []
    for i, p in enumerate(paths):
        if i and i % 1500 == 0:
            print(f"  read {i}/{len(paths)}")
        df = db.DBNStore.from_file(p).to_df()
        if df.empty:
            continue
        if "ts_event" not in df.columns:
            df = df.reset_index()
        frames.append(df)
    raw = pd.concat(frames, ignore_index=True)
    raw = raw[raw["symbol"].astype(str).str.match(r"^ES[A-Z]\d+$")].copy()
    raw["trade_date"] = pd.to_datetime(raw["ts_event"], utc=True).map(ts_to_trade_date)
    for c in ("open", "high", "low", "close", "volume"):
        raw[c] = raw[c].astype(float)
    raw = raw[raw["trade_date"].map(lambda d: d.weekday() < 5)]
    per = (
        raw.sort_values("volume", ascending=False)
        .groupby(["trade_date", "symbol"], as_index=False)
        .first()
    )
    per["expiry"] = [es_expiry_on(td, s) for td, s in zip(per["trade_date"], per["symbol"])]
    return per


def build_stateful_lead(per: pd.DataFrame) -> tuple[pd.DataFrame, list[date], list[dict]]:
    by_date = {d: g.sort_values("expiry") for d, g in per.groupby("trade_date")}
    dates = sorted(by_date)
    lead = by_date[dates[0]].sort_values("expiry").iloc[0]["symbol"]
    rows: list[dict] = []
    roll_days: list[date] = []
    skip_ahead: list[dict] = []

    for d in dates:
        g = by_date[d].sort_values("expiry")
        lead_row = g[g["symbol"] == lead]
        if lead_row.empty:
            lead_row = g.iloc[[0]]
            lead = lead_row.iloc[0]["symbol"]
        else:
            lead_row = lead_row.iloc[[0]]

        lead_exp = es_expiry_on(d, lead)
        next_rows = g[g["expiry"] > lead_exp].sort_values("expiry")

        if not next_rows.empty:
            nxt = next_rows.iloc[0]
            if nxt["volume"] > lead_row.iloc[0]["volume"]:
                roll_days.append(d)
                lead = nxt["symbol"]

        max_row = g.sort_values("volume", ascending=False).iloc[0]
        row = g[g["symbol"] == lead]
        if row.empty:
            row = g.sort_values("expiry").iloc[[0]]
            lead = row.iloc[0]["symbol"]
        else:
            row = row.iloc[[0]]

        r = row.iloc[0].to_dict()
        r["maxvol_symbol"] = max_row["symbol"]
        r["maxvol_volume"] = max_row["volume"]
        r["lead_volume"] = r["volume"]
        rows.append(r)

        if max_row["volume"] > lead_row.iloc[0]["volume"]:
            nxt_sym = next_rows.iloc[0]["symbol"] if not next_rows.empty else None
            nxt_vol = next_rows.iloc[0]["volume"] if not next_rows.empty else None
            if nxt_sym and max_row["symbol"] != nxt_sym and (nxt_vol is None or nxt_vol <= lead_row.iloc[0]["volume"]):
                skip_ahead.append(
                    {
                        "date": d,
                        "lead": lead_row.iloc[0]["symbol"],
                        "lead_vol": lead_row.iloc[0]["volume"],
                        "next_sym": nxt_sym,
                        "next_vol": nxt_vol,
                        "top_sym": max_row["symbol"],
                        "top_vol": max_row["volume"],
                    }
                )

    return pd.DataFrame(rows), roll_days, skip_ahead


def main() -> None:
    print("Loading per-contract bars from DBN...")
    per = load_per_contract()
    print(f"  {len(per):,} contract-days; trade dates {per['trade_date'].min()} -> {per['trade_date'].max()}")

    years = sorted(per["trade_date"].map(lambda d: d.year).unique())
    print(f"  Years present: {years[0]}..{years[-1]} ({len(years)} years)")
    if 2009 in years:
        print(f"  WARNING: 2009 sessions found: {(per['trade_date'].map(lambda d: d.year)==2009).sum()}")
    else:
        print("  2009 sessions: 0")

    lead_df, roll_days, skip_ahead = build_stateful_lead(per)

    maxvol_df = (
        per.sort_values("volume", ascending=False)
        .groupby("trade_date", as_index=False)
        .first()
        .rename(columns={"symbol": "symbol_max"})
    )

    cmp = lead_df.merge(
        maxvol_df[["trade_date", "symbol_max", "open", "high", "low", "close", "volume"]],
        on="trade_date",
        suffixes=("_lead", "_max"),
    )
    sym_diff = cmp[cmp["symbol"] != cmp["symbol_max"]]
    ohlc_diff = cmp[
        (cmp["open_lead"] != cmp["open_max"])
        | (cmp["high_lead"] != cmp["high_max"])
        | (cmp["low_lead"] != cmp["low_max"])
        | (cmp["close_lead"] != cmp["close_max"])
    ]

    roll_set = set(roll_days)
    on_roll = cmp[cmp["trade_date"].isin(roll_set)]
    roll_sym_diff = on_roll[on_roll["symbol"] != on_roll["symbol_max"]]

    print("\n=== STATEFUL LEAD vs MAX-VOL PER DAY ===")
    print(f"Sessions: {len(cmp):,}")
    print(f"First session: {cmp['trade_date'].min()}")
    print(f"Last session:  {cmp['trade_date'].max()}")
    print(f"Volume-crossover roll days: {len(roll_days)}")
    print(f"Symbol mismatches: {len(sym_diff)}")
    print(f"OHLC mismatches:   {len(ohlc_diff)}")
    print(f"Roll-day symbol mismatches: {len(roll_sym_diff)} / {len(on_roll)}")
    print(f"Skip-ahead edge cases (back month beats lead, next-in-chain has not crossed): {len(skip_ahead)}")

    if len(sym_diff):
        print("\nSymbol mismatch dates:")
        for _, r in sym_diff.iterrows():
            print(f"  {r['trade_date']} lead={r['symbol']} maxvol={r['symbol_max']}")

    if skip_ahead:
        print("\nSkip-ahead samples:")
        for a in skip_ahead[:10]:
            print(
                f"  {a['date']} lead={a['lead']}({a['lead_vol']:.0f}) "
                f"next={a['next_sym']}({a['next_vol']:.0f}) top={a['top_sym']}({a['top_vol']:.0f})"
            )

    ul = pd.read_csv(ROOT.parents[3] / "ES/underlying.csv", parse_dates=["date"])
    ul["trade_date"] = ul["date"].dt.date
    m2 = cmp.merge(ul, on="trade_date", how="outer", indicator=True)
    only_ul = m2[m2["_merge"] == "right_only"]
    only_lead = m2[m2["_merge"] == "left_only"]
    both = m2[m2["_merge"] == "both"]
    ul_diff = both[
        (both["close_lead"].round(4) != both["close"].round(4))
        | (both["high_lead"].round(4) != both["high"].round(4))
        | (both["low_lead"].round(4) != both["low"].round(4))
    ]
    print("\n=== underlying.csv vs STATEFUL LEAD ===")
    print(f"underlying.csv rows: {len(ul):,} ({ul['trade_date'].min()} -> {ul['trade_date'].max()})")
    print(f"In underlying only: {len(only_ul)}")
    print(f"In lead only:       {len(only_lead)}")
    print(f"OHLC diffs (both):  {len(ul_diff)} / {len(both)}")


if __name__ == "__main__":
    main()
