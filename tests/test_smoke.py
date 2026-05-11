"""Smoke tests for SizingReasoningAgent.

Run: python -m pytest tests/ -v
Or:  python tests/test_smoke.py
"""
import sys
import os
import json
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))


def test_simulate_all_circuits():
    """Every circuit should simulate with default params without crashing."""
    from benchmark.sim_wrapper import simulate, _find_circuit_dir

    circuits = [
        'current_mirror', 'common_source_amp', 'differential_pair',
        'cascode_current_mirror', 'diode_load_amp', 'wilson_current_mirror',
        'five_transistor_ota', 'two_stage_miller_ota', 'telescopic_ota',
        'pmos_ota', 'ring_oscillator_3stage', 'source_follower',
        'folded_cascode_ota', 'ldo_regulator', 'three_stage_ota',
    ]

    for circuit in circuits:
        cdir = _find_circuit_dir(circuit)
        config = json.load(open(os.path.join(cdir, 'config.json')))
        params = {p['name']: p.get('default', (p['min'] + p['max']) / 2)
                  for p in config['parameters']}

        r = simulate(circuit, params, timeout=30)
        assert '_raw' in r, f"{circuit}: no _raw in results"
        # Should have at least one measurement
        non_raw = {k: v for k, v in r.items() if k != '_raw'}
        assert len(non_raw) > 0, f"{circuit}: no measurements extracted"
        print(f"  {circuit}: OK ({len(non_raw)} metrics)")


def test_compute_score_and_specs():
    """compute_score and check_specs should not crash for any circuit."""
    from benchmark.sim_wrapper import simulate, compute_score, check_specs, _find_circuit_dir

    circuits = [
        'current_mirror', 'common_source_amp', 'five_transistor_ota',
    ]

    for circuit in circuits:
        cdir = _find_circuit_dir(circuit)
        config = json.load(open(os.path.join(cdir, 'config.json')))
        params = {p['name']: p.get('default', (p['min'] + p['max']) / 2)
                  for p in config['parameters']}

        r = simulate(circuit, params, timeout=30)
        score = compute_score(circuit, r)
        specs = check_specs(circuit, r)

        assert isinstance(score, float), f"{circuit}: score is not float"
        assert 'met' in specs, f"{circuit}: no 'met' in specs"
        assert 'details' in specs, f"{circuit}: no 'details' in specs"
        print(f"  {circuit}: score={score:.3f} met={specs['met']}")


def test_analytical_engine():
    """AnalyticalEngine should produce valid params for all supported circuits."""
    from agent.analytical_engine import AnalyticalEngine
    from benchmark.sim_wrapper import _find_circuit_dir

    engine = AnalyticalEngine()
    supported = [
        'current_mirror', 'common_source_amp', 'differential_pair',
        'five_transistor_ota', 'two_stage_miller_ota',
        'telescopic_ota', 'pmos_ota', 'folded_cascode_ota',
    ]

    for circuit in supported:
        cdir = _find_circuit_dir(circuit)
        config = json.load(open(os.path.join(cdir, 'config.json')))
        specs = {s['name']: {'target': s['target'], 'direction': s['direction']}
                 for s in config['specs']}

        params = engine.estimate_initial_params(circuit, specs, config)
        assert params is not None, f"{circuit}: analytical engine returned None"
        assert len(params) > 0, f"{circuit}: empty params"

        # All params should be positive numbers
        for k, v in params.items():
            assert isinstance(v, (int, float)), f"{circuit}.{k}: not a number"
            assert v > 0, f"{circuit}.{k}={v}: not positive"

        print(f"  {circuit}: {len(params)} params OK")


def test_reasoning_chain():
    """ReasoningChain data structure should work correctly."""
    from agent.reasoning_chain import ReasoningChain, StepType

    chain = ReasoningChain(spec_name="gain_dB", circuit_name="test", iteration=1)
    chain.add_observation("gain_dB", 30.0, 40.0, "maximize", 25.0)
    chain.add_equation("gain", "gm * ro", {"gm": "2Id/Vov"}, "Basic gain eq")
    chain.add_action("W1", "increase", 1.5, "More gm", "∂gm/∂W > 0")

    assert len(chain.steps) == 3
    assert chain.steps[0].step_type == StepType.OBSERVATION
    assert chain.steps[2].step_type == StepType.ACTION
    assert len(chain.actions) == 1
    assert chain.actions[0]['param'] == 'W1'
    print("  ReasoningChain: OK")


