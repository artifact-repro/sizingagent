"""Complete ablation study: verifier / Phase3 / competing-init across the
full 25-circuit benchmark, n=15 runs per cell.

Conditions evaluated (LLM mode):
  A. Full SizingAgent            (reference; data reused from 5run_stats)
  B. --disable-verifier             measures verifier contribution
  C. --disable-phase3               measures Phase 3 contribution
  D. --disable-competing            measures multi-init contribution

Results feed Table 4 (tab:ablation) in the paper. Multi-run averaging
suppresses single-run noise that previously made small per-circuit rescue
counts look spurious on borderline circuits.
"""
import sys, os, json, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from agent.sizing_agent import run_sizing_agent

CIRCUITS_15 = [
    'current_mirror', 'common_source_amp', 'differential_pair', 'cascode_current_mirror',
    'diode_load_amp', 'wilson_current_mirror', 'five_transistor_ota', 'two_stage_miller_ota',
    'telescopic_ota', 'pmos_ota', 'ring_oscillator_3stage', 'source_follower',
    'folded_cascode_ota', 'ldo_regulator', 'three_stage_ota',
    # Extension to full 20 (W3 reviewer concern — use same circuit set as main):
    'common_gate_amp', 'pmos_current_mirror', 'inverter_amp', 'cascode_cs_amp',
    'telescopic_cs_amp',
    # Extension to full 25 (benchmark expanded 20 → 25):
    'active_load_cs_amp', 'source_degen_cs_amp', 'symmetric_ota',
    'pmos_cascode_amp', 'gain_boosted_cascode',
    # Round 2 expansion (25 → 28):
    'pmos_input_two_stage_ota', 'regulated_cascode_cs_amp', 'folded_cascode_pmos_input',
]

CONDITIONS = [
    ('full_sra',              {}),
    ('no_verifier',           {'disable_verifier': True}),
    ('no_phase3',             {'disable_phase3': True}),
    ('no_competing',          {'disable_competing': True}),
    ('no_phase2',             {'disable_phase2': True}),
    ('no_physics_init',       {'disable_physics_init': True}),
]

CHECKPOINT = 'results/complete_ablation_checkpoint.json'
OUT_FILE = 'results/complete_ablation.json'

N_RUNS = 15  # match cross_llm/5run_stats main experiment


def main():
    state = json.load(open(CHECKPOINT)) if os.path.exists(CHECKPOINT) else {}
    t_start = time.time()

    total = len(CONDITIONS) * len(CIRCUITS_15) * N_RUNS
    done_initial = sum(1 for v in state.values() if v.get('done'))
    print(f'Starting: {done_initial}/{total} cells already done')
    done = done_initial

    for cond_name, flags in CONDITIONS:
        print(f'\n{"="*60}')
        print(f'CONDITION: {cond_name}  flags={flags}')
        print('='*60)
        for circuit in CIRCUITS_15:
            for run_idx in range(N_RUNS):
                key = f'{cond_name}/{circuit}/run{run_idx}'
                if key in state and state[key].get('done'):
                    continue

                print(f'\n--- [{done+1}/{total}] {circuit}/run{run_idx} ({cond_name}) ---')
                t0 = time.time()
                try:
                    r = run_sizing_agent(
                        circuit, max_sims=50, use_llm=True, reasoning_mode='llm', verbose=False, **flags,
                    )
                    dt = time.time() - t0
                    met = r.get('all_met', False)
                    score = r.get('best_score', 0)
                    sims = r.get('sim_count', 0)
                    calls = r.get('llm_calls', 0)
                    state[key] = {
                        'done': True, 'met': met, 'score': round(score, 4),
                        'sims': sims, 'llm_calls': calls, 'time_s': round(dt, 1),
                    }
                    print(f'  met={met} score={score:.3f} sims={sims} llm={calls} time={dt:.0f}s')
                except Exception as e:
                    dt = time.time() - t0
                    print(f'  ERROR: {e}')
                    import traceback; traceback.print_exc(limit=2)
                    state[key] = {'done': False, 'error': str(e), 'time_s': dt}

                done += 1
                json.dump(state, open(CHECKPOINT, 'w'), indent=2)
                elapsed = (time.time() - t_start) / 60
                eta = elapsed * (total - done) / max(done - done_initial, 1)
                print(f'  [elapsed {elapsed:.1f}m  eta ~{eta:.0f}m]')

    aggregate(state)


def aggregate(state):
    """Aggregate per-cell met counts across N_RUNS, plus per-condition summary."""
    import statistics as _stats
    per_cell = {}
    for cond_name, _ in CONDITIONS:
        per_cell[cond_name] = {}
        for c in CIRCUITS_15:
            runs = [state.get(f'{cond_name}/{c}/run{i}', {}) for i in range(N_RUNS)]
            done = [r for r in runs if r.get('done')]
            if not done:
                per_cell[cond_name][c] = None
                continue
            met_count = sum(1 for r in done if r.get('met'))
            per_cell[cond_name][c] = {
                'met_count': met_count,
                'n_runs': len(done),
                'pass_at_1': done[0].get('met') if done else False,
                'pass_at_15': met_count > 0,
                'avg_score': round(sum(r.get('score', 0) for r in done) / len(done), 4),
                'avg_sims':  round(sum(r.get('sims', 0) for r in done) / len(done), 1),
                'total_llm': sum(r.get('llm_calls', 0) for r in done),
            }

    # Per-condition headline: met_count is sum of per-cell met_counts (out of 25*15=375)
    summary = {}
    for cond_name, _ in CONDITIONS:
        cells = [per_cell[cond_name][c] for c in CIRCUITS_15 if per_cell[cond_name][c]]
        total_met = sum(c['met_count'] for c in cells)
        max_met = len(cells) * N_RUNS
        # Per-circuit Pass@1 (Chen et al. unbiased estimator equivalent for k=1 is met_count/n)
        circuits_passed = sum(1 for c in cells if c['pass_at_15'])  # circuits met at least once
        avg_sims = _stats.mean(c['avg_sims'] for c in cells) if cells else 0
        total_llm = sum(c['total_llm'] for c in cells)
        summary[cond_name] = {
            'total_met': f'{total_met}/{max_met}',
            'pct': total_met / max_met * 100 if max_met else 0,
            'circuits_with_any_pass': f'{circuits_passed}/{len(cells)}',
            'total_llm_calls': total_llm,
            'avg_sims_per_run': round(avg_sims, 1),
        }

    json.dump({
        'n_runs': N_RUNS,
        'circuits': CIRCUITS_15,
        'summary': summary,
        'per_cell': per_cell,
    }, open(OUT_FILE, 'w'), indent=2)

    print('\n\n' + '='*72)
    print(f'COMPLETE ABLATION SUMMARY  (n={N_RUNS} runs/cell)')
    print('='*72)
    for cond_name, s in summary.items():
        print(f'  {cond_name:18s}: {s["total_met"]:>9s}  ({s["pct"]:.1f}%)  '
              f'circuits any-pass {s["circuits_with_any_pass"]:>5s}  '
              f'{s["total_llm_calls"]:5d} LLM calls  avg {s["avg_sims_per_run"]:5.1f} sims/run')


if __name__ == '__main__':
    main()
