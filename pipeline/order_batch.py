"""Quote, submit, and download Databento batch jobs for CME Phase 0.

Two ways to use Databento with this project:

1. Batch (this script) — download raw DBN/CSV files to disk.
2. Pipeline (run_daily) — stream one day at a time, write indicator CSVs directly.

Example — quote then order ES options for June 2024:

    export DATABENTO_API_KEY=...
    python -m pipeline.order_batch --root ES --start 2024-06-01 --end 2024-06-30 --quote
    python -m pipeline.order_batch --root ES --start 2024-06-01 --end 2024-06-30 --submit --wait

Example — skip batch files; compute indicator via API:

    python -m pipeline.run_daily --root ES --start 2024-06-01 --end 2024-06-30
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path
from threading import Lock

import databento as db
import requests
from requests.auth import HTTPBasicAuth

from pipeline.batch_jobs import merge_manifest
from pipeline.config import DATASET, PRODUCTS, es_option_parent_symbols, option_batch_symbols

ROOT_DIR = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT_DIR / "data" / "raw" / "databento"

# Legacy single parent (quarterlies-heavy): ES.OPT / LO.OPT only.
OPT_PARENT: dict[str, str] = {
    "ES": "ES.OPT",
    "CL": "LO.OPT",
}

OPTION_SCHEMAS = ("definition", "statistics", "trades")


def _licensed_range(client: db.Historical, schema: str = "trades") -> tuple[str, str]:
    """Start/end timestamps Databento allows for this account (from metadata)."""
    meta = client.metadata.get_dataset_range(DATASET)
    sch = meta["schema"][schema]
    return str(sch["start"]), str(sch["end"])


def _resolve_window(
    client: db.Historical,
    *,
    start: str | None,
    end: str | None,
    full: bool,
) -> tuple[str, str]:
    if full:
        lic_start, lic_end = _licensed_range(client)
        return lic_start, lic_end
    if not start or not end:
        raise RuntimeError("Provide --start and --end, or use --full")
    # Date-only --end YYYY-MM-DD is midnight UTC and often overshoots the licensed
    # cutoff (422 dataset_unavailable_range). Clamp to metadata when end looks like a date.
    if len(end) <= 10:
        _, lic_end = _licensed_range(client)
        end_day = end[:10]
        lic_day = lic_end[:10]
        if end_day >= lic_day:
            print(f"Note: clamping --end {end} -> {lic_end} (licensed cutoff)")
            end = lic_end
    return start, end


from pipeline.env import load_project_env

load_project_env()


def _client() -> db.Historical:
    key = os.environ.get("DATABENTO_API_KEY")
    if not key:
        raise RuntimeError("Set DATABENTO_API_KEY in the environment")
    return db.Historical(key)


def _symbols_for(root: str, coverage: str) -> tuple[str | list[str], str]:
    return option_batch_symbols(root, coverage)


def _get_cost_with_retry(
    client: db.Historical,
    *,
    schema: str,
    symbols: str | list[str],
    stype_in: str,
    start: str,
    end: str,
    attempts: int = 8,
) -> float:
    """Databento get_cost on full ES options history often 504s; retry per schema."""
    last_exc: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            return float(
                client.metadata.get_cost(
                    dataset=DATASET,
                    symbols=symbols,
                    schema=schema,
                    start=start,
                    end=end,
                    stype_in=stype_in,
                )
            )
        except db.BentoServerError as exc:
            last_exc = exc
            if "504" not in str(exc):
                raise
            wait = min(45, 5 * attempt)
            print(f"    {schema}: quote timeout (attempt {attempt}/{attempts}), retry in {wait}s…", flush=True)
            time.sleep(wait)
    assert last_exc is not None
    raise last_exc


def _get_cost_maybe_chunked(
    client: db.Historical,
    *,
    schema: str,
    symbols: str | list[str],
    stype_in: str,
    start: str,
    end: str,
    chunk_size: int = 6,
) -> float:
    """Quote one schema; on repeated 504 with many parents, sum smaller symbol chunks."""
    if not isinstance(symbols, list) or len(symbols) <= chunk_size:
        return _get_cost_with_retry(
            client,
            schema=schema,
            symbols=symbols,
            stype_in=stype_in,
            start=start,
            end=end,
        )
    try:
        return _get_cost_with_retry(
            client,
            schema=schema,
            symbols=symbols,
            stype_in=stype_in,
            start=start,
            end=end,
        )
    except db.BentoServerError as exc:
        if "504" not in str(exc):
            raise
        print(
            f"    {schema}: full quote timed out — quoting {len(symbols)} parents "
            f"in chunks of {chunk_size}…",
            flush=True,
        )
    total = 0.0
    chunks = [symbols[i : i + chunk_size] for i in range(0, len(symbols), chunk_size)]
    for i, batch in enumerate(chunks, start=1):
        print(f"    {schema}: chunk {i}/{len(chunks)} ({', '.join(batch[:2])}…)…", flush=True)
        total += _get_cost_with_retry(
            client,
            schema=schema,
            symbols=batch,
            stype_in=stype_in,
            start=start,
            end=end,
        )
    return total


def _schema_end(client: db.Historical, schema: str, end: str) -> str:
    """Clamp end to each schema's licensed cutoff (ohlcv vs trades differ)."""
    meta = client.metadata.get_dataset_range(DATASET)
    lic_end = str(meta["schema"][schema]["end"])
    if end > lic_end:
        return lic_end
    return end


