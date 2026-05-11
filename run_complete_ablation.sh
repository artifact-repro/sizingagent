#!/usr/bin/env bash
# Reproduces Table 4 (Per-circuit Ablation Breakdown): ablation of the three
# core modules (PI, PGR, SV) and the two stabilizing strategies (Multi-Start
# Initialization, Sensitivity Search) on the full 28-circuit benchmark,
# 15 runs per cell, 50-simulation budget. Backbone: Gemini 2.5 Flash.
#
# Wall-clock: ~48h (ablation runs 5 conditions x 28 circuits x 15 = 2100 cells).
# Checkpoint file in results/ allows resuming.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

if [[ -f .env ]]; then
  set -a; source .env; set +a
fi

python run_complete_ablation.py
echo "Done. Aggregated results: results/complete_ablation_checkpoint.json"
