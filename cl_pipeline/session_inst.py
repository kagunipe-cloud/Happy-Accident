"""Detect session volume leader from an all-outrights or continuous MBO source."""
from __future__ import annotations

import collections
import datetime
import glob
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import flowcount
from batch_io import mbo_path

NS = 1_000_000_000
OUTRIGHT = re.compile(r"^CL[FGHJKMNQUVXZ]\d$")
_DEF_CACHE: dict[str, dict[int, tuple[str, str]]] = {}


def _ns_of(d: datetime.date, hh: int) -> int:
    return int(datetime.datetime(d.year, d.month, d.day, hh, tzinfo=datetime.timezone.utc).timestamp()) * NS


def _session_ns(trade_date: datetime.date) -> tuple[int, int]:
    """CME CL trade date: 17:00 Chicago on the prior day through 16:00 Chicago (follows DST)."""
    from zoneinfo import ZoneInfo

    ct = ZoneInfo("America/Chicago")
    prev = trade_date - datetime.timedelta(days=1)
    t0 = datetime.datetime(prev.year, prev.month, prev.day, 17, tzinfo=ct)
    t1 = datetime.datetime(trade_date.year, trade_date.month, trade_date.day, 16, tzinfo=ct)
    return int(t0.timestamp()) * NS, int(t1.timestamp()) * NS


def definition_dir(source: str) -> str | None:
    if os.path.isdir(source):
        batch = os.path.dirname(os.path.dirname(source))
        hits = sorted(glob.glob(os.path.join(batch, "definition", "*", "*.dbn.zst")))
        return hits[0] if hits else None
    return None


def load_definitions(path: str) -> dict[int, tuple[str, str]]:
    if path in _DEF_CACHE:
        return _DEF_CACHE[path]
    import databento as db

    out: dict[int, tuple[str, str]] = {}
    for rec in db.DBNStore.from_file(path):
        sym = getattr(rec, "raw_symbol", "") or ""
        cls = str(getattr(rec, "instrument_class", "") or "")
        out[int(rec.instrument_id)] = (sym, cls)
    _DEF_CACHE[path] = out
    return out


def is_outright(inst: int, defs: dict[int, tuple[str, str]] | None) -> bool:
    if not defs:
        return True
    sym, cls = defs.get(inst, ("", ""))
    if cls and cls not in ("F", "FUTURE", "Future", "InstrumentClass.FUTURE"):
        return False
    return bool(OUTRIGHT.match(sym))


def session_volume(
    source: str,
    trade_date: datetime.date,
    *,
    outright_only: bool = True,
    max_trades: int | None = None,
) -> collections.Counter:
    """Contract volume in the CME session window (17:00 → 16:00 Chicago)."""
    prev = trade_date - datetime.timedelta(days=1)
    t0, t1 = _session_ns(trade_date)
    defs = load_definitions(definition_dir(source)) if outright_only and definition_dir(source) else None
    seen: collections.Counter = collections.Counter()
    n = 0
    for day in (prev.strftime("%Y%m%d"), trade_date.strftime("%Y%m%d")):
        path = mbo_path(source, day)
        if not path:
            continue
        for ts, inst, action, side, oid, px, sz in flowcount.records(path):
            if action != "T" or px is None or not (t0 <= ts < t1):
                continue
            if outright_only and not is_outright(inst, defs):
                continue
            seen[inst] += sz
            n += 1
            if max_trades and n >= max_trades:
                return seen
    return seen


def detect_session_inst(
    source: str,
    trade_date: datetime.date,
    *,
    outright_only: bool = True,
) -> tuple[int, float]:
    """Return (instrument_id, share of filtered session volume)."""
    seen = session_volume(source, trade_date, outright_only=outright_only)
    if not seen:
        raise SystemExit(f"{trade_date}: no outright volume in session window")
    inst, vol = seen.most_common(1)[0]
    total = sum(seen.values())
    return inst, vol / total if total else 0.0


def describe_inst(inst: int, source: str) -> str:
    dpath = definition_dir(source)
    if not dpath:
        return str(inst)
    sym, _ = load_definitions(dpath).get(inst, (str(inst), ""))
    return sym or str(inst)
