"""EEsizer Baseline — LLM direct parameter tuning.

Reference: Liu et al., "EEsizer", arXiv 2504.11497, 2025

Method: The simplest LLM-based sizing approach.
1. LLM analyzes the circuit netlist and specs
2. LLM proposes initial parameters
3. Iterative loop: simulate → feed results to LLM → LLM adjusts parameters
4. No optimizer, no history memory beyond current round

Per AutoSizer paper re-implementation: 10 rounds × 30 candidates/round = 300 sim budget.
Our simplified version: up to `max_iters` rounds, 1 candidate per round (pure sequential).
"""
import json
import time
from benchmark.sim_wrapper import simulate, check_specs, compute_fom, compute_score, get_circuit_info
from utils.llm_client import llm_query_json, get_llm_call_count, reset_llm_call_count


SYSTEM_PROMPT = """You are an expert analog IC designer specializing in transistor sizing.
You will be given a SPICE circuit description, target specifications, and simulation results.
Your task is to suggest transistor sizes (W, L) and bias current to meet all specs simultaneously.

Key analog design principles:
- Increasing W/L ratio increases gm (transconductance) → higher gain and GBW
- Increasing L increases output resistance ro → higher gain, but reduces speed
- Increasing Ibias increases gm (gm = 2*Id/Vov) → higher GBW, but increases power
- GBW ≈ gm / (2π·CL), gain ≈ gm·ro
- Phase margin depends on non-dominant pole location; wider PMOS load helps
- Power = VDD × total current ≈ VDD × 2 × Ibias for a 5T OTA

Always respond with a JSON object containing the parameter values. Example:
{"W1": 5e-6, "L1": 0.5e-6, "W3": 10e-6, "L3": 0.5e-6, "W5": 10e-6, "L5": 1e-6, "Ibias": 50e-6}
"""


def build_user_prompt(circuit_info: dict, params: dict, results: dict, spec_check: dict, iteration: int) -> str:
    """Build the user prompt for the LLM with current state."""
    lines = []
    lines.append(f"## Circuit: {circuit_info['name']}")
    lines.append(f"Description: {circuit_info.get('description', '')}")
    lines.append(f"VDD = {circuit_info.get('vdd', 1.8)}V")
    lines.append("")

    # Parameter ranges
    lines.append("## Parameter Ranges:")
    for p in circuit_info["parameters"]:
        lines.append(f"  {p['name']}: [{p['min']:.2e}, {p['max']:.2e}] — {p.get('description', '')}")
    lines.append("")

    # Target specs
    lines.append("## Target Specifications:")
    for s in circuit_info["specs"]:
        lines.append(f"  {s['name']}: {s['direction']} target {s['target']} {s.get('unit', '')}")
    lines.append("")

    # Current state (skip on first iteration)
    if results and "error" not in results:
        lines.append(f"## Current Design (Iteration {iteration}):")
        lines.append("Parameters:")
        for name, val in params.items():
            lines.append(f"  {name} = {val:.4e}")
        lines.append("")
        lines.append("Simulation Results:")
        for name, detail in spec_check.get("details", {}).items():
            actual = detail.get("actual", "N/A")
            target = detail.get("target", "N/A")
            met = "✓" if detail.get("met") else "✗"
            direction = detail.get("direction", "")
            if isinstance(actual, float):
                lines.append(f"  {met} {name}: {actual:.4f} (target: {direction} {target})")
            else:
                lines.append(f"  {met} {name}: {actual} (target: {direction} {target})")
        lines.append("")
        lines.append("Analyze which specs are not met and adjust parameters accordingly.")
        lines.append("Focus on the most critical unmet spec first.")
    else:
        lines.append("## This is the first iteration. Propose a good initial design.")
        lines.append("Consider the parameter ranges and target specs carefully.")
        if results and "error" in results:
            lines.append(f"Note: Previous simulation failed with error: {results['error']}")

    lines.append("")
    lines.append("Respond with ONLY a JSON object containing the new parameter values.")
    lines.append("All values must be within the parameter ranges specified above.")

    return "\n".join(lines)


