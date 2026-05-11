"""Quick validation: run SRA-rule on all circuits with minimal budget.

Usage: python run_quick_test.py
Expected runtime: ~30 seconds
"""
import sys
import os
import time

sys.path.insert(0, os.path.dirname(__file__))
if sys.platform == "win32":
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')

from agent.sizing_agent import SizingReasoningAgent

CIRCUITS = [
    'current_mirror', 'common_source_amp', 'differential_pair', 'cascode_current_mirror',
    'diode_load_amp', 'wilson_current_mirror',
    'five_transistor_ota', 'two_stage_miller_ota', 'telescopic_ota',
    'pmos_ota', 'ring_oscillator_3stage', 'source_follower',
    'folded_cascode_ota', 'ldo_regulator', 'three_stage_ota',
]

def main():
    t0 = time.time()
    total = 0
    failed = []

    print(f"Quick test: {len(CIRCUITS)} circuits, budget=10")
    print(f"{'Circuit':<25} {'Score':>7} {'Sims':>5} {'Met':>5}")
    print("-" * 45)

    for c in CIRCUITS:
        agent = SizingReasoningAgent(verbose=False)
        r = agent.size(c, max_sims=10, reasoning_mode='rule')
        met = r['all_met']
        total += int(met)
        status = 'MET' if met else 'no'
        print(f"{c:<25} {r['best_score']:>7.3f} {r['sim_count']:>5} {status:>5}")
        if not met:
            failed.append(c)

    dt = time.time() - t0
    print(f"\nResult: {total}/{len(CIRCUITS)} met in {dt:.1f}s")
    if failed:
        print(f"Failed: {', '.join(failed)}")
    return total >= len(CIRCUITS) - 2  # Allow up to 2 failures with budget=10


if __name__ == '__main__':
    ok = main()
    sys.exit(0 if ok else 1)
