"""Input paths for defensive-share / loctest (all under project root)."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

MO_DIR = Path(__file__).resolve().parent / "mo"

VISITS_OLDER = ROOT / "out/visits_older.csv"
VISITS_2022 = ROOT / "out/visits_2022.csv"
VISITS_2022_08 = ROOT / "out/visits_2022_08.csv"
VISITS_2026_08 = ROOT / "out/visits_2026_08.csv"

MONTH_OLDER = ROOT / "out/cl_older/MONTH.csv"
MONTH_2022_03 = ROOT / "out/cl_2022_03/MONTH.csv"
MONTH_2022_08 = ROOT / "out/cl_2022_08/MONTH.csv"
MONTH_2026_08 = ROOT / "out/cl_2026_08/MONTH.csv"

AUG2026_MBO = (
    ROOT
    / "data/raw/cl/months/2026-08_all-outrights_et/batch/mbo/GLBX-20260902-WU3R35RCK3"
)


def visit_paths() -> list[Path]:
    out = [VISITS_OLDER, VISITS_2022]
    for p in (VISITS_2022_08, VISITS_2026_08):
        if p.exists():
            out.append(p)
    return out


VISIT_PATHS = visit_paths()

SWEEPS_DIR = ROOT / "out/sweeps/defensive_share"