def _format_symbols(symbols: str | list[str]) -> str:
    if isinstance(symbols, list):
        return f"{len(symbols)}×.OPT parents"
    return symbols


def _quote_jobs(
    client: db.Historical,
    *,
    start: str,
    end: str,
    symbols: str | list[str],
    stype_in: str,
    schemas: list[str],
) -> float:
    total = 0.0
    print(
        f"Dataset: {DATASET}  range: [{start}, {end})  "
        f"symbols: {_format_symbols(symbols)}  stype_in: {stype_in}\n",
        flush=True,
    )
    for schema in schemas:
        schema_end = _schema_end(client, schema, end)
        if schema_end != end:
            print(f"  (note: {schema} end clamped to {schema_end})", flush=True)
        print(f"  quoting {schema}…", flush=True)
        cost = _get_cost_maybe_chunked(
            client,
            schema=schema,
            symbols=symbols,
            stype_in=stype_in,
            start=start,
            end=schema_end,
        )
        total += cost
        print(f"  {schema:12s}  ${cost:,.2f}", flush=True)
    print(f"\n  {'TOTAL':12s}  ${total:,.2f}", flush=True)
    return total


def _submit_job(
    client: db.Historical,
    *,
    schema: str,
    start: str,
    end: str,
    symbols: str,
    stype_in: str,
    split_duration: str,
    encoding: str,
) -> dict:
    return client.batch.submit_job(
        dataset=DATASET,
        schema=schema,
        symbols=symbols,
        stype_in=stype_in,
        start=start,
        end=end,
        split_duration=split_duration,
        encoding=encoding,
        compression="zstd",
    )


def _wait_for_jobs(client: db.Historical, job_ids: list[str], poll_sec: float = 5.0) -> None:
    pending = set(job_ids)
    while pending:
        done = {j["id"] for j in client.batch.list_jobs("done")}
        finished = pending & done
        for jid in finished:
            print(f"  done: {jid}")
        pending -= finished
        if pending:
            print(f"  waiting on {len(pending)} job(s)...")
            time.sleep(poll_sec)
    if pending:
        raise RuntimeError(f"Jobs did not finish: {sorted(pending)}")


def _job_file_dir(out_dir: Path, schema: str, jid: str) -> Path:
    """Directory where Databento writes files for this job (output_dir/schema/job_id/)."""
    return out_dir / schema / jid


def _normalize_nested_job_dir(job_root: Path, jid: str) -> None:
    """Old SDK zip downloads used output_dir=job_root and wrote job_root/job_id/*."""
    nested = job_root / jid
    if not nested.is_dir():
        return
    for src in nested.iterdir():
        if not src.is_file():
            continue
        dest = job_root / src.name
        if not dest.exists():
            src.rename(dest)
        elif dest.stat().st_size == src.stat().st_size:
            src.unlink()
    try:
        nested.rmdir()
    except OSError:
        pass


def _manifest_file_path(job_root: Path, jid: str, name: str) -> Path | None:
    for candidate in (job_root / name, job_root / jid / name):
        if candidate.is_file():
            return candidate
    return None


