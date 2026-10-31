"""Ingest completed Databento batch DBN files into data/{ROOT}/."""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

import databento as db
import pandas as pd

from pipeline.batch_indicator import build_daily_rows, load_futures_close_series
from pipeline.batch_jobs import job_id as _batch_job_id
from pipeline.config import PRICE_SCALE, PRODUCTS
from pipeline.env import load_project_env
from pipeline.session import ts_to_trade_date

load_project_env()

ROOT_DIR = Path(__file__).resolve().parents[1]
RAW_DIR = ROOT_DIR / "data" / "raw" / "databento"
MANIFEST = RAW_DIR / "jobs.json"

LEG_COLS = [
    "C_add",
    "C_remove",
    "P_add",
    "P_remove",
    "W_call_add",
    "W_call_remove",
    "W_put_add",
    "W_put_remove",
]


def _find_dbn(job_id: str, schema: str) -> list[Path]:
    base = RAW_DIR / schema / job_id
    if not base.exists():
        return []
    return sorted(base.rglob("*.dbn.zst")) + sorted(base.rglob("*.dbn"))


def _job_id(manifest: list[dict], schema: str) -> str | None:
    return _batch_job_id(manifest, schema)


def _read_dbn(paths: list[Path]) -> pd.DataFrame:
    frames: list[pd.DataFrame] = []
    for p in paths:
        store = db.DBNStore.from_file(p)
        df = store.to_df()
        if df.empty:
            continue
        # Databento puts ts_event in the index for many schemas.
        if "ts_event" not in df.columns and df.index.name == "ts_event":
            df = df.reset_index()
        frames.append(df)
    if not frames:
        return pd.DataFrame()
    return pd.concat(frames, ignore_index=True)


def ingest_ohlcv(root: str, manifest: list[dict]) -> Path:
    """ohlcv-1d ES.FUT batch -> data/{ROOT}/underlying.csv (+ stub daily.csv for dashboard)."""
    jid = _job_id(manifest, "ohlcv-1d")
    if not jid:
        raise RuntimeError("No ohlcv-1d job in jobs.json")

    paths = _find_dbn(jid, "ohlcv-1d")
    if not paths:
        raise RuntimeError(
            f"No DBN files under {RAW_DIR / 'ohlcv-1d' / jid}. "
            "Run: python -m pipeline.order_batch --root ES --full --download"
        )

    raw = _read_dbn(paths)
    if raw.empty:
        raise RuntimeError("ohlcv-1d DBN files are empty")

    cfg = PRODUCTS[root.upper()]
    root_prefix = cfg.fut_parent.split(".")[0]
    if "symbol" in raw.columns:
        sym = raw["symbol"].astype(str)
        raw = raw[sym.str.match(rf"^{root_prefix}[A-Z]\d+$", na=False)]
    if raw.empty:
        raise RuntimeError(f"No outright {root_prefix} futures in ohlcv-1d batch")

    raw["ts"] = pd.to_datetime(raw["ts_event"], utc=True)
    raw["trade_date"] = raw["ts"].map(ts_to_trade_date)
    # DBNStore.to_df() already applies pretty_px; do not multiply by PRICE_SCALE again.
    for col in ("open", "high", "low", "close"):
        raw[col] = raw[col].astype(float)
    raw["volume"] = raw.get("volume", 0).astype(float)

    # Key on CME trade date (DECISIONS.md); Mon–Fri only (drop UTC-midnight Sunday stubs).
    daily = (
        raw.sort_values("volume", ascending=False)
        .groupby("trade_date", as_index=False)
        .first()[["trade_date", "open", "high", "low", "close", "volume"]]
    )
    daily = daily[daily["trade_date"].map(lambda d: d.weekday() < 5)]
    daily = daily.rename(columns={"trade_date": "date"})
    daily["date"] = pd.to_datetime(daily["date"])
    daily = daily.sort_values("date").reset_index(drop=True)

    sym_dir = ROOT_DIR / "data" / root.upper()
    sym_dir.mkdir(parents=True, exist_ok=True)
    ul_path = sym_dir / "underlying.csv"
    daily.to_csv(ul_path, index=False)

    # Dashboard requires daily.csv — stub legs until trades/statistics ingest.
    stub = daily[["date"]].copy()
    for col in LEG_COLS:
        stub[col] = 0.0
    stub_path = sym_dir / "daily.csv"
    stub.to_csv(stub_path, index=False)

    print(f"wrote {ul_path} ({len(daily):,} rows)")
    print(f"wrote {stub_path} (zero legs — placeholder until trades/statistics)")
    return ul_path


