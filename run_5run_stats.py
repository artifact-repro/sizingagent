"""Run 15-run statistics for SizingAgent, GA, and BO across all benchmark circuits.

Purpose: NeurIPS-standard confidence intervals (mean ± std, 95% CI via bootstrap).
Checkpointed: saves after each (method, circuit, run_idx).
Resumable: skip entries already in checkpoint.

Note: the JSON dict key "SRA" is retained throughout this file for backward
compatibility with existing checkpoint files; user-visible references should
say "SizingAgent".

Cost estimate (per run on a single circuit):
  SizingAgent: ~3 LLM calls, ~30s
  GA:             0 LLM calls, ~30s
  BO:             0 LLM calls, ~60s

5 runs × 20 circuits × 3 methods = 300 runs total (~3 hours).
If sra_3run_15circuits.json already has 3 runs for 15 circuits, we only need:
  - 5 new runs × 5 new circuits × 3 methods = 75
  - 2 new runs × 15 old circuits × 3 methods = 90
  - Total: 165 new runs
"""
import sys, os, json, time, random
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from agent.sizing_agent import run_sizing_agent
from baselines.traditional import run_ga, run_bo

CIRCUITS_20 = [
    'current_mirror', 'common_source_amp', 'differential_pair', 'cascode_current_mirror',
    'diode_load_amp', 'wilson_current_mirror', 'common_gate_amp', 'pmos_current_mirror',
    'inverter_amp',
    'five_transistor_ota', 'two_stage_miller_ota', 'telescopic_ota', 'pmos_ota',
    'source_follower', 'ring_oscillator_3stage', 'cascode_cs_amp',
    'folded_cascode_ota', 'ldo_regulator', 'three_stage_ota', 'telescopic_cs_amp',
    # Round 1 expansion (20 → 25)
    'active_load_cs_amp', 'source_degen_cs_amp', 'symmetric_ota',
    'pmos_cascode_amp', 'gain_boosted_cascode',
    # Round 2 expansion (25 → 28)
    'pmos_input_two_stage_ota', 'regulated_cascode_cs_amp', 'folded_cascode_pmos_input',
]

METHODS = [
    ('SRA', lambda c, seed: run_sizing_agent(c, max_sims=50, use_llm=True,
                                              reasoning_mode='llm', verbose=False)),
    ('GA',  lambda c, seed: run_ga(c, max_sims=50, verbose=False, seed=seed)),
    ('BO',  lambda c, seed: run_bo(c, max_sims=50, verbose=False, seed=seed)),
]

N_RUNS = 15  # extend from 5 → 15; checkpoint skips the first 5 already done
CHECKPOINT = 'results/5run_stats_checkpoint.json'
OUT_FILE = 'results/5run_stats.json'


def key(method, circuit, run_idx):
    return f'{method}/{circuit}/run{run_idx}'


def load_state():
    return json.load(open(CHECKPOINT)) if os.path.exists(CHECKPOINT) else {}


def save_state(state):
    json.dump(state, open(CHECKPOINT, 'w'), indent=2)


def main():
    state = load_state()
    t_start = time.time()

    total = len(METHODS) * len(CIRCUITS_20) * N_RUNS
    done = sum(1 for v in state.values() if v.get('done'))
    print(f'Starting: {done}/{total} already done')

    for method, run_fn in METHODS:
        for circuit in CIRCUITS_20:
            for run_idx in range(N_RUNS):
                k = key(method, circuit, run_idx)
                if k in state and state[k].get('done'):
                    continue

                print(f'\n[{done+1}/{total}] {k}')
                t0 = time.time()
                try:
                    seed = 100 + run_idx
                    r = run_fn(circuit, seed)
                    dt = time.time() - t0
                    state[k] = {
                        'done': True,
                        'met': r.get('all_met', r.get('specs_met', False)),
                        'score': round(r.get('best_score', 0), 4),
                        'sims': r.get('sim_count', r.get('total_sims', 0)),
                        'llm_calls': r.get('llm_calls', 0),
                        'time_s': round(dt, 1),
                    }
                    print(f'  met={state[k]["met"]} score={state[k]["score"]} '
                          f'sims={state[k]["sims"]} time={state[k]["time_s"]}s')
                except Exception as e:
                    dt = time.time() - t0
                    print(f'  ERROR: {e}')
                    state[k] = {'done': False, 'error': str(e), 'time_s': dt}

                done += 1
                save_state(state)

                elapsed = (time.time() - t_start) / 60
                print(f'  [elapsed: {elapsed:.1f}m, remaining: ~{elapsed * (total-done) / max(done, 1):.0f}m]')

    # Aggregate to OUT_FILE
    aggregate(state)
    print(f'\nDone. Results → {OUT_FILE}')


def aggregate(state):
    import statistics
    agg = {}
    for method, _ in METHODS:
        agg[method] = {}
        for circuit in CIRCUITS_20:
            runs = [state.get(key(method, circuit, i), {}) for i in range(N_RUNS)]
            runs = [r for r in runs if r.get('done')]
            if not runs:
                continue
            met_count = sum(1 for r in runs if r.get('met'))
            scores = [r.get('score', 0) for r in runs]
            sims = [r.get('sims', 0) for r in runs]
            times = [r.get('time_s', 0) for r in runs]
            agg[method][circuit] = {
                'n_runs': len(runs),
                'met_count': met_count,
                'met_rate': met_count / len(runs),
                'score_mean': round(statistics.mean(scores), 4),
                'score_std':  round(statistics.stdev(scores) if len(scores) > 1 else 0, 4),
                'sims_mean':  round(statistics.mean(sims), 1),
                'time_mean':  round(statistics.mean(times), 1),
            }
    json.dump(agg, open(OUT_FILE, 'w'), indent=2)


if __name__ == '__main__':
    main()
