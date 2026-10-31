#!/bin/bash
# Defensive-share loctest — run from anywhere.
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT/research/defensive_share"
PY="${ROOT}/.venv/bin/python"
[[ -x "$PY" ]] || PY=python3
"$PY" setup_mo.py
"$PY" loctest.py
"$PY" run_sd.py
"$PY" run_vishold.py
# Stage 1 matrix (W_visits × K) — writes out/sweeps/defensive_share/wk_*.parquet
"$PY" sweep_wk.py
# Stage 2: Z on ridge — writes out/sweeps/defensive_share/z_*.parquet
"$PY" sweep_z.py
# Stage 3: defense binning at working point
"$PY" sweep_bins.py
# Per-session optima + hold-out analysis
"$PY" fit_session.py
"$PY" analyze_session_fit.py
"$PY" analyze_regime.py
"$PY" analyze_spike.py
"$PY" analyze_adaptive.py
"$PY" analyze_gate.py
