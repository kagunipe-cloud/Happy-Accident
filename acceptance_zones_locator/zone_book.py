#!/usr/bin/env python3
"""Zone book: one live set of untested bands per (lookback, zone floor) on the stitched tape.

Rules, per rolling lookback lb, zone floor f and break % bp:
  - Bands: each session's pick_places(z_all with done >= baseline_lb * f%), added at formation.
  - Break: the first side whose volume strictly outside [lo, hi] since formation end reaches
    break_volume_floor(origin-day baseline_lb, bp).
  - Revisit: the first print back inside the band, entered from the break side, after the break.
  - Entry: that revisit, however many sessions after the break (carry_age is recorded on the
    trade so any carry rule is a filter on the output).
  - Ladder: bands in the same (lb, f) book that formed by the revisit and have not been revisited
    at their own break threshold, sorted by (lo, hi, session). Stop and target are the adjacent
    ladder bands on the loss and profit side.
  - Nothing crosses a calendar hole in the data (gap > MAX_GAP_DAYS between sessions).

Each band's break and revisit are tracked incrementally on each new session's prints only.
"""
from __future__ import annotations

import datetime as dt
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from backtest_revisit import (  # noqa: E402
    TradeResult,
    break_volume_floor,
    legs_from_stop_target,
    pick_places,
    session_at_index,
    top_marks,
)
from backtest_revisit_stitched import (  # noqa: E402
    OpenLeg,
    continue_open_leg,
    open_leg_key,
    write_sweep_progress,
)
from session_volume import baselines_for_day, load_contracts_series  # noqa: E402
from stitch_chain import IncrementalTape, list_session_dirs  # noqa: E402

MAX_GAP_DAYS = 5
NO_REVISIT = np.iinfo(np.int64).max

UNTOUCHED, BROKEN, REVISITED = 0, 1, 2
UP, DOWN = 0, 1


def session_date(sdir: Path) -> dt.date:
    return dt.date.fromisoformat(sdir.name)


@dataclass
class Book:
    """Members of one (lookback, zone floor) book; tid has one column per break %."""

    gid: list[int]
    place: list[int]
    done: list[int]
    tid: list[list[int]]


# Where the stop and target sit relative to the stop zone and target zone (long shown; shorts mirror):
#   edges: stop 1 tick past the stop zone's far edge, target 1 tick past the target zone's near edge
#   hvn:   stop 1 tick past the stop zone's heaviest price (far side), target 1 tick short of the
#          target zone's heaviest price (near side)
#   near:  stop and target 1 tick past each zone's near edge
#   far:   stop and target 1 tick past each zone's far edge
STOP_TARGET_MODES = ("edges", "hvn", "near", "far")

# Which ladder bands are the stop zone and target zone:
#   price:  per leg entry price — target zone is the nearest untested band whose near edge is in
#           profit from the entry; stop zone is the nearest untested band lying wholly on the loss
#           side of the entry. Bands the entry price sits inside are neither.
#   sorted: the bands adjacent to the entry band in the (lo, hi, session) sort (legacy).
NEIGHBOR_MODES = ("price", "sorted")

# Which return into a broken zone is the entry:
#   reclaim: after a down break, price comes back up through the zone and the entry is the later
#            return from above (buy); mirrored for up breaks (sell). Legacy behavior.
#   first:   the first return into the zone after the break is the entry: up break -> buy, down
#            break -> sell. A zone is tested at that first return, and only zones that have broken
#            sit on the stop/target ladder.
REVISIT_MODES = ("reclaim", "first")


def load_session_instruments(sdir: Path) -> np.ndarray:
    """Contract id per print, aligned with p.bin (same row filter as prep_trades); cached as inst.npy."""
    cache = sdir / "inst.npy"
    trades = sdir / "trades.csv"
    if cache.exists() and cache.stat().st_mtime >= trades.stat().st_mtime:
        return np.load(cache)
    d = pd.read_csv(trades, usecols=["instrument_id", "price", "size"])
    ok = d["price"].notna() & d["size"].notna() & (d["size"] > 0)
    inst = d.loc[ok, "instrument_id"].to_numpy(dtype=np.int64)
    np.save(cache, inst)
    return inst