def _manifest_complete(manifest: list[dict], job_root: Path, jid: str) -> bool:
    for entry in manifest:
        name = str(entry["filename"])
        size = int(entry["size"])
        path = _manifest_file_path(job_root, jid, name)
        if path is None or path.stat().st_size != size:
            return False
    return True


def _download_batch_file_https(
    entry: dict,
    job_root: Path,
    jid: str,
    *,
    api_key: str,
    read_timeout_sec: float = 180.0,
) -> None:
    """One manifest file over HTTPS with resume + read timeout (avoids infinite hang)."""
    name = str(entry["filename"])
    size = int(entry["size"])
    url = entry["urls"]["https"]
    path = job_root / name
    existing = _manifest_file_path(job_root, jid, name)
    if existing is not None and existing != path:
        if not path.exists():
            existing.rename(path)
        elif path.stat().st_size == existing.stat().st_size:
            existing.unlink()
    if path.exists() and path.stat().st_size == size:
        return
        return

    headers: dict[str, str] = {}
    mode = "wb"
    if path.exists():
        existing = path.stat().st_size
        if existing > size:
            raise FileExistsError(f"{name}: on disk {existing} bytes, expected {size}")
        if existing == size:
            return
        headers["Range"] = f"bytes={existing}-{size - 1}"
        mode = "ab"

    with requests.get(
        url,
        headers=headers,
        auth=HTTPBasicAuth(username=api_key, password=""),
        stream=True,
        timeout=(30.0, read_timeout_sec),
    ) as response:
        response.raise_for_status()
        with open(path, mode) as handle:
            for chunk in response.iter_content(chunk_size=256 * 1024):
                if chunk:
                    handle.write(chunk)

    if path.stat().st_size != size:
        raise RuntimeError(f"{name}: size mismatch after download ({path.stat().st_size} vs {size})")


def _download_job_files(
    client: db.Historical,
    jid: str,
    job_root: Path,
    *,
    api_key: str,
    force: bool = False,
    workers: int = 6,
) -> tuple[int, int]:
    """
    Download batch job file-by-file (avoids 504 on multi-GB single zip).
    Skips files already on disk with matching size. Returns (downloaded, failed).
    """
    manifest = client.batch.list_files(jid)
    if not manifest:
        raise RuntimeError(f"No files listed for job {jid}")

    job_root.mkdir(parents=True, exist_ok=True)
    _normalize_nested_job_dir(job_root, jid)
    pending = [
        e
        for e in manifest
        if force or not _manifest_complete([e], job_root, jid)
    ]

    if not pending:
        return 0, 0

    total = len(pending)
    print(f"    {total} file(s) to fetch (skipping complete), workers={workers}")

    downloaded = 0
    failed = 0
    progress_lock = Lock()
    last_report = {"n": 0}

    def _one(entry: dict) -> str:
        name = str(entry["filename"])
        for attempt in range(5):
            try:
                _download_batch_file_https(entry, job_root, jid, api_key=api_key)
                return name
            except Exception as exc:  # noqa: BLE001
                if attempt < 4 and (
                    "504" in str(exc)
                    or "429" in str(exc)
                    or "timeout" in str(exc).lower()
                    or "resolve" in str(exc).lower()
                    or isinstance(exc, (requests.exceptions.Timeout, requests.exceptions.ConnectionError))
                ):
                    time.sleep(min(60, 2 ** (attempt + 1)))
                    continue
                raise
        raise RuntimeError("unreachable")

    workers = max(1, min(workers, 16))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(_one, entry): entry for entry in pending}
        pending_futs = set(futures.keys())
        while pending_futs:
            done, pending_futs = wait(pending_futs, timeout=200, return_when=FIRST_COMPLETED)
            if not done:
                print(
                    "    no progress in 200s — stuck download(s); cancel with Ctrl+C and re-run --download",
                    file=sys.stderr,
                )
                for fut in list(pending_futs):
                    fut.cancel()
                failed += len(pending_futs)
                break
            for fut in done:
                entry = futures[fut]
                name = str(entry["filename"])
                try:
                    fut.result()
                    with progress_lock:
                        downloaded += 1
                        n = downloaded + failed
                        if n - last_report["n"] >= 50 or n == total:
                            print(f"    progress {n}/{total} (ok={downloaded}, fail={failed})")
                            last_report["n"] = n
                except Exception as exc:  # noqa: BLE001
                    with progress_lock:
                        failed += 1
                        n = downloaded + failed
                    print(f"    FAILED {name}: {exc}", file=sys.stderr)

    return downloaded, failed


