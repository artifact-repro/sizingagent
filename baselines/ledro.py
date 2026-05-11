"""LEDRO Baseline — LLM-Enhanced Design-space Reduction for Optimization.

Reference: Kochar et al., "LEDRO", DAC 2025, arXiv 2411.12930

Method:
1. Calibration: Random/LHS sampling → simulate → get top-k reference designs
2. LLM narrows parameter ranges based on reference designs + domain knowledge
3. TuRBO (Trust Region BO) optimizes within narrowed space
4. Iterate: if improvement → positive feedback; else → LLM explores different region
"""
import json
import numpy as np
from benchmark.sim_wrapper import simulate, check_specs, compute_fom, compute_score, get_circuit_info
from utils.llm_client import llm_query_json, get_llm_call_count, reset_llm_call_count

try:
    from sklearn.gaussian_process import GaussianProcessRegressor
    from sklearn.gaussian_process.kernels import Matern
    from scipy.stats import norm
    HAS_GP = True
except ImportError:
    HAS_GP = False


SYSTEM_PROMPT = """You are an expert analog IC designer. Your task is to narrow the search space for circuit parameter optimization.

You will be given:
- Circuit description with full parameter ranges
- Target specifications
- Top reference designs from previous exploration
- Feedback on whether the previous narrowed ranges were helpful

Based on your understanding of analog circuit design, suggest TIGHTER parameter ranges
that are more likely to contain the optimal design. Each range should be a subset of the original range.

Key principles:
- Look at trends in the top designs to identify promising parameter regions
- Consider device physics: gm/Id tradeoffs, gain-bandwidth product, phase margin
- If previous narrowing didn't help, try a DIFFERENT region of the design space

Respond with a JSON object where each key is a parameter name and the value is [new_min, new_max]."""


def _lhs_sample(param_info, n_samples):
    """Latin Hypercube Sampling."""
    n_params = len(param_info)
    samples = []
    for i in range(n_params):
        perm = np.random.permutation(n_samples)
        samples.append((perm + np.random.uniform(0, 1, n_samples)) / n_samples)
    samples = np.array(samples).T  # (n_samples, n_params)

    designs = []
    for row in samples:
        params = {}
        for j, p in enumerate(param_info):
            params[p["name"]] = p["min"] + row[j] * (p["max"] - p["min"])
        designs.append(params)
    return designs


def _turbo_optimize(circuit_name, param_info, ranges, n_sims, existing_data=None):
    """Simplified TuRBO: Trust Region BO within given ranges.

    Uses GP-BO with a trust region that shrinks/grows based on progress.
    """
    dim = len(param_info)

    # Initialize trust region
    tr_length = 0.8  # fraction of range
    tr_min_length = 0.01
    tr_center = np.array([0.5] * dim)  # center of normalized space
    success_count = 0
    fail_count = 0
    success_tol = 3
    fail_tol = dim

    X_all = []
    y_all = []
    best_score = 0.0
    best_params = None
    best_results = None
    sims_used = 0

    # Incorporate existing data
    if existing_data:
        for d in existing_data:
            x = _normalize(d["params"], param_info, ranges)
            X_all.append(x)
            y_all.append(d["score"])

    # Initial random samples within trust region
    n_init = min(5, n_sims)
    for _ in range(n_init):
        x = np.clip(tr_center + np.random.uniform(-tr_length/2, tr_length/2, dim), 0, 1)
        params = _denormalize(x, param_info, ranges)
        results = simulate(circuit_name, params.copy())
        sims_used += 1

        if "error" not in results:
            score = compute_score(circuit_name, results)
            X_all.append(x)
            y_all.append(score)
            if score > best_score:
                best_score = score
                best_params = params.copy()
                best_results = {k: v for k, v in results.items() if k != "_raw"}
                tr_center = x.copy()

    # BO iterations
    import warnings as _w
    while sims_used < n_sims:
        if not HAS_GP or len(X_all) < 3:
            # Random within trust region
            x = np.clip(tr_center + np.random.uniform(-tr_length/2, tr_length/2, dim), 0, 1)
        else:
            X_arr = np.array(X_all)
            y_arr = np.array(y_all)
            try:
                with _w.catch_warnings():
                    _w.simplefilter("ignore")
                    gp = GaussianProcessRegressor(
                        kernel=Matern(nu=2.5), alpha=1e-4, normalize_y=True,
                        n_restarts_optimizer=2
                    )
                    gp.fit(X_arr, y_arr)

                # Sample within trust region
                n_rand = 500
                X_cand = np.clip(
                    tr_center + np.random.uniform(-tr_length/2, tr_length/2, (n_rand, dim)),
                    0, 1
                )
                mu, sigma = gp.predict(X_cand, return_std=True)
                best_y = np.max(y_arr)
                z = (mu - best_y) / (sigma + 1e-10)
                ei = (mu - best_y) * norm.cdf(z) + sigma * norm.pdf(z)
                ei[sigma < 1e-10] = 0
                x = X_cand[np.argmax(ei)]
            except Exception:
                # GP fit failed, fall back to random
                x = np.clip(tr_center + np.random.uniform(-tr_length/2, tr_length/2, dim), 0, 1)

        params = _denormalize(x, param_info, ranges)
        results = simulate(circuit_name, params.copy())
        sims_used += 1

        if "error" not in results:
            score = compute_score(circuit_name, results)
            X_all.append(x)
            y_all.append(score)

            if score > best_score:
                best_score = score
                best_params = params.copy()
                best_results = {k: v for k, v in results.items() if k != "_raw"}
                tr_center = x.copy()
                success_count += 1
                fail_count = 0
            else:
                fail_count += 1
                success_count = 0

            # Adjust trust region
            if success_count >= success_tol:
                tr_length = min(tr_length * 2, 1.0)
                success_count = 0
            elif fail_count >= fail_tol:
                tr_length = max(tr_length / 2, tr_min_length)
                fail_count = 0

    return best_params, best_results, best_score, sims_used


