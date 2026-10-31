"""Validate Databento batch DBN files against pipeline field requirements.

The indicator needs four GLBX schemas (see ``pipeline.order_batch``):

- **definition** — ``instrument_id``, ``group``, ``expiration``, ``strike_price``,
  ``instrument_class`` (CME ES/EW/EZ option roots via ``option_definition_groups``).
- **statistics** — ``stat_type`` **3** (settlement → σ_ref) and **9** (open interest → ΔOI);
  ``quantity`` (OI), ``price`` (settle); ``ts_ref`` and/or ``ts_event`` for trade-date match.
- **trades** — ``ts_event``, ``price``, ``size`` (Globex session filter on ``ts_event``).
- **ohlcv-1d** — ES.FUT daily bar for **F** in batch ingest (``close``).

Run after downloads, before a long ``ingest_batch --indicator``:

    python -m pipeline.validate_batch --root ES

Exit code 0 = no critical failures (warnings may still print).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

import databento as db
import pandas as pd

from pipeline.batch_indicator import (
    _index_dbn_files,
    _read_dbn,
    load_instruments_for_session,
    statistics_oi,
)
from pipeline.batch_jobs import is_es_options_batch_job, is_full_chain_job, job_id as batch_job_id
from pipeline.config import PRODUCTS, option_definition_groups
from pipeline.databento_io import STAT_OPEN_INTEREST, STAT_SETTLEMENT
from pipeline.env import load_project_env

load_project_env()

ROOT_DIR = Path(__file__).resolve().parents[1]
RAW_DIR = ROOT_DIR / "data" / "raw" / "databento"
MANIFEST = RAW_DIR / "jobs.json"
_FILENAME_DAY = re.compile(r"glbx-mdp3-(\d{8})\.")

# Columns the batch ingest path actually reads (not every Databento optional field).
REQUIRED_COLUMNS: dict[str, tuple[str, ...]] = {
    "definition": (
        "ts_event",
        "instrument_id",
        "group",
        "expiration",
        "strike_price",
        "instrument_class",
    ),
    "statistics": (
        "ts_event",
        "instrument_id",
        "stat_type",
        "ts_ref",
        "price",
        "quantity",
    ),
    "trades": ("ts_event", "instrument_id", "price", "size"),
    "ohlcv-1d": ("ts_event", "open", "high", "low", "close", "volume"),
}

EXPECTED_JOBS = ("definition", "statistics", "trades", "ohlcv-1d")

# Representative calendar samples across ES history (weekday-ish targets).
SAMPLE_TARGETS = (
    date(2010, 7, 2),
    date(2012, 6, 15),
    date(2015, 3, 20),
    date(2017, 1, 13),
    date(2020, 6, 19),
    date(2024, 7, 2),
)


@dataclass
class Issue:
    level: str  # FAIL | WARN | OK
    message: str


@dataclass
class Report:
    issues: list[Issue] = field(default_factory=list)

    def fail(self, msg: str) -> None:
        self.issues.append(Issue("FAIL", msg))

    def warn(self, msg: str) -> None:
        self.issues.append(Issue("WARN", msg))

    def ok(self, msg: str) -> None:
        self.issues.append(Issue("OK", msg))

    @property
    def failed(self) -> bool:
        return any(i.level == "FAIL" for i in self.issues)


def _job_id(manifest: list[dict], schema: str) -> str | None:
    return batch_job_id(manifest, schema)


def _check_job_coverage(report: Report, manifest: list[dict]) -> None:
    for schema in ("definition", "statistics", "trades"):
        job = next((j for j in manifest if j.get("schema") == schema), None)
        if not job:
            continue
        sym = job.get("symbols", "?")
        if is_full_chain_job(job):
            label = "24×.OPT parents" if isinstance(sym, list) else str(sym)
            report.ok(f"jobs.json {schema}: {label} (full ES options chain)")
        elif is_es_options_batch_job(job):
            report.warn(f"jobs.json {schema}: partial OPT parent list {sym!r}")
        else:
            report.fail(
                f"jobs.json {schema}: symbols={sym!r} — not full ES options chain. "
                "Re-order with:\n"
                "  python -m pipeline.order_batch --root ES --full --coverage options --quote"
            )


def _job_root(schema: str, jid: str) -> Path:
    return RAW_DIR / schema / jid


def _nearest_file_index(index: dict[date, Path], target: date, *, window: int = 5) -> tuple[date, Path] | None:
    for delta in range(window + 1):
        for sign in (-1, 1) if delta else (1,):
            d = target + timedelta(days=sign * delta) if delta else target
            if d in index:
                return d, index[d]
    return None


def _ensure_ts_event_column(df: pd.DataFrame) -> pd.DataFrame:
    if "ts_event" not in df.columns and df.index.name == "ts_event":
        return df.reset_index()
    return df


def _check_columns(report: Report, schema: str, df: pd.DataFrame, label: str) -> None:
    missing = [c for c in REQUIRED_COLUMNS[schema] if c not in df.columns]
    if missing:
        report.fail(f"{label}: missing columns {missing}")
    else:
        report.ok(f"{label}: required columns present")


def _audit_statistics_file(
    report: Report,
    path: Path,
    trade_date: date,
    *,
    inst_ids: set[int] | None,
) -> None:
    label = f"statistics {path.name} (trade_date {trade_date})"
    df = _ensure_ts_event_column(_read_dbn(path))
    if df.empty:
        report.warn(f"{label}: empty file")
        return
    _check_columns(report, "statistics", df, label)

    for st, name in ((STAT_SETTLEMENT, "settlement"), (STAT_OPEN_INTEREST, "open_interest")):
        sub = df[df["stat_type"] == st]
        if sub.empty:
            report.fail(f"{label}: no stat_type={st} ({name}) rows")
            continue
        report.ok(f"{label}: stat_type={st} rows={len(sub):,}")

    oi = df[df["stat_type"] == STAT_OPEN_INTEREST]
    if not oi.empty and inst_ids:
        oi = oi[oi["instrument_id"].isin(inst_ids)]
    if oi.empty:
        return

    null_ref = float(oi["ts_ref"].isna().mean())
    if null_ref >= 0.99:
        report.warn(
            f"{label}: OI ts_ref is ~all NaT ({null_ref:.0%} null). "
            "Pipeline uses ts_event session match (pre-~2017 GLBX behavior)."
        )
    elif null_ref > 0.05:
        report.warn(f"{label}: OI ts_ref partially null ({null_ref:.0%})")
    else:
        report.ok(f"{label}: OI ts_ref populated ({null_ref:.0%} null)")

    settle = df[(df["stat_type"] == STAT_SETTLEMENT)]
    if not settle.empty:
        s_null = float(settle["ts_ref"].isna().mean())
        if s_null > 0.01:
            report.warn(f"{label}: settlement ts_ref null rate {s_null:.0%}")


def _audit_definition_for_session(
    report: Report,
    def_index: dict[date, Path],
    trade_date: date,
    cfg,
) -> set[int]:
    inst = load_instruments_for_session(def_index, trade_date, cfg)
    allowed = option_definition_groups(cfg)
    if inst.empty:
        report.fail(f"definition session {trade_date}: zero instruments after group filter {sorted(allowed)}")
        return set()

    paths = [
        def_index[d]
        for d in sorted(def_index)
        if abs((d - trade_date).days) <= 3
    ][:1]
    if paths:
        raw = _ensure_ts_event_column(_read_dbn(paths[0]))
        _check_columns(report, "definition", raw, f"definition {paths[0].name}")
        groups = set(raw["group"].dropna().astype(str).unique()) if "group" in raw.columns else set()
        hit = groups & set(allowed)
        if not hit:
            report.fail(
                f"definition near {trade_date}: no groups in {sorted(allowed)} (saw {sorted(groups)[:12]}…)"
            )
        else:
            report.ok(f"definition session {trade_date}: inst={len(inst):,} groups={sorted(hit)}")

    return set(inst["instrument_id"].astype(int))


def _audit_trades_file(report: Report, path: Path, trade_date: date, inst_ids: set[int]) -> None:
    label = f"trades {path.name}"
    df = _ensure_ts_event_column(_read_dbn(path))
    if df.empty:
        report.warn(f"{label}: empty")
        return
    _check_columns(report, "trades", df, label)
    if inst_ids:
        n = int(df["instrument_id"].isin(inst_ids).sum())
        report.ok(f"{label}: {n:,} rows for session instruments (raw file, not session-filtered)")


def _coverage(report: Report, schema: str, index: dict[date, Path]) -> None:
    if not index:
        report.fail(f"{schema}: no glbx-mdp3-*.dbn.zst files indexed")
        return
    days = sorted(index)
    report.ok(f"{schema}: {len(days):,} daily files, {days[0]} .. {days[-1]}")


def validate(root: str, *, sample_dates: tuple[date, ...] = SAMPLE_TARGETS) -> Report:
    report = Report()
    root = root.upper()
    cfg = PRODUCTS.get(root)
    if not cfg:
        report.fail(f"Unknown root {root}")
        return report

    if not MANIFEST.exists():
        report.fail(f"Missing {MANIFEST} — run order_batch first")
        return report

    manifest = json.loads(MANIFEST.read_text())
    job_ids: dict[str, str] = {}
    for schema in EXPECTED_JOBS:
        jid = _job_id(manifest, schema)
        if not jid:
            report.fail(f"jobs.json: no job for schema {schema!r}")
            continue
        job_ids[schema] = jid
        root_path = _job_root(schema, jid)
        if not root_path.exists():
            report.fail(f"{schema}: download dir missing {root_path}")
        else:
            report.ok(f"{schema}: job {jid}")

    if report.failed:
        return report

    _check_job_coverage(report, manifest)

    indexes = {s: _index_dbn_files(_job_root(s, job_ids[s])) for s in job_ids}
    for schema in EXPECTED_JOBS:
        _coverage(report, schema, indexes[schema])

    def_index = indexes["definition"]
    stat_index = indexes["statistics"]
    trade_index = indexes["trades"]

    for target in sample_dates:
        def_hit = _nearest_file_index(def_index, target)
        stat_hit = _nearest_file_index(stat_index, target)
        trade_hit = _nearest_file_index(trade_index, target)
        if not def_hit or not stat_hit or not trade_hit:
            report.warn(f"sample {target}: missing nearby file in one of definition/statistics/trades")
            continue

        trade_date = target
        inst_ids = _audit_definition_for_session(report, def_index, trade_date, cfg)

        _, stat_path = stat_hit
        _audit_statistics_file(report, stat_path, trade_date, inst_ids=inst_ids or None)

        _, trade_path = trade_hit
        _audit_trades_file(report, trade_path, trade_date, inst_ids)

        if inst_ids:
            oi = statistics_oi(stat_index, trade_date, load_instruments_for_session(def_index, trade_date, cfg))
            if oi.empty:
                report.fail(f"smoke {trade_date}: statistics_oi returned 0 rows (ingest would zero legs)")
            else:
                report.ok(f"smoke {trade_date}: statistics_oi instruments={len(oi):,}")

        if target.year >= 2016 and inst_ids:
            inst_full = load_instruments_for_session(def_index, trade_date, cfg)
            ts = pd.Timestamp(trade_date, tz="UTC")
            dte = (inst_full["expiry"] - ts).dt.days
            near = int((dte <= 14).sum())
            if near == 0:
                report.fail(
                    f"near-term coverage {trade_date}: 0 contracts with DTE<=14 — "
                    "symptom of ES.OPT-only batch (no weeklies / most rolls & volume missing)"
                )
            else:
                report.ok(
                    f"near-term coverage {trade_date}: {near:,} contracts DTE<=14, "
                    f"{inst_full['expiry'].nunique()} expiries"
                )

    # ohlcv spot check (last file)
    ohlcv_index = indexes["ohlcv-1d"]
    if ohlcv_index:
        _, op = _nearest_file_index(ohlcv_index, sample_dates[-1]) or (None, None)
        if op:
            odf = _ensure_ts_event_column(_read_dbn(op))
            _check_columns(report, "ohlcv-1d", odf, f"ohlcv-1d {op.name}")

    return report


def _print_report(report: Report) -> None:
    for issue in report.issues:
        prefix = {"FAIL": "ERROR", "WARN": "warn", "OK": "ok"}[issue.level]
        print(f"  [{prefix}] {issue.message}")
    print()
    if report.failed:
        print("Validation FAILED — fix downloads or pipeline expectations before full ingest.")
    else:
        n_warn = sum(1 for i in report.issues if i.level == "WARN")
        print(f"Validation passed ({n_warn} warning(s)). Safe to run ingest_batch --indicator.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate Databento batch files for indicator ingest")
    parser.add_argument("--root", default="ES", help="Product root (default ES)")
    args = parser.parse_args()

    print(f"Validating batch downloads for {args.root.upper()} under {RAW_DIR}\n")
    report = validate(args.root)
    _print_report(report)
    return 1 if report.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