class ZoneBook:
    def __init__(
        self,
        sessions: list[Path],
        floors: list[int],
        break_pcts: list[int],
        lookbacks: list[int],
        stop_target: str = "edges",
        neighbors: str = "sorted",
        revisit: str = "reclaim",
        roll_adjust: bool = False,
    ) -> None:
        if stop_target not in STOP_TARGET_MODES:
            raise ValueError(f"stop_target must be one of {STOP_TARGET_MODES}")
        if neighbors not in NEIGHBOR_MODES:
            raise ValueError(f"neighbors must be one of {NEIGHBOR_MODES}")
        if revisit not in REVISIT_MODES:
            raise ValueError(f"revisit must be one of {REVISIT_MODES}")
        self.stop_target = stop_target
        self.neighbors = neighbors
        self.revisit = revisit
        # Roll adjustment: at each contract switch, later prints shift by (last old price - first
        # new price) so the tape and every zone stay continuous across the roll. Trade prices are
        # then in adjusted terms; P&L is unaffected within a contract and ignores the roll jump.
        self.roll_adjust = roll_adjust
        self.roll_offset = 0
        self.roll_events: list[dict] = []
        self._session_offsets: np.ndarray | None = None
        self.sessions = sessions
        self.floors = sorted(set(int(x) for x in floors))
        self.break_pcts = sorted(set(int(x) for x in break_pcts))
        self.lookbacks = sorted(set(int(x) for x in lookbacks))
        self.contracts = load_contracts_series(sessions)
        self.tape = IncrementalTape()
        self.results: dict[tuple[int, int], list[TradeResult]] = {
            (lb, bp): [] for lb in self.lookbacks for bp in self.break_pcts
        }
        self.open_q: dict[tuple[int, int], dict[tuple, OpenLeg]] = {k: {} for k in self.results}
        # Legs at revisits with a full ladder, and legs actually placed (not skipped for geometry or unfilled).
        self.legs_attempted = 0
        self.legs_placed = 0
        self.reset()

    # ---- state -------------------------------------------------------------------------------

    def reset(self) -> None:
        self._prev_inst: int | None = None
        self._prev_raw: int | None = None
        self.geo_key: dict[tuple, int] = {}
        self.geo_lo: list[int] = []
        self.geo_hi: list[int] = []
        self.geo_fe: list[int] = []
        self.geo_si: list[int] = []
        self.geo_marks: list[list[int]] = []
        self.trk_key: dict[tuple[int, int], int] = {}
        self.t_gid = np.zeros(0, dtype=np.int64)
        self.t_T = np.zeros(0, dtype=np.int64)
        self.t_cup = np.zeros(0, dtype=np.int64)
        self.t_cdn = np.zeros(0, dtype=np.int64)
        self.t_state = np.zeros(0, dtype=np.int8)
        self.t_exc = np.zeros(0, dtype=np.int8)
        self.t_exc_end = np.zeros(0, dtype=np.int64)
        self.t_rev = np.zeros(0, dtype=np.int64)
        self.t_break_si = np.zeros(0, dtype=np.int64)
        self.books: dict[tuple[int, int], Book] = {
            (lb, f): Book([], [], [], []) for lb in self.lookbacks for f in self.floors
        }

    def adjust_last_session(self, sdir: Path) -> None:
        """Shift the newest session's prints so price is continuous across contract switches."""
        _name, s0, s1 = self.tape.segments[-1]
        inst = load_session_instruments(sdir)
        if len(inst) != s1 - s0:
            raise ValueError(f"{sdir.name}: {len(inst)} instrument rows vs {s1 - s0} prints")
        raw = self.tape.p[s0:s1].astype(np.int64)
        offsets = np.empty(len(raw), dtype=np.int64)
        offset = self.roll_offset
        if self._prev_inst is not None and inst[0] != self._prev_inst:
            jump = int(raw[0] - self._prev_raw)
            offset -= jump
            self.roll_events.append({"session": sdir.name, "where": "between sessions", "jump_ticks": jump})
        start = 0
        for c in (np.flatnonzero(inst[1:] != inst[:-1]) + 1).tolist():
            offsets[start:c] = offset
            jump = int(raw[c] - raw[c - 1])
            offset -= jump
            self.roll_events.append({"session": sdir.name, "where": "mid-session", "jump_ticks": jump})
            start = c
        offsets[start:] = offset
        self.tape.p[s0:s1] = (raw + offsets).astype(self.tape.p.dtype)
        self.roll_offset = offset
        self._prev_inst = int(inst[-1])
        self._prev_raw = int(raw[-1])
        self._session_offsets = offsets

    def _add_geometry(self, si: int, row, off: int) -> int:
        lo, hi = int(row.lo), int(row.hi)
        if self._session_offsets is not None:
            shift = int(self._session_offsets[int(row.a)])
            lo, hi = lo + shift, hi + shift
        key = (si, lo, hi, int(row.a), int(row.b))
        gid = self.geo_key.get(key)
        if gid is None:
            gid = len(self.geo_lo)
            self.geo_key[key] = gid
            self.geo_lo.append(lo)
            self.geo_hi.append(hi)
            self.geo_fe.append(int(row.b) + off)
            self.geo_si.append(si)
            self.geo_marks.append(
                top_marks(self.tape.p, self.tape.sz, int(row.a) + off, int(row.b) + off, 2)
            )
        return gid

    def register_session(self, si: int, sdir: Path) -> list[int]:
        """Add today's bands to every book; return ids of tracks created today."""
        off = self.tape.offset(sdir.name)
        z_all = pd.read_csv(sdir / "z_all.csv")
        if self._session_offsets is not None:
            so = self._session_offsets
            a = z_all["a"].to_numpy(dtype=np.int64)
            b_last = z_all["b"].to_numpy(dtype=np.int64) - 1
            z_all = z_all[so[a] == so[b_last]]
        bl = baselines_for_day(self.contracts, si, self.lookbacks)
        n0 = len(self.t_gid)
        new_gid: list[int] = []
        new_T: list[int] = []
        for lb in self.lookbacks:
            thresholds = [break_volume_floor(bl[lb], bp) for bp in self.break_pcts]
            for f in self.floors:
                z = z_all[z_all["done"] >= int(bl[lb] * f / 100)]
                if z.empty:
                    continue
                places = pick_places(z).sort_values(["lo", "hi"], kind="mergesort")
                book = self.books[(lb, f)]
                for place_i, row in enumerate(places.itertuples(), start=1):
                    gid = self._add_geometry(si, row, off)
                    tids = []
                    for T in thresholds:
                        tid = self.trk_key.get((gid, T))
                        if tid is None:
                            tid = n0 + len(new_gid)
                            self.trk_key[(gid, T)] = tid
                            new_gid.append(gid)
                            new_T.append(T)
                        tids.append(tid)
                    book.gid.append(gid)
                    book.place.append(place_i)
                    book.done.append(int(row.done))
                    book.tid.append(tids)
        k = len(new_gid)
        self.t_gid = np.concatenate([self.t_gid, np.asarray(new_gid, dtype=np.int64)])
        self.t_T = np.concatenate([self.t_T, np.asarray(new_T, dtype=np.int64)])
        self.t_cup = np.concatenate([self.t_cup, np.zeros(k, dtype=np.int64)])
        self.t_cdn = np.concatenate([self.t_cdn, np.zeros(k, dtype=np.int64)])
        self.t_state = np.concatenate([self.t_state, np.zeros(k, dtype=np.int8)])
        self.t_exc = np.concatenate([self.t_exc, np.zeros(k, dtype=np.int8)])
        self.t_exc_end = np.concatenate([self.t_exc_end, np.full(k, -1, dtype=np.int64)])
        self.t_rev = np.concatenate([self.t_rev, np.full(k, NO_REVISIT, dtype=np.int64)])
        self.t_break_si = np.concatenate([self.t_break_si, np.full(k, -1, dtype=np.int64)])
        return list(range(n0, n0 + k))

    # ---- break / revisit on today's prints --------------------------------------------------

    def _break_scan(self, tids: np.ndarray, start: int, end: int, si: int) -> None:
        """Exact break search on [start, end) for tracks of one geometry."""
        gid = int(self.t_gid[tids[0]])
        lo, hi = self.geo_lo[gid], self.geo_hi[gid]
        p = self.tape.p[start:end]
        sz = self.tape.sz[start:end]
        up = np.cumsum(np.where(p > hi, sz, 0))
        dn = np.cumsum(np.where(p < lo, sz, 0))
        m = len(p)
        for t in tids.tolist():
            need_up = self.t_T[t] - self.t_cup[t]
            need_dn = self.t_T[t] - self.t_cdn[t]
            uk = int(np.searchsorted(up, need_up, side="left"))
            dk = int(np.searchsorted(dn, need_dn, side="left"))
            if uk < m and (dk >= m or uk <= dk):
                self.t_state[t], self.t_exc[t], self.t_exc_end[t] = BROKEN, UP, start + uk
            elif dk < m:
                self.t_state[t], self.t_exc[t], self.t_exc_end[t] = BROKEN, DOWN, start + dk
            else:
                if m:
                    self.t_cup[t] += int(up[-1])
                    self.t_cdn[t] += int(dn[-1])
                continue
            self.t_break_si[t] = si

    def advance(self, si: int, new_tids: list[int]) -> None:
        s0, s1 = self.tape.segments[-1][1], self.tape.segments[-1][2]
        if s1 <= s0:
            return
        new_mask = np.zeros(len(self.t_gid), dtype=bool)
        new_mask[new_tids] = True

        # Tracks formed today: exact scan from formation end.
        by_gid: dict[int, list[int]] = {}
        for t in new_tids:
            by_gid.setdefault(int(self.t_gid[t]), []).append(t)
        for gid, tids in by_gid.items():
            self._break_scan(np.asarray(tids), self.geo_fe[gid], s1, si)

        # Older untouched tracks: today's outside volume from a price histogram first.
        old = np.flatnonzero((self.t_state == UNTOUCHED) & ~new_mask)
        if len(old):
            dp = self.tape.p[s0:s1]
            base = int(dp.min())
            w = np.bincount(dp - base, weights=self.tape.sz[s0:s1]).round().astype(np.int64)
            cw = np.cumsum(w)
            total = int(cw[-1])
            lo = np.asarray(self.geo_lo, dtype=np.int64)[self.t_gid[old]]
            hi = np.asarray(self.geo_hi, dtype=np.int64)[self.t_gid[old]]
            bi = lo - base - 1
            below = np.where(bi < 0, 0, cw[np.clip(bi, 0, len(cw) - 1)])
            ai = hi - base
            above = np.where(ai < 0, total, total - cw[np.clip(ai, 0, len(cw) - 1)])
            T = self.t_T[old]
            cand = (self.t_cup[old] + above >= T) | (self.t_cdn[old] + below >= T)
            quiet = old[~cand]
            self.t_cup[quiet] += above[~cand]
            self.t_cdn[quiet] += below[~cand]
            hot = old[cand]
            if len(hot):
                g = self.t_gid[hot]
                order = np.argsort(g, kind="stable")
                g, hot = g[order], hot[order]
                cuts = np.flatnonzero(np.diff(g)) + 1
                for grp in np.split(hot, cuts):
                    self._break_scan(grp, s0, s1, si)

        # Broken tracks: first paired revisit on today's prints.
        brk = np.flatnonzero(self.t_state == BROKEN)
        if not len(brk):
            return
        dp = self.tape.p[s0:s1]
        lo = np.asarray(self.geo_lo, dtype=np.int64)[self.t_gid[brk]]
        hi = np.asarray(self.geo_hi, dtype=np.int64)[self.t_gid[brk]]
        brk = brk[(lo <= int(dp.max())) & (hi >= int(dp.min()))]
        if not len(brk):
            return
        i0 = max(s0, 1)
        idx = np.arange(i0, s1)
        cur = self.tape.p[i0:s1]
        prev = self.tape.p[i0 - 1 : s1 - 1]
        key = self.t_gid[brk] * 2 + self.t_exc[brk]
        order = np.argsort(key, kind="stable")
        key, brk = key[order], brk[order]
        cuts = np.flatnonzero(np.diff(key)) + 1
        for grp in np.split(brk, cuts):
            gid = int(self.t_gid[grp[0]])
            lo_g, hi_g = self.geo_lo[gid], self.geo_hi[gid]
            inside = (cur >= lo_g) & (cur <= hi_g)
            if self.revisit == "first":
                hits = idx[inside]
            elif self.t_exc[grp[0]] == DOWN:
                hits = idx[inside & (prev > hi_g)]
            else:
                hits = idx[inside & (prev < lo_g)]
            if not len(hits):
                continue
            k = np.searchsorted(hits, self.t_exc_end[grp] + 1, side="left")
            ok = k < len(hits)
            got = grp[ok]
            self.t_rev[got] = hits[k[ok]]
            self.t_state[got] = REVISITED

    # ---- trades ------------------------------------------------------------------------------

    def _heaviest(self, gid: int) -> int:
        marks = self.geo_marks[gid]
        return marks[0] if marks else (self.geo_lo[gid] + self.geo_hi[gid]) // 2

    def place_stop_target(self, long: bool, stop_gid: int, tgt_gid: int) -> tuple[int | None, int | None]:
        mode = self.stop_target
        if mode == "edges":
            return None, None
        s_lo, s_hi = self.geo_lo[stop_gid], self.geo_hi[stop_gid]
        t_lo, t_hi = self.geo_lo[tgt_gid], self.geo_hi[tgt_gid]
        if mode == "hvn":
            s, t = self._heaviest(stop_gid), self._heaviest(tgt_gid)
            return (s - 1, t - 1) if long else (s + 1, t + 1)
        if mode == "near":
            return (s_hi - 1, t_lo + 1) if long else (s_lo + 1, t_hi - 1)
        return (s_lo - 1, t_hi + 1) if long else (s_hi + 1, t_lo - 1)

    def revisits_today(self, s0: int, s1: int) -> np.ndarray:
        return (self.t_rev >= s0) & (self.t_rev < s1)

    def ladder_untested(self, book_tids: np.ndarray, k: int, rev: int) -> np.ndarray:
        """Bool per book member: still untested (no revisit before rev) at its own threshold.

        In first-revisit mode the member must also have broken before rev.
        """
        t = book_tids[:, k]
        live = self.t_rev[t] >= rev
        if self.revisit == "first":
            live &= (self.t_state[t] != UNTOUCHED) & (self.t_exc_end[t] < rev)
        return live

    def is_long(self, t: int) -> bool:
        down = self.t_exc[t] == DOWN
        return bool(down) if self.revisit == "reclaim" else not bool(down)

    def trades_today(self, si: int) -> None:
        name = self.sessions[si].name
        s0, s1 = self.tape.segments[-1][1], self.tape.segments[-1][2]
        today = self.revisits_today(s0, s1)
        if not today.any():
            return
        geo_lo = np.asarray(self.geo_lo, dtype=np.int64)
        geo_hi = np.asarray(self.geo_hi, dtype=np.int64)
        geo_fe = np.asarray(self.geo_fe, dtype=np.int64)
        geo_si = np.asarray(self.geo_si, dtype=np.int64)
        chain = self.tape.chain()
        for (lb, f), book in self.books.items():
            if not book.gid:
                continue
            tids = np.asarray(book.tid, dtype=np.int64)
            hit_j, hit_k = np.nonzero(today[tids])
            if not len(hit_j):
                continue
            gids = np.asarray(book.gid, dtype=np.int64)
            lo, hi, fe, osi = geo_lo[gids], geo_hi[gids], geo_fe[gids], geo_si[gids]
            order = np.lexsort((osi, hi, lo))
            pos_of = np.empty(len(order), dtype=np.int64)
            pos_of[order] = np.arange(len(order))
            for j, k in zip(hit_j.tolist(), hit_k.tolist()):
                gid = int(gids[j])
                marks = self.geo_marks[gid]
                if len(marks) < 2:
                    continue
                t = int(tids[j, k])
                rev = int(self.t_rev[t])
                live = (fe <= rev) & self.ladder_untested(tids, k, rev)
                long = self.is_long(t)
                self.legs_attempted += 2
                if self.neighbors == "sorted":
                    pair = self._sorted_neighbors(live, order, pos_of, j, lo, hi, osi, long)
                    choices = [(None, *pair)] if pair else []
                else:
                    live[j] = False
                    choices = []
                    for leg, mk in enumerate(marks[:2], start=1):
                        pair = self._price_neighbors(live, lo, hi, osi, mk, long)
                        if pair:
                            choices.append((leg, *pair))
                origin = self.sessions[int(osi[j])].name
                brk_si = int(self.t_break_si[t])
                for only_leg, stop_j, tgt_j in choices:
                    stop_tick, target_tick = self.place_stop_target(
                        long, int(gids[stop_j]), int(gids[tgt_j])
                    )
                    legs = legs_from_stop_target(
                        chain.p,
                        stop_row=SimpleNamespace(lo=int(lo[stop_j]), hi=int(hi[stop_j])),
                        tgt_row=SimpleNamespace(lo=int(lo[tgt_j]), hi=int(hi[tgt_j])),
                        lo=int(lo[j]),
                        hi=int(hi[j]),
                        business_done=book.done[j],
                        place_i=book.place[j],
                        marks=marks,
                        floor_pct=f,
                        rev=rev,
                        side="buy" if long else "sell",
                        excursion="down" if self.t_exc[t] == DOWN else "up",
                        label_session=name,
                        origin_session=origin,
                        trade_session=name,
                        stitched=origin != name,
                        break_floor_pct=self.break_pcts[k],
                        break_session=self.sessions[brk_si].name,
                        carry_age=si - brk_si,
                        stop_tick=stop_tick,
                        target_tick=target_tick,
                        only_leg=only_leg,
                    )
                    self.legs_placed += len(legs)
                    self._ingest(legs, (lb, self.break_pcts[k]))

    @staticmethod
    def _sorted_neighbors(live, order, pos_of, j, lo, hi, osi, long) -> tuple[int, int] | None:
        live_s = live[order]
        pos = int(pos_of[j])
        while (
            pos > 0
            and lo[order[pos - 1]] == lo[j]
            and hi[order[pos - 1]] == hi[j]
            and osi[order[pos - 1]] == osi[j]
            and live_s[pos - 1]
        ):
            pos -= 1
        below = np.flatnonzero(live_s[:pos])
        above = np.flatnonzero(live_s[pos + 1 :])
        if not len(below) or not len(above):
            return None
        dn_j = int(order[below[-1]])
        up_j = int(order[pos + 1 + above[0]])
        return (dn_j, up_j) if long else (up_j, dn_j)

    @staticmethod
    def _price_neighbors(live, lo, hi, osi, mk: int, long: bool) -> tuple[int, int] | None:
        """(stop member, target member) for one leg entered at mark mk; None if either side is empty."""
        if long:
            tgt = np.flatnonzero(live & (lo >= mk))
            stp = np.flatnonzero(live & (hi < mk))
            if not len(tgt) or not len(stp):
                return None
            t = tgt[np.lexsort((osi[tgt], hi[tgt], lo[tgt]))[0]]
            s = stp[np.lexsort((osi[stp], -lo[stp], -hi[stp]))[0]]
        else:
            tgt = np.flatnonzero(live & (hi <= mk))
            stp = np.flatnonzero(live & (lo > mk))
            if not len(tgt) or not len(stp):
                return None
            t = tgt[np.lexsort((osi[tgt], -lo[tgt], -hi[tgt]))[0]]
            s = stp[np.lexsort((osi[stp], hi[stp], lo[stp]))[0]]
        return int(s), int(t)

    def _ingest(self, legs: list[TradeResult], key: tuple[int, int]) -> None:
        for leg in legs:
            if leg.outcome == "open":
                self.open_q[key][open_leg_key(leg)] = OpenLeg(
                    trade=leg,
                    chain_origin=leg.origin_session,
                    chain_origin_dir=str(self.sessions[0].parent / leg.origin_session),
                    hold_session=leg.trade_session,
                    last_i=leg.exit_i,
                )
            else:
                self.results[key].append(leg)

    def _continue_open(self, name: str) -> None:
        for key, q in self.open_q.items():
            still: dict[tuple, OpenLeg] = {}
            for ol in q.values():
                if name <= ol.hold_session:
                    still[ol.key()] = ol
                    continue
                closed, keep = continue_open_leg(ol, self.tape)
                if closed is not None:
                    self.results[key].append(closed)
                if keep:
                    still[ol.key()] = ol
            self.open_q[key] = still

    def _flush_open(self) -> None:
        for key, q in self.open_q.items():
            self.results[key].extend(ol.trade for ol in q.values())
            q.clear()

    # ---- driver ------------------------------------------------------------------------------

    def run(self) -> dict[tuple[int, int], list[TradeResult]]:
        n = len(self.sessions)
        write_sweep_progress(phase="sessions", session_total=n, extra={"engine": "zone_book"})
        for si, sdir in enumerate(self.sessions):
            if si and (session_date(sdir) - session_date(self.sessions[si - 1])).days > MAX_GAP_DAYS:
                self._flush_open()
                self.reset()
            self.tape.append(sdir)
            if self.roll_adjust:
                self.adjust_last_session(sdir)
            self._continue_open(sdir.name)
            new_tids = self.register_session(si, sdir)
            self.advance(si, new_tids)
            self.trades_today(si)
            nleg = sum(len(v) for v in self.results.values())
            live = int((self.t_state != REVISITED).sum())
            write_sweep_progress(
                phase="sessions",
                session_i=si + 1,
                session_total=n,
                session_name=sdir.name,
                pending=live,
                legs_total=nleg,
                extra={"engine": "zone_book"},
            )
            print(
                f"  [{si + 1}/{n}] {sdir.name} live_tracks={live} "
                f"broken={int((self.t_state == BROKEN).sum())} legs_total={nleg}",
                flush=True,
            )
        self._flush_open()
        return self.results


