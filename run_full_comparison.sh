#!/usr/bin/env bash
# Reproduces Table 2 (Main Comparison): SizingAgent on five LLM backbones
# (Gemini 2.5 Flash, GPT-4o-mini, Claude Haiku 4.5, DeepSeek-Chat, GPT-5.5)
# vs. four LLM baselines and GA / BO, across 28 SKY130 circuits, 15 runs each.
#
# Requirements: OPENROUTER_API_KEY exported (or in .env), ngspice 41+ on PATH,
# Python 3.10+ with deps from requirements.txt installed.
#
# Wall-clock: ~4h end-to-end with all rate-limit caveats. Checkpoint files in
# results/ allow resuming a partial run.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

if [[ -f .env ]]; then
  set -a; source .env; set +a
fi

echo "[1/2] SizingAgent: per-circuit 15-run stats on Gemini 2.5 Flash..."
python run_5run_stats.py

echo "[2/2] SizingAgent: cross-LLM evaluation on GPT-4o-mini, Claude Haiku 4.5, DeepSeek-Chat, GPT-5.5..."
python run_cross_llm.py

echo "Done. Aggregated results: results/5run_stats_checkpoint.json + results/cross_llm_checkpoint.json"