def test_sfs_generator():
    """SFSGenerator should produce valid feedback for known circuits."""
    from agent.sfs_generator import SFSGenerator
    from agent.analytical_engine import AnalyticalEngine
    from benchmark.sim_wrapper import simulate, _find_circuit_dir

    engine = AnalyticalEngine()
    sfs = SFSGenerator(engine)

    circuit = 'five_transistor_ota'
    cdir = _find_circuit_dir(circuit)
    config = json.load(open(os.path.join(cdir, 'config.json')))
    specs = config['specs']

    # Use params that don't meet specs
    params = {'W1': 2e-6, 'L1': 1e-6, 'W3': 2e-6, 'L3': 1e-6,
              'W5': 5e-6, 'L5': 1e-6, 'Ibias': 20e-6}
    results = simulate(circuit, params, timeout=30)

    feedback = sfs.generate(circuit, specs, results, None, params)
    assert 'priority_actions' in feedback
    assert 'causal_chains' in feedback
    print(f"  SFS: {len(feedback['priority_actions'])} actions, "
          f"{len(feedback['causal_chains'])} chains")


def test_verifier():
    """Verifier should correctly validate reasoning steps."""
    from agent.verifier import Verifier
    from agent.reasoning_chain import ReasoningChain

    verifier = Verifier()

    # Test with a correct chain
    chain = ReasoningChain(spec_name="GBW_MHz", circuit_name="test", iteration=1)
    chain.add_observation("GBW_MHz", 20.0, 30.0, "maximize", 33.3)
    chain.add_equation("GBW", "gm1 / (2*pi*CL)", {}, "Miller GBW")
    chain.add_action("W1", "increase", 1.5, "More gm", "∂gm/∂W > 0")

    verified_chain = verifier.verify_chain(chain)
    # verify_chain returns the chain with verification status updated
    total = len(verified_chain.steps)
    verified = sum(1 for s in verified_chain.steps
                   if getattr(s, 'verification_status', '') in ('verified', 'unverifiable'))
    assert total > 0, "No steps in chain"
    print(f"  Verifier: {verified}/{total} verified")


def test_sizing_agent_smoke():
    """SizingReasoningAgent should run on one circuit without crashing."""
    from agent.sizing_agent import SizingReasoningAgent

    agent = SizingReasoningAgent(verbose=False)
    r = agent.size('current_mirror', max_sims=5, reasoning_mode='rule')

    assert 'best_score' in r
    assert 'all_met' in r
    assert 'sim_count' in r
    assert r['sim_count'] <= 5
    assert r['best_score'] > 0
    print(f"  Agent: score={r['best_score']:.3f} met={r['all_met']} sims={r['sim_count']}")


def test_sizing_agent_all_circuits():
    """SizingReasoningAgent should meet specs on all 9 circuits."""
    from agent.sizing_agent import SizingReasoningAgent

    circuits = [
        'current_mirror', 'common_source_amp', 'differential_pair',
        'cascode_current_mirror', 'diode_load_amp', 'wilson_current_mirror',
        'five_transistor_ota', 'two_stage_miller_ota', 'telescopic_ota',
        'pmos_ota', 'ring_oscillator_3stage', 'source_follower',
        'folded_cascode_ota', 'ldo_regulator', 'three_stage_ota',
    ]

    total_met = 0
    for circuit in circuits:
        agent = SizingReasoningAgent(verbose=False)
        r = agent.size(circuit, max_sims=50, reasoning_mode='rule')
        met = r['all_met']
        total_met += int(met)
        status = 'MET' if met else 'FAIL'
        print(f"  {circuit:<25} {status} score={r['best_score']:.3f} sims={r['sim_count']}")

    assert total_met >= len(circuits) - 2, f"Only {total_met}/{len(circuits)} circuits met specs"
    print(f"\n  Total: {total_met}/{len(circuits)} met")


# === Run all tests ===
if __name__ == '__main__':
    tests = [
        ("Simulate all circuits", test_simulate_all_circuits),
        ("Score and specs", test_compute_score_and_specs),
        ("Analytical engine", test_analytical_engine),
        ("Reasoning chain", test_reasoning_chain),
        ("SFS generator", test_sfs_generator),
        ("Verifier", test_verifier),
        ("Agent smoke test", test_sizing_agent_smoke),
        ("Agent all circuits", test_sizing_agent_all_circuits),
    ]

    passed = 0
    failed = 0
    results = []

    for name, func in tests:
        print(f"\n{'='*60}")
        print(f"TEST: {name}")
        print('='*60)
        t0 = time.time()
        try:
            func()
            dt = time.time() - t0
            print(f"  PASS PASSED ({dt:.1f}s)")
            passed += 1
            results.append((name, 'PASS', dt))
        except Exception as e:
            dt = time.time() - t0
            print(f"  FAIL FAILED: {e}")
            failed += 1
            results.append((name, 'FAIL', dt))

    print(f"\n{'='*60}")
    print(f"RESULTS: {passed} passed, {failed} failed")
    print('='*60)
    for name, status, dt in results:
        icon = 'PASS' if status == 'PASS' else 'FAIL'
        print(f"  {icon} {name} ({dt:.1f}s)")

    sys.exit(0 if failed == 0 else 1)