def run_zone_book(
    sessions_root: Path,
    floors: list[int],
    break_pcts: list[int],
    lookbacks: list[int],
    sessions: list[Path] | None = None,
) -> dict[tuple[int, int], list[TradeResult]]:
    if sessions is None:
        sessions = list_session_dirs(sessions_root)
    return ZoneBook(sessions, floors, break_pcts, lookbacks).run()


class ReferenceZoneBook(ZoneBook):
    """Same rules recomputed from scratch on the full tape every session (slow; for parity)."""

    def advance(self, si: int, new_tids: list[int]) -> None:
        from backtest_revisit import first_valid_revisits_from_excursions, first_volume_excursions_multi

        p, sz = self.tape.p, self.tape.sz
        end = len(p)
        idx_of = {name: i for i, (name, _a, _b) in enumerate(self.tape.segments)}
        for t in range(len(self.t_gid)):
            gid = int(self.t_gid[t])
            lo, hi, fe, T = self.geo_lo[gid], self.geo_hi[gid], self.geo_fe[gid], int(self.t_T[t])
            excs = first_volume_excursions_multi(p, sz, lo, hi, fe, [T])
            self.t_state[t], self.t_rev[t], self.t_break_si[t] = UNTOUCHED, NO_REVISIT, -1
            if T not in excs:
                continue
            exc, exc_end = excs[T]
            self.t_state[t] = BROKEN
            self.t_exc[t] = DOWN if exc == "down" else UP
            self.t_exc_end[t] = exc_end
            self.t_break_si[t] = idx_of[session_at_index(self.tape.segments, exc_end)]
            if self.revisit == "first":
                seg = p[exc_end + 1 : end]
                inside = np.flatnonzero((seg >= lo) & (seg <= hi))
                if len(inside):
                    self.t_state[t], self.t_rev[t] = REVISITED, exc_end + 1 + int(inside[0])
                continue
            hit = first_valid_revisits_from_excursions(p, lo, hi, fe, end, excs).get(T)
            if hit is not None:
                self.t_state[t], self.t_rev[t] = REVISITED, hit[0]

    def ladder_untested(self, book_tids: np.ndarray, k: int, rev: int) -> np.ndarray:
        from backtest_revisit import first_volume_excursions_multi, zone_still_untested_at

        out = np.zeros(len(book_tids), dtype=bool)
        for j, t in enumerate(book_tids[:, k].tolist()):
            gid = int(self.t_gid[t])
            if self.revisit == "first":
                lo, hi, T = self.geo_lo[gid], self.geo_hi[gid], int(self.t_T[t])
                excs = first_volume_excursions_multi(self.tape.p, self.tape.sz, lo, hi, self.geo_fe[gid], [T], end_i=rev)
                if T not in excs:
                    continue
                seg = self.tape.p[excs[T][1] + 1 : rev]
                out[j] = not ((seg >= lo) & (seg <= hi)).any()
                continue
            out[j] = zone_still_untested_at(
                self.tape.p,
                self.tape.sz,
                self.geo_lo[gid],
                self.geo_hi[gid],
                self.geo_fe[gid],
                rev,
                int(self.t_T[t]),
            )
        return out
