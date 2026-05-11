# SizingAgent: Incentivizing Physics-Grounded Reasoning in LLM-Based Analog Circuit Sizing

Anonymous artifact accompanying the NeurIPS 2026 submission. This repository contains the full SizingAgent code, the 28-circuit SKY130 sizing benchmark, and re-implementations of the four LLM baselines (EEsizer, ADO-LLM, LEDRO, AutoSizer) and the two traditional baselines (GA, BO).

The artifact reproduces every reported Pass@*k* number end-to-end on a single workstation in under four hours, using ngspice 41+ on the open-source SKY130 PDK and Python 3.10+ with `numpy`, `scipy`, and `scikit-optimize`. Closed-source LLM backbones (Gemini 2.5 Flash, GPT-4o-mini, Claude Haiku 4.5, DeepSeek-Chat, GPT-5.5) are routed through OpenRouter under a single unified API.

> **Anonymity notice.** This is a double-blind submission artifact. Author identities, institutional affiliations, and acknowledgments have been removed and will be added at de-anonymization.

---

## Quick start (≤ 1h)

```bash
# 1. Install dependencies (Python 3.10+ recommended)
pip install -r requirements.txt

# 2. Install ngspice 41+
#    Linux:   apt-get install ngspice
#    macOS:   brew install ngspice
#    Windows: download from http://ngspice.sourceforge.net/

# 3. Install the SKY130 PDK (open-source). The minimal model files needed
#    by this artifact are bundled in benchmark/pdk/. For the full PDK,
#    clone https://github.com/google/skywater-pdk and run
#       python benchmark/pdk/fix_sky130_models.py
#    to apply the ngspice-compatible patches.

# 4. Set your API key for closed-source backbones
cp .env.template .env
#    then edit .env and set OPENROUTER_API_KEY=...

# 5. Smoke test: one backbone, all 28 circuits
python run_quick_test.py
```

## Full reproduction

| Headline table | Script | Wall-clock | Output |
|---|---|---|---|
| Table 2 (Main Comparison, 5 backbones × 28 circuits × 15 runs) | `bash run_full_comparison.sh` | ~4h | `results/5run_stats_checkpoint.json`, `results/cross_llm_checkpoint.json` |
| Table 4 (Per-circuit Ablation, 5 conditions × 28 circuits × 15 runs) | `bash run_complete_ablation.sh` | ~48h | `results/complete_ablation_checkpoint.json` |

Each `<method, circuit>` cell is repeated 15 times with seeds `{1, ..., 15}` for stochastic LLM sampling, GA, and BO. Pass@*k* follows the unbiased estimator of Chen et al. (2021) at *n* = 15.

Checkpoint files under `results/` let a partial run resume without re-simulating completed cells — re-running the same script will skip cells already present in the checkpoint.

> **Note on open-weight backbones.** Table 3 (open-weight Qwen3 / Gemma3 / Llama3.2) is omitted from this MVP release. The full evaluation pipeline will be released alongside the de-anonymized version.

## Repository layout