def ingest_definitions(root: str, manifest: list[dict], *, max_files: int | None = None) -> Path:
    """definition ES.OPT batch -> cached parquet for later trades/statistics joins."""
    cfg = PRODUCTS[root.upper()]
    jid = _job_id(manifest, "definition")
    if not jid:
        raise RuntimeError("No definition job in jobs.json")

    paths = _find_dbn(jid, "definition")
    if not paths:
        raise RuntimeError(
            f"No DBN files under {RAW_DIR / 'definition' / jid}. "
            "Run: python -m pipeline.order_batch --root ES --full --download"
        )

    if max_files:
        paths = paths[:max_files]

    print(f"reading {len(paths)} definition file(s)...")
    frames: list[pd.DataFrame] = []
    for i, p in enumerate(paths):
        store = db.DBNStore.from_file(p)
        df = store.to_df()
        if df.empty:
            continue
        if "group" in df.columns:
            from pipeline.config import option_definition_groups

            df = df[df["group"].isin(option_definition_groups(cfg))]
        if "instrument_class" in df.columns:
            df = df[df["instrument_class"].isin(["C", "P", "K", "J"])]
        keep = [c for c in ("ts_event", "instrument_id", "expiration", "strike_price", "instrument_class", "raw_symbol") if c in df.columns]
        if keep:
            frames.append(df[keep])
        if (i + 1) % 200 == 0:
            print(f"  {i + 1}/{len(paths)} files...")

    if not frames:
        raise RuntimeError("No EW option definitions found in batch files")

    out = pd.concat(frames, ignore_index=True)
    out["expiry"] = pd.to_datetime(out["expiration"], utc=True)
    out["strike"] = out["strike_price"].astype(float)
    if out["strike"].abs().max() > 50_000:
        out["strike"] = out["strike"] * PRICE_SCALE
    out["session_date"] = pd.to_datetime(out["ts_event"], utc=True).dt.date

    sym_dir = ROOT_DIR / "data" / root.upper()
    sym_dir.mkdir(parents=True, exist_ok=True)
    cache_path = sym_dir / "definitions_cache.parquet"
    out.to_parquet(cache_path, index=False)
    print(f"wrote {cache_path} ({len(out):,} rows from {len(paths)} files)")
    return cache_path


def ingest_indicator(
    root: str,
    manifest: list[dict],
    *,
    start: date,
    end: date,
    epsilon: float = 0.0,
    opex_adjust: str | None = None,
    resume: bool = False,
) -> Path:
    """trades + statistics batch -> data/{ROOT}/daily.csv (Globex trade dates)."""
    stat_jid = _job_id(manifest, "statistics")
    trade_jid = _job_id(manifest, "trades")
    def_jid = _job_id(manifest, "definition")
    if not all((stat_jid, trade_jid, def_jid)):
        raise RuntimeError("jobs.json must include definition, statistics, and trades")

    stat_root = RAW_DIR / "statistics" / stat_jid
    trade_root = RAW_DIR / "trades" / trade_jid
    def_root = RAW_DIR / "definition" / def_jid
    for label, p in (("statistics", stat_root), ("trades", trade_root), ("definition", def_root)):
        if not list(p.rglob("*.dbn.zst")):
            raise RuntimeError(f"No {label} DBN files under {p}")

    ul_path = ROOT_DIR / "data" / root.upper() / "underlying.csv"
    if not ul_path.exists():
        raise RuntimeError(
            f"Missing {ul_path} — run: python -m pipeline.ingest_batch --root {root} --ohlcv"
        )

    closes = load_futures_close_series(ROOT_DIR / "data", root)
    sym_dir = ROOT_DIR / "data" / root.upper()
    sym_dir.mkdir(parents=True, exist_ok=True)
    checkpoint_path = sym_dir / "daily_ingest_checkpoint.csv"
    print(
        f"indicator ingest {start} .. {end} "
        f"(F from underlying.csv close; {len(closes):,} session days on file)"
        f"{' resume' if resume else ''}",
        flush=True,
    )
    daily = build_daily_rows(
        root,
        def_root=def_root,
        stat_root=stat_root,
        trade_root=trade_root,
        start=start,
        end=end,
        underlying_closes=closes,
        epsilon=epsilon,
        opex_adjust=opex_adjust,
        checkpoint_path=checkpoint_path,
        resume=resume,
    )
    out_path = sym_dir / "daily.csv"
    daily.to_csv(out_path, index=False)
    if checkpoint_path.exists():
        checkpoint_path.unlink()
    print(f"wrote {out_path} ({len(daily):,} rows)")
    return out_path


