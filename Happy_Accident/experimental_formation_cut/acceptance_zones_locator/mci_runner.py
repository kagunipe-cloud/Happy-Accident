"""Run acceptance_zones_locator/mci on p.bin + cum.bin (parity / audits)."""
from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
MCI_BIN = HERE / "mci"
MCI_APPEND_BIN = HERE / "mci_append"


def write_tape_bins(p: np.ndarray, sz: np.ndarray, work: Path) -> None:
    work.mkdir(parents=True, exist_ok=True)
    np.asarray(p, dtype=np.int32).tofile(work / "p.bin")
    np.asarray(sz, dtype=np.int64)
    cum = np.cumsum(sz, dtype=np.int64)
    cum.tofile(work / "cum.bin")


def run_mci(
    p: np.ndarray,
    sz: np.ndarray,
    *,
    work: Path,
    floor: int = 0,
    b_min: int = 0,
    b_max: int | None = None,
    carry_eof: bool = True,
) -> pd.DataFrame:
    if not MCI_BIN.is_file():
        raise FileNotFoundError(f"compile mci first: cc -O2 -o {MCI_BIN} {HERE / 'mci.c'}")
    write_tape_bins(p, sz, work)
    n = len(p)
    hi = n if b_max is None else b_max
    out = work / "zones.csv"
    cmd = [
        str(MCI_BIN),
        str(floor),
        str(out),
        f"--b-min={b_min}",
        f"--b-max={hi}",
    ]
    if carry_eof:
        cmd.append("--carry-eof")
    subprocess.run(cmd, cwd=work, check=True, capture_output=True)
    if not out.is_file():
        return pd.DataFrame(columns=["a", "b", "lo", "hi", "band", "done", "rl", "ru"])
    return pd.read_csv(out)


def run_mci_append(
    p: np.ndarray,
    sz: np.ndarray,
    *,
    work: Path,
    s0: int,
    s1: int,
    b_min: int | None = None,
    b_max: int | None = None,
    print_floor: int = 0,
    state_in: Path | None = None,
    state_out: Path | None = None,
) -> pd.DataFrame:
    if not MCI_APPEND_BIN.is_file():
        raise FileNotFoundError(
            f"compile mci_append: cc -O2 -o {MCI_APPEND_BIN} {HERE / 'mci_append.c'}"
        )
    write_tape_bins(p, sz, work)
    if state_in is None:
        state_in = work / "state.bin"
    if state_out is None:
        state_out = work / "state.bin"
    out = work / "zones_append.csv"
    b_lo = s0 if b_min is None else b_min
    b_hi = s1 if b_max is None else b_max
    cmd = [
        str(MCI_APPEND_BIN),
        f"--s0={s0}",
        f"--s1={s1}",
        f"--b-min={b_lo}",
        f"--b-max={b_hi}",
        f"--out={out.name}",
        f"--state-in={state_in.name}",
        f"--state-out={state_out.name}",
    ]
    if print_floor > 0:
        cmd.append(f"--print-floor={print_floor}")
    proc = subprocess.run(cmd, cwd=work, capture_output=True, text=True)
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "")[:2000]
        raise subprocess.CalledProcessError(
            proc.returncode, cmd, output=proc.stdout, stderr=err
        )
    if not out.is_file():
        return pd.DataFrame(columns=["a", "b", "lo", "hi", "done", "cl", "cu"])
    try:
        df = pd.read_csv(out)
        if not df.empty:
            df = df.dropna(subset=["a", "b", "lo", "hi"])
        return df
    except pd.errors.ParserError as exc:
        raise pd.errors.ParserError(f"{exc} (see {out})") from exc