```
sizingagent-mvp/
├── agent/                          SizingAgent core (PI, PGR, SV + helpers)
│   ├── sizing_agent.py             PGR + SV scheduler (top-level entry point)
│   ├── llm_equation_derive.py      PI (LLM-driven equation derivation)
│   ├── analytical_engine.py        gm/Id LUT lookup
│   ├── sensitivity.py              forward-difference sensitivity matrix S
│   ├── verifier.py                 SV sign-check + sensitivity-driven fallback
│   ├── reasoning_chain.py          PGR five-step typed chain dataclass
│   ├── sfs_generator.py            sensitivity-feature-set prompt assembly
│   ├── circuit_knowledge.py        topology priors used by PI
│   ├── gmid_lut.py                 SKY130 gm/Id table loader
│   ├── tech_extractor.py / dc_extractor.py / topology_transfer.py
│
├── baselines/
│   ├── traditional.py              GA + BO (Sec. G.1)
│   ├── eesizer.py                  EEsizer reimpl
│   ├── ado_llm.py                  ADO-LLM reimpl
│   ├── ledro.py                    LEDRO reimpl
│   └── autosizer.py                AutoSizer reimpl
│
├── benchmark/
│   ├── sim_wrapper.py              unified ngspice wrapper (30s timeout)
│   ├── sobol_validate.py           Sobol-cloud feasibility check
│   ├── pdk/
│   │   ├── fix_sky130_models.py    ngspice patches for SKY130 BSIM4 models
│   │   └── sky130_minimal.lib      minimal model file
│   └── circuits/
│       ├── easy/    (11 circuits — current_mirror, common_source_amp, ...)
│       ├── medium/  (12 circuits — five_transistor_ota, telescopic_ota, ...)
│       └── hard/    (5 circuits  — folded_cascode_ota, ldo_regulator, ...)
│
├── utils/
│   ├── llm_client.py               OpenRouter wrapper, token counting
│   └── circuit_utils.py
│
├── results/                        Checkpoint JSONs for partial-run resume
│   ├── 5run_stats_checkpoint.json
│   ├── cross_llm_checkpoint.json
│   └── complete_ablation_checkpoint.json
│
├── tests/
│   └── test_smoke.py               minimal end-to-end smoke tests
│
├── run_quick_test.py               single-backbone smoke test (≤ 1h)
├── run_5run_stats.py               Gemini-backbone main run (Table 2 col 1)
├── run_cross_llm.py                cross-LLM evaluation (Table 2 cols 2–5)
├── run_complete_ablation.py        ablation sweep (Table 4)
├── run_full_comparison.sh          wrapper that calls both Table 2 scripts
├── run_complete_ablation.sh        wrapper for Table 4
├── requirements.txt
├── LICENSE                         Apache 2.0
└── README.md                       this file
```

## Benchmark format

Each circuit is a `<template.sp, config.json>` pair under `benchmark/circuits/{easy,medium,hard}/<circuit_name>/`. The SPICE template contains `{{PARAM}}` placeholders; the JSON declares parameter ranges, target specs, and the ngspice variables to extract. A unified Python wrapper (`benchmark/sim_wrapper.py`) materializes the netlist, calls `ngspice_con` with a 30-second timeout, parses the output, and returns the same metric dictionary regardless of circuit. Sobol-cloud feasibility data is stored as `sobol_validation.json` next to each circuit.

Adding a new circuit requires only the two declarative files — there is no per-circuit Python code.

## Prompts and hyperparameters

The two LLM prompt templates used by SizingAgent (PI initialization, PGR per-iteration) and the GA / BO hyperparameters are documented verbatim in Appendices H and G of the paper. Prompts live in:
- `agent/llm_equation_derive.py` — PI system + user prompt (`T = 0.4`)
- `agent/sizing_agent.py::_build_reasoning_prompt` — PGR prompt (`T = 0.3`)

All five closed-source backbones receive identical prompts and decoding parameters via a single OpenRouter endpoint; no backbone-specific reasoning-effort or thinking-mode flags are enabled, so GPT-5.5 runs in the same default chat-completion mode as the other four.

## Licenses

- This artifact: Apache License 2.0 (see `LICENSE`).
- SkyWater SKY130 PDK: Apache 2.0 (upstream: https://github.com/google/skywater-pdk).
- ngspice: BSD (upstream: http://ngspice.sourceforge.net/).
- `scipy`, `scikit-optimize`: BSD.
- Closed-source LLM backbones (Gemini, GPT, Claude, DeepSeek) are accessed under their providers' standard commercial terms via OpenRouter.

## Citation

```bibtex
@inproceedings{sizingagent2026,
  title     = {SizingAgent: Incentivizing Physics-Grounded Reasoning in LLM-Based Analog Circuit Sizing},
  author    = {Anonymous Authors},
  booktitle = {Advances in Neural Information Processing Systems (NeurIPS)},
  year      = {2026},
  note      = {Under double-blind review.}
}
```

Author identities will be added on de-anonymization.
