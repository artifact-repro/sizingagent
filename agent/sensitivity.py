"""Auto-generated sensitivity analysis for any circuit.

Replaces hand-written CAUSALITY_TABLE with data-driven sensitivity.
For each parameter, perturb ±delta and measure effect on each spec.
Result: a sensitivity matrix that works for ANY circuit without hand-coding.
"""

import json
import os
from typing import Dict, Optional, Tuple

from benchmark.sim_wrapper import simulate, compute_score, _find_circuit_dir


def compute_sensitivity(
    circuit_name: str,
    params: Dict[str, float],
    delta: float = 0.2,
    timeout: int = 30,
    base_results: dict = None,
    method: str = "forward",
) -> Dict[str, Dict[str, float]]:
    """Compute sensitivity matrix: ∂spec/∂param (normalized).

    Args:
        circuit_name: circuit to analyze
        params: base parameter values
        delta: perturbation fraction (0.2 = ±20%)
        timeout: ngspice timeout per sim
        base_results: reuse Phase 1 results (saves 1 sim)
        method: "forward" (N sims) or "central" (2N sims)

    Returns:
        {param_name: {spec_name: sensitivity_value}}
        Positive = increasing param increases spec
        Negative = increasing param decreases spec
    """
    # Reuse base results from Phase 1 if provided
    if base_results is None:
        base_results = simulate(circuit_name, params, timeout=timeout)
    if base_results is None:
        return {}

    spec_names = [k for k in base_results if k != '_raw' and base_results[k] is not None]

    sensitivity = {}

    for param_name, param_value in params.items():
        if param_value <= 0:
            continue

        sensitivity[param_name] = {}

        # High perturbation (always needed)
        params_high = dict(params)
        params_high[param_name] = param_value * (1 + delta)
        results_high = simulate(circuit_name, params_high, timeout=timeout)

        if method == "central":
            # Central difference: more accurate, costs 2N sims
            params_low = dict(params)
            params_low[param_name] = param_value * (1 - delta)
            results_low = simulate(circuit_name, params_low, timeout=timeout)
        else:
            results_low = None  # Forward difference: only N sims

        for spec in spec_names:
            base_val = base_results.get(spec)
            high_val = results_high.get(spec) if results_high else None

            if base_val is None or high_val is None:
                sensitivity[param_name][spec] = 0.0
                continue

            if abs(base_val) < 1e-12:
                sensitivity[param_name][spec] = 0.0
                continue

            if method == "central" and results_low is not None:
                low_val = results_low.get(spec)
                if low_val is not None:
                    sens = (high_val - low_val) / (2 * delta) / abs(base_val)
                else:
                    sens = (high_val - base_val) / delta / abs(base_val)
            else:
                # Forward difference: (high - base) / delta
                sens = (high_val - base_val) / delta / abs(base_val)

            sensitivity[param_name][spec] = round(sens, 4)

    return sensitivity


def sensitivity_to_causality(
    sensitivity: Dict[str, Dict[str, float]],
    threshold: float = 0.05,
) -> Dict[Tuple[str, str], int]:
    """Convert sensitivity matrix to causality table.

    Args:
        sensitivity: from compute_sensitivity()
        threshold: below this, effect is considered zero

    Returns:
        {(spec_name, param_name): +1/0/-1}
    """
    causality = {}
    for param, specs in sensitivity.items():
        # Strip trailing digits: W1 → W, L3 → L
        base_param = param.rstrip("0123456789")
        for spec, value in specs.items():
            key = (spec, base_param)
            if abs(value) < threshold:
                causality[key] = 0
            elif value > 0:
                causality[key] = +1
            else:
                causality[key] = -1
            # Also store with full param name
            causality[(spec, param)] = causality[key]
    return causality


def compute_action_factor(
    sensitivity: Dict[str, Dict[str, float]],
    param: str,
    spec: str,
    gap_fraction: float,
    max_factor: float = 3.0,
    min_factor: float = 1.05,
) -> float:
    """Compute how much to change param based on sensitivity and gap.

    If GBW is 50% below target and ∂GBW/∂W = +0.37,
    then W needs to increase by 50% / 0.37 ≈ 135% → factor = 2.35

    Args:
        sensitivity: from compute_sensitivity()
        param: which parameter to adjust
        spec: which spec we're trying to improve
        gap_fraction: how far we are from target (e.g., 0.5 = 50% below)
        max_factor: cap to prevent extreme changes
        min_factor: minimum change to make progress

    Returns:
        multiplicative factor (>1 for increase, <1 for decrease)
    """
    sens = sensitivity.get(param, {}).get(spec, 0)

    if abs(sens) < 0.01:
        # No significant sensitivity, use default
        return 1.2

    # factor = 1 + gap / sensitivity
    # e.g., gap=0.5, sens=0.37 → factor = 1 + 0.5/0.37 = 2.35
    raw_factor = 1.0 + abs(gap_fraction) / abs(sens)

    # Clamp
    factor = max(min_factor, min(raw_factor, max_factor))

    return round(factor, 3)


def verify_equation_by_simulation(
    circuit_name: str,
    params: Dict[str, float],
    equation_lhs: str,
    equation_predict: float,
    tolerance: float = 0.3,
    timeout: int = 30,
) -> Tuple[bool, float, str]:
    """Verify an LLM-proposed equation by comparing with simulation.

    Args:
        circuit_name: circuit name
        params: current parameters
        equation_lhs: which spec the equation predicts (e.g., "GBW_MHz")
        equation_predict: LLM's computed value from the equation
        tolerance: max acceptable relative error (0.3 = 30%)
        timeout: ngspice timeout

    Returns:
        (is_valid, actual_value, detail_message)
    """
    results = simulate(circuit_name, params, timeout=timeout)
    if results is None:
        return False, 0.0, "Simulation failed"

    # Find matching spec
    actual = None
    for key in results:
        if key == '_raw':
            continue
        if equation_lhs.lower().replace("_", "") in key.lower().replace("_", ""):
            actual = results[key]
            break

    if actual is None:
        return False, 0.0, f"Spec '{equation_lhs}' not found in results"

    if abs(actual) < 1e-12:
        if abs(equation_predict) < 1e-12:
            return True, actual, "Both near zero"
        return False, actual, f"Actual ≈ 0 but predicted {equation_predict:.4g}"

    rel_error = abs(equation_predict - actual) / abs(actual)

    if rel_error <= tolerance:
        return True, actual, (
            f"Equation valid: predicted={equation_predict:.4g}, "
            f"actual={actual:.4g}, error={rel_error*100:.1f}%"
        )
    else:
        return False, actual, (
            f"Equation INVALID: predicted={equation_predict:.4g}, "
            f"actual={actual:.4g}, error={rel_error*100:.1f}% > {tolerance*100:.0f}%"
        )