def _download_jobs(
    client: db.Historical,
    jobs: list[dict],
    out_dir: Path,
    *,
    force: bool = False,
    workers: int = 6,
) -> None:
    api_key = os.environ.get("DATABENTO_API_KEY", "")
    if not api_key:
        raise RuntimeError("Set DATABENTO_API_KEY in the environment")

    errors = 0
    for job in jobs:
        jid = job["id"]
        schema = job.get("schema", "unknown")
        detail = client.batch.get_job_details(jid)
        state = detail.get("state")
        if state != "done":
            print(f"  skip {schema} ({jid}): {state}")
            continue
        job_root = _job_file_dir(out_dir, schema, jid)
        _normalize_nested_job_dir(job_root, jid)
        manifest = client.batch.list_files(jid)
        if not force and manifest and _manifest_complete(manifest, job_root, jid):
            n = len(list(job_root.rglob("*.dbn*")))
            print(f"  {schema}: complete ({n} dbn file(s)) -> {job_root}")
            continue
        if not force and job_root.exists():
            n = len(list(job_root.rglob("*.dbn*")))
            if n:
                print(f"  {schema}: resume ({n} dbn on disk) -> {job_root}")
        else:
            print(f"  {schema}: downloading -> {job_root}")
        try:
            got, bad = _download_job_files(
                client, jid, job_root, api_key=api_key, force=force, workers=workers
            )
            n = len(list(job_root.rglob("*.dbn*"))) if job_root.exists() else 0
            print(f"  {schema}: {n} dbn file(s) on disk (+{got} fetched, {bad} failed)")
            if bad:
                errors += 1
        except Exception as exc:  # noqa: BLE001 — continue other jobs
            print(f"  ERROR {schema} ({jid}): {exc}", file=sys.stderr)
            errors += 1
    if errors:
        raise RuntimeError(
            f"{errors} job(s) had download failures — re-run --download (skips complete files)"
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Quote/submit/download Databento batch jobs")
    parser.add_argument("--root", required=True, choices=sorted(PRODUCTS.keys()))
    parser.add_argument("--start", help="Inclusive YYYY-MM-DD (or ISO timestamp)")
    parser.add_argument(
        "--end",
        help="Exclusive end — ISO timestamp preferred; YYYY-MM-DD may 422 near 'now'",
    )
    parser.add_argument(
        "--full",
        action="store_true",
        help="Use full licensed range from metadata (2010-06-06 -> latest allowed)",
    )
    parser.add_argument(
        "--coverage",
        choices=("options", "full", "parent"),
        default="options",
        help="options=ES 24×.OPT parents (default, options only, full expiry ladder); "
        "full=ALL_SYMBOLS (includes ES.FUT tape, expensive); "
        "parent=ES.OPT quarterlies-only (deprecated)",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_OUT,
        help="Download directory (default: data/raw/databento)",
    )
    parser.add_argument("--split", default="day", choices=("day", "week", "month"))
    parser.add_argument("--encoding", default="dbn", choices=("dbn", "csv", "json"))
    parser.add_argument("--quote", action="store_true", help="Print cost estimate only")
    parser.add_argument("--submit", action="store_true", help="Submit batch jobs")
    parser.add_argument("--wait", action="store_true", help="Poll until jobs finish")
    parser.add_argument("--download", action="store_true", help="Download completed jobs")
    parser.add_argument(
        "--download-workers",
        type=int,
        default=6,
        help="Parallel HTTPS downloads per batch job (default 6)",
    )
    parser.add_argument(
        "--with-futures",
        action="store_true",
        help="Also order ohlcv-1d on ES.FUT (cheap — dashboard candles only)",
    )
    parser.add_argument(
        "--with-fut-trades",
        action="store_true",
        help="Also order trades on ES.FUT — VERY EXPENSIVE at full history; quote first",
    )
    parser.add_argument(
        "--accept-fut-trades-cost",
        action="store_true",
        help="Required with --with-fut-trades --submit (run --quote first)",
    )
    args = parser.parse_args(argv)

    if not any((args.quote, args.submit, args.download)):
        parser.error("Pick at least one of --quote, --submit, --download")

    if not args.full and (not args.start or not args.end):
        parser.error("Provide --start and --end, or use --full")

    cfg = PRODUCTS[args.root.upper()]
    symbols, stype_in = _symbols_for(args.root, args.coverage)
    if args.coverage == "parent":
        print(
            "WARNING: --coverage parent is ES.OPT-only (incomplete chain). "
            "Use default --coverage options.",
            file=sys.stderr,
        )
    if args.coverage == "full":
        print(
            "WARNING: --coverage full downloads ALL_SYMBOLS (ES.FUT + all GLBX). "
            "Use --coverage options for ES options-on-futures only.",
            file=sys.stderr,
        )

    option_schemas = list(OPTION_SCHEMAS)
    all_schemas = list(option_schemas)
    fut_schemas: list[tuple[str, str, str]] = []
    if args.with_futures:
        fut_schemas.append(("ohlcv-1d", cfg.fut_parent, "parent"))
    if args.with_fut_trades:
        fut_schemas.append(("trades", cfg.fut_parent, "parent"))

    if args.with_fut_trades and args.submit and not args.accept_fut_trades_cost:
        print(
            "ERROR: ES.FUT trades at full history can cost ~$1,000+.\n"
            "  1) python -m pipeline.order_batch ... --with-fut-trades --quote\n"
            "  2) If you accept that cost, re-run with --accept-fut-trades-cost",
            file=sys.stderr,
        )
        return 1

    client = _client()
    start, end = _resolve_window(client, start=args.start, end=args.end, full=args.full)
    print(f"Window: [{start}, {end})")

    if args.quote:
        _quote_jobs(
            client,
            start=start,
            end=end,
            symbols=symbols,
            stype_in=stype_in,
            schemas=option_schemas,
        )
        for schema, sym, stype in fut_schemas:
            schema_end = _schema_end(client, schema, end)
            print(f"  quoting {schema} ({sym})…", flush=True)
            cost = _get_cost_with_retry(
                client,
                schema=schema,
                symbols=sym,
                stype_in=stype,
                start=start,
                end=schema_end,
            )
            tag = "  *** EXPENSIVE ***" if schema == "trades" and sym == cfg.fut_parent else ""
            print(f"  {schema:12s}  ${cost:,.2f}  ({sym}){tag}", flush=True)
        return 0

    submitted: list[dict] = []
    if args.submit:
        for schema in option_schemas:
            job = _submit_job(
                client,
                schema=schema,
                start=start,
                end=end,
                symbols=symbols,
                stype_in=stype_in,
                split_duration=args.split,
                encoding=args.encoding,
            )
            submitted.append(job)
            print(f"submitted {schema}: id={job['id']}")

        for schema, sym, stype in fut_schemas:
            job = _submit_job(
                client,
                schema=schema,
                start=start,
                end=end,
                symbols=sym,
                stype_in=stype,
                split_duration=args.split,
                encoding=args.encoding,
            )
            submitted.append(job)
            print(f"submitted {schema} ({sym}): id={job['id']}")

        manifest = args.out / "jobs.json"
        manifest.parent.mkdir(parents=True, exist_ok=True)
        prior: list[dict] = []
        if manifest.exists():
            prior = json.loads(manifest.read_text(encoding="utf-8"))
        merged = merge_manifest(prior, submitted)
        manifest.write_text(json.dumps(merged, indent=2), encoding="utf-8")
        print(f"job manifest: {manifest} ({len(submitted)} new, {len(merged)} total)")

    jobs_to_fetch = submitted
    if args.download and not submitted:
        manifest = args.out / "jobs.json"
        if not manifest.exists():
            parser.error("No jobs.json — run with --submit first or pass job IDs manually")
        jobs_to_fetch = json.loads(manifest.read_text(encoding="utf-8"))

    if args.wait and jobs_to_fetch:
        print("waiting for jobs...")
        _wait_for_jobs(client, [j["id"] for j in jobs_to_fetch])

    if args.download and jobs_to_fetch:
        print(f"downloading to {args.out}...")
        # Prioritize large incomplete jobs; definition/ohlcv often already on disk.
        _download_order = {"statistics": 0, "trades": 1, "ohlcv-1d": 2, "definition": 3}
        jobs_sorted = sorted(
            jobs_to_fetch,
            key=lambda j: (_download_order.get(j.get("schema", ""), 9), j.get("id", "")),
        )
        _download_jobs(client, jobs_sorted, args.out, workers=args.download_workers)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
