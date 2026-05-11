"""Cross-LLM experiment: SizingAgent across 4 LLM backbones.

Produces the main results Table 1 in AnalogAgent-style format:
  Rows:    20 circuits
  Columns: {Gemini 2.5 Flash, Claude Haiku 4.5, GPT-4o-mini, DeepSeek-Chat}
           × {Met@1 (single run), Met@5 (best of 5)}

Gemini data is already captured in results/5run_stats_checkpoint.json.
This script fills in the other three backbones on all 20 circuits.

Cost estimate (per non-Gemini backbone):
  20 circuits × 5 runs × ~3 LLM calls = ~300 calls
  OpenRouter costs: Claude Haiku 4.5 ~$0.50, GPT-4o-mini ~$0.10,
  DeepSeek-Chat ~$0.03 per backbone run.
"""
import sys, os, json, time, traceback
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from agent.sizing_agent import SizingReasoningAgent
from utils.llm_client import LLMClient, get_llm_call_count, reset_llm_call_count

CIRCUITS = [
    'current_mirror', 'common_source_amp', 'differential_pair',
    'cascode_current_mirror', 'diode_load_amp', 'wilson_current_mirror',
    'common_gate_amp', 'pmos_current_mirror', 'inverter_amp',
    'five_transistor_ota', 'two_stage_miller_ota', 'telescopic_ota',
    'pmos_ota', 'source_follower', 'ring_oscillator_3stage',
    'cascode_cs_amp',
    'folded_cascode_ota', 'ldo_regulator', 'three_stage_ota', 'telescopic_cs_amp',
    # Round 1 expansion (20 → 25)
    'active_load_cs_amp', 'source_degen_cs_amp', 'symmetric_ota',
    'pmos_cascode_amp', 'gain_boosted_cascode',
    # Round 2 expansion (25 → 28): PMOS-input variants + regulated cascode
    'pmos_input_two_stage_ota', 'regulated_cascode_cs_amp', 'folded_cascode_pmos_input',
]

# Backbones to test (Gemini already done in 5run_stats)
BACKBONES = [
    ('openai/gpt-4o-mini', 'GPT-4o-mini'),
    ('anthropic/claude-haiku-4.5', 'Claude-Haiku-4.5'),
    ('deepseek/deepseek-chat', 'DeepSeek-Chat'),
    ('openai/gpt-5.5', 'GPT-5.5'),
]

N_RUNS = 15  # extend from 5 → 15; checkpoint skips the first 5 already done
CHECKPOINT = 'results/cross_llm_checkpoint.json'
OUT = 'results/cross_llm.json'


def load_state():
    return json.load(open(CHECKPOINT)) if os.path.exists(CHECKPOINT) else {}


def save_state(s):
    json.dump(s, open(CHECKPOINT, 'w'), indent=2)


def key(backbone, circuit, run_idx):
    # Sanitize backbone name for JSON key
    bb = backbone.replace('/', '__')
    return f'{bb}/{circuit}/run{run_idx}'


def main():
    state = load_state()
    t_start = time.time()

    total = len(BACKBONES) * len(CIRCUITS) * N_RUNS
    done = sum(1 for v in state.values() if v.get('done'))
    print(f'Starting: {done}/{total} already done')

    for model_id, display in BACKBONES:
        print(f'\n{"#"*60}\n# Backbone: {display}  ({model_id})\n{"#"*60}')
        for c in CIRCUITS:
            for run_idx in range(N_RUNS):
                k = key(model_id, c, run_idx)
                if k in state and state[k].get('done'):
                    continue
                print(f'\n[{done+1}/{total}] {k}')
                t0 = time.time()
                try:
                    reset_llm_call_count()
                    client = LLMClient(model=model_id, temperature=0.3)
                    agent = SizingReasoningAgent(llm_client=client, verbose=False)
                    r = agent.size(c, max_sims=50, reasoning_mode='llm')
                    dt = time.time() - t0
                    state[k] = {
                        'done': True,
                        'met': r.get('all_met'),
                        'score': round(r.get('best_score', 0), 4),
                        'sims': r.get('sim_count', 0),
                        'llm_calls': r.get('llm_calls', get_llm_call_count()),
                        'time_s': round(dt, 1),
                    }
                    print(f'  met={state[k]["met"]} sims={state[k]["sims"]} '
                          f'llm={state[k]["llm_calls"]} t={state[k]["time_s"]}s')
                except Exception as e:
                    print(f'  ERROR: {e}')
                    traceback.print_exc(limit=2)
                    state[k] = {'done': False, 'error': str(e), 'time_s': time.time() - t0}

                done += 1
                save_state(state)
                elapsed = (time.time() - t_start) / 60
                remaining_frac = (total - done) / max(done, 1)
                print(f'  [elapsed: {elapsed:.1f}m, est remaining: {elapsed*remaining_frac:.0f}m]')

    # Aggregate
    aggregate(state)


def aggregate(state):
    """Compute per-circuit Met@1 and Met@5 for each backbone."""
    summary = {}
    for model_id, display in BACKBONES:
        summary[display] = {}
        bb = model_id.replace('/', '__')
        for c in CIRCUITS:
            runs = [state.get(f'{bb}/{c}/run{i}', {}) for i in range(N_RUNS)]
            done = [r for r in runs if r.get('done')]
            if not done:
                summary[display][c] = None
                continue
            met_count = sum(1 for r in done if r.get('met'))
            summary[display][c] = {
                'met_count': met_count,
                'n_runs': len(done),
                'met_at_1': done[0].get('met') if done else False,
                'met_at_5': met_count > 0,
                'avg_sims': sum(r.get('sims', 0) for r in done) / len(done),
                'total_llm': sum(r.get('llm_calls', 0) for r in done),
            }
    json.dump({'backbones': BACKBONES, 'circuits': CIRCUITS, 'summary': summary,
              'per_run': state}, open(OUT, 'w'), indent=2)

    print('\n\n=== CROSS-LLM SUMMARY ===')
    print(f'{"Backbone":<20}  {"Met@1":>8}  {"Met@5":>8}  {"AvgSims":>8}')
    for model_id, display in BACKBONES:
        at1 = sum(1 for c in CIRCUITS
                  if summary[display].get(c) and summary[display][c].get('met_at_1'))
        at5 = sum(1 for c in CIRCUITS
                  if summary[display].get(c) and summary[display][c].get('met_at_5'))
        n_done = sum(1 for c in CIRCUITS if summary[display].get(c))
        avg_s = (sum(summary[display][c]['avg_sims']
                     for c in CIRCUITS if summary[display].get(c)) / max(n_done, 1))
        print(f'{display:<20}  {at1}/{n_done:<4}  {at5}/{n_done:<4}  {avg_s:>8.1f}')


if __name__ == '__main__':
    main()
