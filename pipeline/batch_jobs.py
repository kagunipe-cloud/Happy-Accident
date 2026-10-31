"""Select Databento batch jobs from jobs.json (prefer full-chain ALL_SYMBOLS)."""

from __future__ import annotations

from pipeline.config import PRODUCTS, es_option_parent_symbols

OPTION_BATCH_SCHEMAS = ("definition", "statistics", "trades")

_FUT_PARENTS = frozenset(cfg.fut_parent for cfg in PRODUCTS.values())
_ES_OPTION_PARENTS = frozenset(es_option_parent_symbols())


def is_futures_job(job: dict) -> bool:
    sym = str(job.get("symbols", ""))
    return sym in _FUT_PARENTS or sym.endswith(".FUT")


def _symbols_field(job: dict) -> str | list[str]:
    sym = job.get("symbols")
    if isinstance(sym, list):
        return sym
    return str(sym)


def is_full_chain_job(job: dict) -> bool:
    """Job includes full ES options ladder (not ES.OPT-only)."""
    sym = _symbols_field(job)
    if sym == "ALL_SYMBOLS":
        return True
    if isinstance(sym, list):
        return _ES_OPTION_PARENTS.issubset(set(sym))
    return False


def is_es_options_batch_job(job: dict) -> bool:
    """Options-only batch (no ES.FUT parent, not ALL_SYMBOLS)."""
    if is_futures_job(job):
        return False
    sym = _symbols_field(job)
    if sym == "ALL_SYMBOLS":
        return False
    if isinstance(sym, list):
        return bool(sym) and all(str(s).endswith(".OPT") for s in sym)
    return str(sym).endswith(".OPT")


def prefer_job(manifest: list[dict], schema: str) -> dict | None:
    matches = [j for j in manifest if j.get("schema") == schema]
    if schema in OPTION_BATCH_SCHEMAS:
        matches = [j for j in matches if not is_futures_job(j)]
    elif schema == "ohlcv-1d":
        matches = [j for j in matches if is_futures_job(j)] or matches
    if not matches:
        return None
    return sorted(matches, key=lambda j: (0 if is_full_chain_job(j) else 1, j.get("id", "")))[0]


def job_id(manifest: list[dict], schema: str) -> str | None:
    job = prefer_job(manifest, schema)
    return job["id"] if job else None


def merge_manifest(existing: list[dict], submitted: list[dict]) -> list[dict]:
    """Replace jobs for schemas re-submitted; keep e.g. ohlcv-1d from prior manifest."""
    replaced = {j.get("schema") for j in submitted}
    kept = [j for j in existing if j.get("schema") not in replaced]
    return kept + submitted
