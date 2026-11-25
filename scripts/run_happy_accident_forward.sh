#!/usr/bin/env bash
# Happy Accident forward — canonical append formation (see Happy_Accident/NAMING.md).
# Wrapper: same as run_forward_green.sh (through_hvn_inv export).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
exec "${ROOT}/scripts/run_forward_green.sh" "$@"