def _normalize(params, param_info, ranges):
    arr = []
    for p in param_info:
        lo, hi = ranges[p["name"]]
        val = params.get(p["name"], (lo + hi) / 2)
        arr.append(np.clip((val - lo) / (hi - lo + 1e-30), 0, 1))
    return np.array(arr)


def _denormalize(x, param_info, ranges):
    params = {}
    for i, p in enumerate(param_info):
        lo, hi = ranges[p["name"]]
        params[p["name"]] = lo + x[i] * (hi - lo)
    return params


def _llm_narrow_ranges(circuit_info, current_ranges, top_designs, feedback=None):
    """Ask LLM to narrow parameter ranges."""
    lines = [
        f"## Circuit: {circuit_info['name']}",
        f"Description: {circuit_info.get('description', '')}",
        f"VDD = {circuit_info.get('vdd', 1.8)}V\n",
        "## Current Parameter Ranges:",
    ]
    for p in circuit_info["parameters"]:
        lo, hi = current_ranges[p["name"]]
        orig_lo, orig_hi = p["min"], p["max"]
        lines.append(f"  {p['name']}: [{lo:.3e}, {hi:.3e}] (original: [{orig_lo:.2e}, {orig_hi:.2e}])")

    lines.append("\n## Target Specifications:")
    for s in circuit_info["specs"]:
        lines.append(f"  {s['name']}: {s['direction']} target {s['target']} {s.get('unit', '')}")

    if top_designs:
        lines.append(f"\n## Top {len(top_designs)} reference designs:")
        for i, d in enumerate(top_designs):
            met = "ALL SPECS MET" if d.get("specs_met") else "not all met"
            lines.append(f"\n### Design {i+1} (score={d['score']:.4f}, {met}):")
            for name, val in d["params"].items():
                lines.append(f"  {name} = {val:.4e}")
            for name, val in d["results"].items():
                if isinstance(val, float):
                    lines.append(f"  {name} = {val:.4f}")

    if feedback:
        lines.append(f"\n## Feedback: {feedback}")

    lines.append("\nNarrow EACH parameter range. Output JSON: {\"W1\": [min, max], \"L1\": [min, max], ...}")
    lines.append("Each new range must be within the original parameter bounds.")
    lines.append("Make the ranges about 30-50% of the current range, centered on the most promising region.")

    response = llm_query_json(SYSTEM_PROMPT, "\n".join(lines))
    if "error" in response:
        return current_ranges

    new_ranges = {}
    for p in circuit_info["parameters"]:
        name = p["name"]
        if name in response and isinstance(response[name], list) and len(response[name]) == 2:
            try:
                lo = max(float(response[name][0]), p["min"])
                hi = min(float(response[name][1]), p["max"])
                if hi > lo:
                    new_ranges[name] = (lo, hi)
                else:
                    new_ranges[name] = current_ranges[name]
            except (ValueError, TypeError):
                new_ranges[name] = current_ranges[name]
        else:
            new_ranges[name] = current_ranges[name]
    return new_ranges