def run_eesizer(
    circuit_name: str,
    max_iters: int = 25,
    verbose: bool = True,
) -> dict:
    """Run the EEsizer baseline on a circuit.

    Args:
        circuit_name: Circuit identifier (e.g., "five_transistor_ota")
        max_iters: Maximum number of LLM iterations
        verbose: Print progress

    Returns:
        Dict with keys: best_params, best_results, best_fom, history, specs_met, total_sims
    """
    circuit_info = get_circuit_info(circuit_name)
    if circuit_info is None:
        return {"error": f"Circuit '{circuit_name}' not found"}

    # Track state
    reset_llm_call_count()
    history = []
    best_fom = 0.0
    best_score = 0.0
    best_params = None
    best_results = None
    best_specs_met = False
    total_sims = 0
    params = {}
    results = {}
    spec_check = {}

    if verbose:
        print(f"\n{'='*60}")
        print(f"EEsizer — {circuit_name}")
        print(f"{'='*60}")

    for iteration in range(1, max_iters + 1):
        # 1. Ask LLM for parameters
        user_prompt = build_user_prompt(circuit_info, params, results, spec_check, iteration)

        try:
            llm_response = llm_query_json(SYSTEM_PROMPT, user_prompt)
        except Exception as e:
            if verbose:
                print(f"  [Iter {iteration}] LLM error: {e}")
            continue

        if "error" in llm_response:
            if verbose:
                print(f"  [Iter {iteration}] LLM JSON parse failed")
            continue

        # Extract params from LLM response
        new_params = {}
        valid = True
        for p in circuit_info["parameters"]:
            name = p["name"]
            if name in llm_response:
                try:
                    val = float(llm_response[name])
                    new_params[name] = val
                except (ValueError, TypeError):
                    valid = False
                    break
            else:
                valid = False
                break

        if not valid:
            if verbose:
                print(f"  [Iter {iteration}] Invalid LLM response: missing params")
            continue

        params = new_params

        # 2. Simulate
        results = simulate(circuit_name, params.copy())
        total_sims += 1

        if "error" in results:
            if verbose:
                print(f"  [Iter {iteration}] Sim error: {results['error']}")
            history.append({"iteration": iteration, "params": params.copy(), "error": results["error"]})
            continue

        # 3. Check specs
        spec_check = check_specs(circuit_name, results)
        fom = compute_fom(circuit_name, results)
        score = compute_score(circuit_name, results)

        # 4. Track best (by score for balanced optimization)
        if score > best_score:
            best_score = score
            best_fom = fom
            best_params = params.copy()
            best_results = {k: v for k, v in results.items() if k != "_raw"}
            best_specs_met = spec_check["met"]

        record = {
            "iteration": iteration,
            "params": params.copy(),
            "results": {k: v for k, v in results.items() if k != "_raw"},
            "fom": fom,
            "specs_met": spec_check["met"],
        }
        history.append(record)

        if verbose:
            status = "MET" if spec_check["met"] else "not met"
            print(f"  [Iter {iteration:2d}] FoM={fom:.4f} ({status}) | ", end="")
            for name, detail in spec_check["details"].items():
                actual = detail.get("actual")
                if actual is not None:
                    print(f"{name}={actual:.2f} ", end="")
            print()

        # Log if specs met (but continue to find better solutions)
        if spec_check["met"] and verbose:
            print(f"    ^ All specs met!")

    if verbose:
        print(f"\n{'='*60}")
        print(f"EEsizer Results — {circuit_name}")
        print(f"  Total simulations: {total_sims}")
        print(f"  Best score: {best_score:.4f}, Best FoM: {best_fom:.4f}")
        print(f"  Specs met: {best_specs_met}")
        if best_params:
            print(f"  Best params: {json.dumps({k: f'{v:.3e}' for k, v in best_params.items()})}")
        if best_results:
            print(f"  Best results: {json.dumps({k: f'{v:.3f}' if isinstance(v, float) else v for k, v in best_results.items()})}")
        print(f"{'='*60}\n")

    return {
        "method": "eesizer",
        "circuit": circuit_name,
        "best_params": best_params,
        "best_results": best_results,
        "best_fom": best_fom,
        "best_score": best_score,
        "specs_met": best_specs_met,
        "total_sims": total_sims,
        "llm_calls": get_llm_call_count(),
        "history": history,
    }


if __name__ == "__main__":
    result = run_eesizer("five_transistor_ota", max_iters=25, verbose=True)
