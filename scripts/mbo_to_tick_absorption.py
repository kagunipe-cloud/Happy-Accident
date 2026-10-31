#!/usr/bin/env python3
"""Convert Databento MBO DBN to trades, book, and full event CSVs for tick absorption."""

from __future__ import annotations

import argparse
import csv
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import databento as db
from databento_dbn import UNDEF_PRICE


def _side_book(side: str) -> str | None:
    s = str(side).strip().upper()
    if s in {"B", "BID"}:
        return "bid"
    if s in {"A", "ASK"}:
        return "ask"
    return None


def _side_aggressor(side: str) -> str | None:
    s = str(side).strip().upper()
    if s in {"B", "BID"}:
        return "buy"
    if s in {"A", "ASK"}:
        return "sell"
    return None


def _ts_iso(ts_event: int) -> str:
    sec = ts_event / 1_000_000_000
    dt = datetime.fromtimestamp(sec, tz=timezone.utc)
    return dt.isoformat()


@dataclass
class LevelBook:
    orders: dict[int, tuple[str, float, int]] = field(default_factory=dict)
    levels: dict[tuple[str, float], int] = field(default_factory=lambda: defaultdict(int))

    def reset(self) -> list[tuple[str, float]]:
        changed = list(self.levels.keys())
        self.orders.clear()
        self.levels.clear()
        return changed

    def _remove_order(self, order_id: int, reduce_by: int) -> tuple[str, float] | None:
        state = self.orders.get(order_id)
        if state is None:
            return None
        side, price, old_size = state
        delta = min(max(reduce_by, 0), old_size)
        if delta <= 0:
            return None
        self.levels[(side, price)] -= delta
        if self.levels[(side, price)] <= 0:
            del self.levels[(side, price)]
        new_size = old_size - delta
        if new_size <= 0:
            del self.orders[order_id]
        else:
            self.orders[order_id] = (side, price, new_size)
        return side, price

    def add(self, order_id: int, side: str, price: float, size: int) -> tuple[str, float] | None:
        if size <= 0:
            return None
        self.orders[order_id] = (side, price, size)
        self.levels[(side, price)] += size
        return side, price

    def modify(self, order_id: int, side: str, price: float, size: int) -> list[tuple[str, float]]:
        changed: list[tuple[str, float]] = []
        if order_id in self.orders:
            old_side, old_price, _ = self.orders[order_id]
            removed = self._remove_order(order_id, self.orders[order_id][2])
            if removed:
                changed.append(removed)
            else:
                changed.append((old_side, old_price))
        if size > 0:
            added = self.add(order_id, side, price, size)
            if added:
                changed.append(added)
        return changed

    def cancel_or_fill(self, order_id: int, size: int) -> tuple[str, float] | None:
        return self._remove_order(order_id, size)


def _level_filter(
    levels: list[float] | None,
    *,
    tick_size: float,
    tol_ticks: float,
):
    if not levels:
        return lambda _side, _price: True

    tol = tol_ticks * tick_size

    def _keep(_side: str, price: float) -> bool:
        return any(abs(price - level) <= tol for level in levels)

    return _keep


