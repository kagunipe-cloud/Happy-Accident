# Flowterfect

Named snapshots of the CL MCI revisit flow.

| Version | Folder | Target |
|--------|--------|--------|
| **Algo 1** | [`algo_1/`](algo_1/) | Nearest untested zone (profit side) — frozen (1h-close break in snapshot) |
| **Live stitched** | `acceptance_zones_locator/` | Volume-outside-zone break + `--break-floor-pct` separate from `--floors` |
| **Algo 2 (WIP)** | `run_scale_out_variants_study.sh` | Scale-out: fixed / BE after T1 / ratchet stops |
| **All algos one pass** | `run_flowterfect_algos_stitched.py` | Algo 1 + 3 scale-outs, shared break/revisit (`run_stitched_multi`) |