def _parse_ingest_date(s: str) -> date:
    return date.fromisoformat(s[:10])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ingest downloaded Databento batch DBN files")
    parser.add_argument("--root", required=True, choices=sorted(PRODUCTS.keys()))
    parser.add_argument("--ohlcv", action="store_true", help="Ingest ohlcv-1d -> underlying.csv")
    parser.add_argument("--definitions", action="store_true", help="Ingest definition -> parquet cache")
    parser.add_argument(
        "--definitions-max-files",
        type=int,
        default=None,
        help="Limit definition files (for quick test)",
    )
    parser.add_argument("--all-ready", action="store_true", help="Ingest ohlcv + definitions")
    parser.add_argument(
        "--indicator",
        action="store_true",
        help="Ingest trades+statistics batch -> daily.csv (needs underlying.csv)",
    )
    parser.add_argument("--start", help="Indicator start trade date YYYY-MM-DD (inclusive)")
    parser.add_argument("--end", help="Indicator end trade date YYYY-MM-DD (inclusive)")
    parser.add_argument("--epsilon", type=float, default=0.0, help="Rich-trade edge floor")
    parser.add_argument(
        "--opex-adjust",
        default=None,
        choices=[
            "side_total_mean_prop",
            "side_total_mean_uniform",
            "side_total_median_prop",
            "contract_side_pooled_mean",
            "contract_side_pooled_median",
            "net_total_mean_uniform",
        ],
        help="Legacy: subtract mean OPEX ΔOI on 3rd Fri (default: strip expiring series only)",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Continue from data/{ROOT}/daily_ingest_checkpoint.csv if present",
    )
    parser.add_argument(
        "--no-opex-adjust",
        action="store_true",
        help="Disable legacy OPEX Friday ΔOI subtraction (expiring strip still applies)",
    )
    args = parser.parse_args(argv)

    if not any((args.ohlcv, args.definitions, args.all_ready, args.indicator)):
        parser.error("Pick --ohlcv, --definitions, --indicator, or --all-ready")

    if not MANIFEST.exists():
        raise SystemExit(f"Missing {MANIFEST} — submit batch jobs first")

    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))

    if args.all_ready or args.ohlcv:
        ingest_ohlcv(args.root, manifest)
    if args.all_ready or args.definitions:
        ingest_definitions(args.root, manifest, max_files=args.definitions_max_files)

    if args.indicator:
        if not args.start or not args.end:
            ul = ROOT_DIR / "data" / args.root.upper() / "underlying.csv"
            if not ul.exists():
                parser.error("--indicator requires --start and --end (or ingest ohlcv first)")
            uld = pd.read_csv(ul, parse_dates=["date"])
            start = uld["date"].min().date()
            end = uld["date"].max().date()
            print(f"indicator range from underlying.csv: {start} .. {end}")
        else:
            start = _parse_ingest_date(args.start)
            end = _parse_ingest_date(args.end)
        if end < start:
            parser.error("--end must be on or after --start")
        opex = None if args.no_opex_adjust else args.opex_adjust
        ingest_indicator(
            args.root,
            manifest,
            start=start,
            end=end,
            epsilon=args.epsilon,
            opex_adjust=opex,
            resume=args.resume,
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