def convert_mbo(
    mbo_path: Path,
    trades_path: Path,
    book_path: Path,
    events_path: Path,
    *,
    levels: list[float] | None = None,
    tick_size: float = 0.01,
    tol_ticks: float = 0.5,
    progress_every: int = 500_000,
) -> tuple[int, int, int]:
    store = db.DBNStore.from_file(mbo_path)
    keep_book = _level_filter(levels, tick_size=tick_size, tol_ticks=tol_ticks)

    book = LevelBook()
    trades_path.parent.mkdir(parents=True, exist_ok=True)

    trade_count = 0
    book_count = 0
    event_count = 0
    n = 0

    with (
        trades_path.open("w", newline="", encoding="utf-8") as tf,
        book_path.open("w", newline="", encoding="utf-8") as bf,
        events_path.open("w", newline="", encoding="utf-8") as ef,
    ):
        tw = csv.writer(tf)
        bw = csv.writer(bf)
        ew = csv.writer(ef)
        tw.writerow(["timestamp", "price", "size", "aggressor"])
        bw.writerow(["timestamp", "price", "side", "size"])
        ew.writerow(["timestamp", "kind", "action", "price", "size", "side", "aggressor", "depth"])

        def emit_trade(ts: str, action: str, price: float, size: int, aggressor: str) -> None:
            nonlocal trade_count, event_count
            tw.writerow([ts, f"{price:.10g}", size, aggressor])
            ew.writerow([ts, "trade", action, f"{price:.10g}", size, "", aggressor, ""])
            trade_count += 1
            event_count += 1

        def emit_book(ts: str, action: str, side: str, price: float) -> None:
            nonlocal book_count, event_count
            if not keep_book(side, price):
                return
            total = book.levels.get((side, price), 0)
            bw.writerow([ts, f"{price:.10g}", side, total])
            ew.writerow([ts, "book", action, f"{price:.10g}", total, side, "", total])
            book_count += 1
            event_count += 1

        for rec in store:
            n += 1
            if progress_every and n % progress_every == 0:
                print(
                    f"  … {n:,} MBO records  trades={trade_count:,}  "
                    f"book_rows={book_count:,}  events={event_count:,}"
                )

            action = str(rec.action)
            ts = _ts_iso(rec.ts_event)

            if action == "T":
                agg = _side_aggressor(rec.side)
                if agg is None:
                    continue
                price = rec.pretty_price
                size = int(rec.size)
                if size <= 0:
                    continue
                emit_trade(ts, action, price, size, agg)
                continue

            if action == "N":
                continue

            if action == "R":
                for side, price in book.reset():
                    emit_book(ts, action, side, price)
                continue

            book_side = _side_book(rec.side)
            if book_side is None:
                continue

            price_raw = rec.price
            if price_raw in {UNDEF_PRICE, 0}:
                continue
            price = rec.pretty_price
            size = int(rec.size)
            order_id = int(rec.order_id)

            changed: list[tuple[str, float]] = []
            if action == "A":
                hit = book.add(order_id, book_side, price, size)
                if hit:
                    changed.append(hit)
            elif action == "C":
                hit = book.cancel_or_fill(order_id, size)
                if hit:
                    changed.append(hit)
            elif action == "M":
                changed.extend(book.modify(order_id, book_side, price, size))
            elif action == "F":
                hit = book.cancel_or_fill(order_id, size)
                if hit:
                    changed.append(hit)

            for side, px in changed:
                emit_book(ts, action, side, px)

    return trade_count, book_count, event_count


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    default_mbo = root / "data" / "raw" / "cl" / "cl_mbo.dbn.zst"

    parser = argparse.ArgumentParser(
        description="Convert Databento MBO (.dbn.zst) to trades.csv, book.csv, and events.csv."
    )
    parser.add_argument("mbo", type=Path, nargs="?", default=default_mbo, help="MBO DBN path")
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=None,
        help="Output directory (default: same folder as MBO file)",
    )
    parser.add_argument(
        "--levels",
        default="",
        help="Optional comma prices — book CSV only includes updates near these levels",
    )
    parser.add_argument("--tick-size", type=float, default=0.01, help="Tick size (CL=0.01)")
    parser.add_argument(
        "--tol-ticks",
        type=float,
        default=0.5,
        help="Level tolerance in ticks when --levels is set",
    )
    args = parser.parse_args()

    mbo_path = args.mbo.expanduser().resolve()
    if not mbo_path.exists():
        raise SystemExit(f"MBO file not found: {mbo_path}")

    out_dir = (args.out_dir or mbo_path.parent).expanduser().resolve()
    trades_path = out_dir / "trades.csv"
    book_path = out_dir / "book.csv"
    events_path = out_dir / "events.csv"

    levels = [float(x.strip()) for x in args.levels.split(",") if x.strip()] or None

    print(f"Input:  {mbo_path}")
    print(f"Output: {trades_path}")
    print(f"        {book_path}")
    print(f"        {events_path}")
    if levels:
        print(f"Book filter: {len(levels)} level(s), tick={args.tick_size}, tol={args.tol_ticks} ticks")
    else:
        print("Book filter: none (all price-level updates — large file)")

    trade_count, book_count, event_count = convert_mbo(
        mbo_path,
        trades_path,
        book_path,
        events_path,
        levels=levels,
        tick_size=args.tick_size,
        tol_ticks=args.tol_ticks,
    )
    print(f"Done. trades={trade_count:,}  book_rows={book_count:,}  events={event_count:,}")


if __name__ == "__main__":
    main()