def run_ledro(
    circuit_name: str,
    max_sims: int = 300,
    n_calib: int = 30,
    n_llm_rounds: int = 5,
    top_k: int = 5,
    verbose: bool = True,
) -> dict:
    circuit_info = get_circuit_info(circuit_name)
    if circuit_info is None:
        return {"error": f"Circuit '{circuit_name}' not found"}

    param_info = circuit_info["parameters"]
    total_sims = 0
    all_designs = []
    best_score = 0.0
    reset_llm_call_count()
    best_fom = 0.0
    best_params = None
    best_results = None

    # Initial ranges
    ranges = {p["name"]: (p["min"], p["max"]) for p in param_info}

    if verbose:
        print(f"\n{'='*60}")
        print(f"LEDRO — {circuit_name}")
        print(f"{'='*60}")

    # Phase 1: Calibration — LHS sampling
    if verbose:
        print(f"\n--- Phase 1: Calibration ({n_calib} LHS samples) ---")

    calib_designs = _lhs_sample(param_info, n_calib)
    for params in calib_designs:
        results = simulate(circuit_name, params.copy())
        total_sims += 1
        if "error" not in results:
            score = compute_score(circuit_name, results)
            fom = compute_fom(circuit_name, results)
            spec_check = check_specs(circuit_name, results)
            clean = {k: v for k, v in results.items() if k != "_raw"}
            record = {"params": params.copy(), "results": clean, "score": score, "fom": fom, "specs_met": spec_check["met"]}
            all_designs.append(record)
            if score > best_score:
                best_score, best_fom, best_params, best_results = score, fom, params.copy(), clean

    if verbose:
        print(f"  Calibration done. Best score={best_score:.4f}")

    # Phase 2: LLM-guided search space reduction + TuRBO
    sims_per_round = (max_sims - total_sims) // n_llm_rounds
    prev_best = best_score

    for round_idx in range(n_llm_rounds):
        if total_sims >= max_sims:
            break

        if verbose:
            print(f"\n--- Round {round_idx+1}/{n_llm_rounds} (sims={total_sims}) ---")

        # Get top-k designs
        sorted_designs = sorted(all_designs, key=lambda d: d["score"], reverse=True)
        top_designs = sorted_designs[:top_k]

        # Feedback
        if round_idx == 0:
            feedback = None
        elif best_score > prev_best:
            feedback = f"Previous narrowing HELPED — score improved from {prev_best:.4f} to {best_score:.4f}. Continue in this direction."
        else:
            feedback = f"Previous narrowing did NOT help — score stuck at {best_score:.4f}. Try a DIFFERENT region of parameter space."

        prev_best = best_score

        # LLM narrows ranges
        try:
            new_ranges = _llm_narrow_ranges(circuit_info, ranges, top_designs, feedback)
            ranges = new_ranges
            if verbose:
                for name, (lo, hi) in ranges.items():
                    print(f"  {name}: [{lo:.3e}, {hi:.3e}]")
        except Exception as e:
            if verbose:
                print(f"  LLM range narrowing failed: {e}")

        # TuRBO within narrowed ranges
        n_turbo = min(sims_per_round, max_sims - total_sims)
        if n_turbo <= 0:
            break

        turbo_best_params, turbo_best_results, turbo_best_score, sims_used = _turbo_optimize(
            circuit_name, param_info, ranges, n_turbo,
            existing_data=sorted_designs[:10]
        )
        total_sims += sims_used

        if turbo_best_score > best_score:
            best_score = turbo_best_score
            best_params = turbo_best_params
            best_results = turbo_best_results
            best_fom = compute_fom(circuit_name, {**turbo_best_results, "_raw": {}})
            all_designs.append({
                "params": turbo_best_params, "results": turbo_best_results,
                "score": turbo_best_score, "fom": best_fom, "specs_met": False
            })

        if verbose:
            print(f"  TuRBO: {sims_used} sims, best_score={turbo_best_score:.4f}, overall={best_score:.4f}")

    best_specs = check_specs(circuit_name, {**best_results, "_raw": {}}) if best_results else {"met": False}

    if verbose:
        print(f"\n{'='*60}")
        print(f"LEDRO Results — {circuit_name}")
        print(f"  Total simulations: {total_sims}")
        print(f"  Best score: {best_score:.4f}, Best FoM: {best_fom:.4f}")
        print(f"  Specs met: {best_specs.get('met', False)}")
        if best_params:
            print(f"  Best params: {json.dumps({k: f'{v:.3e}' for k, v in best_params.items()})}")
        if best_results:
            print(f"  Best results: {json.dumps({k: f'{v:.3f}' if isinstance(v, float) else v for k, v in best_results.items()})}")
        print(f"{'='*60}\n")

    return {
        "method": "ledro",
        "circuit": circuit_name,
        "best_params": best_params,
        "best_results": best_results,
        "best_fom": best_fom,
        "best_score": best_score,
        "specs_met": best_specs.get("met", False),
        "total_sims": total_sims,
        "llm_calls": get_llm_call_count(),
        "history": all_designs,
    }


if __name__ == "__main__":
    result = run_ledro("five_transistor_ota", max_sims=50, n_calib=15, n_llm_rounds=3, verbose=True)
