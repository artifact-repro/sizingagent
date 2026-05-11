"""AutoSizer Baseline — Dual-loop LLM + Adaptive Optimization.

Reference: Yu et al., "AutoSizer", arXiv 2602.02849, 2026

Method (4 Agents + dual loop):
- Circuit Understanding Agent: analyzes topology, identifies functional blocks
- Search-Space Decision Agent: sets parameter ranges and priorities
- Optimization Orchestration Agent: selects optimization algorithm (LHS/BO/GA/SA)
- Evaluation & Feedback Agent: diagnoses convergence issues, boundary saturation

Inner loop: run optimizer within fixed search space
Outer loop (max 3 rounds): LLM analyzes bottleneck → adjusts search space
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


# --- Agent prompts ---

UNDERSTANDING_PROMPT = """You are the Circuit Understanding Agent. Analyze the given circuit and provide:
1. Topology identification (what type of circuit is this?)
2. Functional blocks (differential pair, current mirror, load, etc.)
3. Key design tradeoffs (gain vs bandwidth, speed vs power, etc.)
4. Parameter sensitivity analysis (which parameters most affect which specs)

Respond with a JSON object with keys: "topology", "blocks", "tradeoffs", "sensitivity"."""

SEARCH_SPACE_PROMPT = """You are the Search-Space Decision Agent. Based on circuit analysis and optimization feedback,
determine the parameter search space.

You will receive:
- Circuit description and full parameter ranges
- Circuit analysis from the Understanding Agent
- Optimization results and feedback from previous rounds (if any)

Respond with a JSON object where each key is a parameter name and value is [min, max].
Also include a "priority" key mapping parameter names to importance scores (1-10)."""

ORCHESTRATION_PROMPT = """You are the Optimization Orchestration Agent. Select the best optimization algorithm
for the current situation.

Available algorithms:
- "lhs": Latin Hypercube Sampling (good for initial exploration)
- "bo": Bayesian Optimization with GP (good for exploitation with few samples)
- "random": Random search (fallback)

Consider: how many simulations remain, current convergence state, design space complexity.

Respond with JSON: {"algorithm": "bo", "reason": "..."}"""

FEEDBACK_PROMPT = """You are the Evaluation & Feedback Agent. Analyze optimization results and diagnose issues.

You will receive the optimization history with parameter values and performance metrics.
Identify:
1. Convergence status: is the optimizer making progress?
2. Boundary saturation: are optimal parameters hitting range boundaries?
3. Spec bottleneck: which spec is hardest to meet?
4. Recommended action: continue, expand ranges, shift ranges, or restart

Respond with JSON: {"converged": bool, "saturated_params": [...], "bottleneck_spec": "...", "action": "...", "suggestion": "..."}"""


def _lhs_sample(param_info, ranges, n):
    """LHS within given ranges."""
    dim = len(param_info)
    samples = []
    for i in range(dim):
        perm = np.random.permutation(n)
        samples.append((perm + np.random.uniform(0, 1, n)) / n)
    samples = np.array(samples).T

    designs = []
    for row in samples:
        params = {}
        for j, p in enumerate(param_info):
            lo, hi = ranges[p["name"]]
            params[p["name"]] = lo + row[j] * (hi - lo)
        designs.append(params)
    return designs


def _bo_optimize(circuit_name, param_info, ranges, n_sims, existing_X=None, existing_y=None):
    """GP-BO optimization within ranges."""
    dim = len(param_info)
    X_all = list(existing_X) if existing_X is not None else []
    y_all = list(existing_y) if existing_y is not None else []
    best_score = max(y_all) if y_all else 0.0
    best_params = None
    best_results = None
    sims_used = 0

    # Initial samples if no existing data
    if len(X_all) < 3:
        n_init = min(5, n_sims)
        for _ in range(n_init):
            x = np.random.uniform(0, 1, dim)
            params = _denorm(x, param_info, ranges)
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

    while sims_used < n_sims:
        if HAS_GP and len(X_all) >= 3:
            X_arr = np.array(X_all)
            y_arr = np.array(y_all)
            gp = GaussianProcessRegressor(kernel=Matern(nu=2.5), alpha=1e-6, normalize_y=True)
            gp.fit(X_arr, y_arr)
            X_cand = np.random.uniform(0, 1, (500, dim))
            mu, sigma = gp.predict(X_cand, return_std=True)
            best_y = np.max(y_arr)
            z = (mu - best_y) / (sigma + 1e-10)
            ei = (mu - best_y) * norm.cdf(z) + sigma * norm.pdf(z)
            ei[sigma < 1e-10] = 0
            x = X_cand[np.argmax(ei)]
        else:
            x = np.random.uniform(0, 1, dim)

        params = _denorm(x, param_info, ranges)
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

    return best_params, best_results, best_score, sims_used, X_all, y_all


def _denorm(x, param_info, ranges):
    params = {}
    for i, p in enumerate(param_info):
        lo, hi = ranges[p["name"]]
        params[p["name"]] = lo + x[i] * (hi - lo)
    return params


def _norm(params, param_info, ranges):
    arr = []
    for p in param_info:
        lo, hi = ranges[p["name"]]
        arr.append(np.clip((params.get(p["name"], (lo+hi)/2) - lo) / (hi - lo + 1e-30), 0, 1))
    return np.array(arr)


def _detect_saturation(designs, param_info, ranges, threshold=0.05):
    """Detect parameters whose best values are near range boundaries."""
    if not designs:
        return []
    top = sorted(designs, key=lambda d: d["score"], reverse=True)[:5]
    saturated = []
    for p in param_info:
        lo, hi = ranges[p["name"]]
        span = hi - lo
        vals = [d["params"][p["name"]] for d in top if p["name"] in d["params"]]
        if vals:
            avg = np.mean(vals)
            if (avg - lo) / span < threshold or (hi - avg) / span < threshold:
                saturated.append(p["name"])
    return saturated


def run_autosizer(
    circuit_name: str,
    max_sims: int = 300,
    max_outer_loops: int = 3,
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
        print(f"AutoSizer — {circuit_name}")
        print(f"{'='*60}")

    # Agent 1: Circuit Understanding (one-time)
    if verbose:
        print(f"\n--- Circuit Understanding Agent ---")

    understanding_prompt = f"""Circuit: {circuit_info['name']}
Description: {circuit_info.get('description', '')}
VDD = {circuit_info.get('vdd', 1.8)}V
Parameters: {json.dumps([{"name": p["name"], "desc": p.get('description', '')} for p in param_info])}
Specs: {json.dumps([{"name": s["name"], "target": s["target"], "dir": s["direction"]} for s in circuit_info["specs"]])}"""

    try:
        understanding = llm_query_json(UNDERSTANDING_PROMPT, understanding_prompt)
        if verbose and "topology" in understanding:
            print(f"  Topology: {understanding.get('topology', 'unknown')}")
    except Exception:
        understanding = {"topology": "OTA", "blocks": [], "tradeoffs": [], "sensitivity": {}}

    # Outer loop
    X_accum, y_accum = [], []

    for outer in range(max_outer_loops):
        if total_sims >= max_sims:
            break

        remaining = max_sims - total_sims
        if verbose:
            print(f"\n--- Outer Loop {outer+1}/{max_outer_loops} ({remaining} sims remaining) ---")

        # Agent 2: Search Space Decision
        ss_prompt = f"""Circuit analysis: {json.dumps(understanding)}
Current ranges: {json.dumps({k: list(v) for k, v in ranges.items()})}
Specs: {json.dumps([{"name": s["name"], "target": s["target"], "dir": s["direction"]} for s in circuit_info["specs"]])}
Full parameter info: {json.dumps([{"name": p["name"], "min": p["min"], "max": p["max"], "desc": p.get('description', '')} for p in param_info])}"""

        if all_designs:
            top5 = sorted(all_designs, key=lambda d: d["score"], reverse=True)[:5]
            ss_prompt += f"\nTop designs: {json.dumps([{'params': d['params'], 'results': d['results'], 'score': d['score']} for d in top5], default=str)}"
            saturated = _detect_saturation(all_designs, param_info, ranges)
            if saturated:
                ss_prompt += f"\nSaturated parameters (at range boundary): {saturated}"

        try:
            ss_response = llm_query_json(SEARCH_SPACE_PROMPT, ss_prompt)
            for p in param_info:
                name = p["name"]
                if name in ss_response and isinstance(ss_response[name], list) and len(ss_response[name]) == 2:
                    try:
                        lo = max(float(ss_response[name][0]), p["min"])
                        hi = min(float(ss_response[name][1]), p["max"])
                        if hi > lo:
                            ranges[name] = (lo, hi)
                    except (ValueError, TypeError):
                        pass
            if verbose:
                for name, (lo, hi) in ranges.items():
                    print(f"  {name}: [{lo:.3e}, {hi:.3e}]")
        except Exception as e:
            if verbose:
                print(f"  Search space agent failed: {e}")

        # Agent 3: Orchestration — select algorithm
        orch_prompt = f"""Remaining simulations: {remaining}
Outer loop: {outer+1}/{max_outer_loops}
Total designs evaluated: {len(all_designs)}
Best score so far: {best_score:.4f}
Has GP support: {HAS_GP}"""

        algo = "bo"
        try:
            orch_response = llm_query_json(ORCHESTRATION_PROMPT, orch_prompt)
            algo = orch_response.get("algorithm", "bo")
            if verbose:
                print(f"  Algorithm: {algo} — {orch_response.get('reason', '')}")
        except Exception:
            pass

        # Inner loop: run optimization
        inner_budget = remaining // max(1, max_outer_loops - outer)

        if algo == "lhs":
            designs = _lhs_sample(param_info, ranges, inner_budget)
            for params in designs:
                if total_sims >= max_sims:
                    break
                results = simulate(circuit_name, params.copy())
                total_sims += 1
                if "error" not in results:
                    score = compute_score(circuit_name, results)
                    fom = compute_fom(circuit_name, results)
                    spec_check = check_specs(circuit_name, results)
                    clean = {k: v for k, v in results.items() if k != "_raw"}
                    x = _norm(params, param_info, ranges)
                    X_accum.append(x)
                    y_accum.append(score)
                    all_designs.append({"params": params.copy(), "results": clean, "score": score, "fom": fom, "specs_met": spec_check["met"]})
                    if score > best_score:
                        best_score, best_fom, best_params, best_results = score, fom, params.copy(), clean
        else:
            # BO (default)
            bp, br, bs, used, X_accum, y_accum = _bo_optimize(
                circuit_name, param_info, ranges, inner_budget,
                existing_X=X_accum if X_accum else None,
                existing_y=y_accum if y_accum else None,
            )
            total_sims += used
            if bs > best_score and bp:
                best_score = bs
                best_params = bp
                best_results = br
                best_fom = compute_fom(circuit_name, {**br, "_raw": {}})

            # Record for feedback
            if bp:
                spec_check = check_specs(circuit_name, {**br, "_raw": {}})
                all_designs.append({"params": bp, "results": br, "score": bs, "fom": best_fom, "specs_met": spec_check["met"]})

        if verbose:
            print(f"  Inner loop done. Best score={best_score:.4f}, sims={total_sims}")

        # Agent 4: Feedback — diagnose and decide
        if outer < max_outer_loops - 1 and total_sims < max_sims:
            fb_prompt = f"""Best score: {best_score:.4f}
Total simulations: {total_sims}
Remaining: {max_sims - total_sims}
Best results: {json.dumps(best_results, default=str) if best_results else 'None'}
Specs: {json.dumps([{"name": s["name"], "target": s["target"], "dir": s["direction"]} for s in circuit_info["specs"]])}
Current ranges: {json.dumps({k: list(v) for k, v in ranges.items()})}"""

            saturated = _detect_saturation(all_designs, param_info, ranges)
            if saturated:
                fb_prompt += f"\nBoundary-saturated params: {saturated}"

            try:
                feedback = llm_query_json(FEEDBACK_PROMPT, fb_prompt)
                if verbose:
                    print(f"  Feedback: {feedback.get('action', 'continue')} — {feedback.get('suggestion', '')}")
                # Apply feedback to ranges if needed
                if feedback.get("action") == "expand" and feedback.get("saturated_params"):
                    for pname in feedback["saturated_params"]:
                        for p in param_info:
                            if p["name"] == pname:
                                ranges[pname] = (p["min"], p["max"])
            except Exception:
                pass

    best_specs = check_specs(circuit_name, {**best_results, "_raw": {}}) if best_results else {"met": False}

    if verbose:
        print(f"\n{'='*60}")
        print(f"AutoSizer Results — {circuit_name}")
        print(f"  Total simulations: {total_sims}")
        print(f"  Best score: {best_score:.4f}, Best FoM: {best_fom:.4f}")
        print(f"  Specs met: {best_specs.get('met', False)}")
        if best_params:
            print(f"  Best params: {json.dumps({k: f'{v:.3e}' for k, v in best_params.items()})}")
        if best_results:
            print(f"  Best results: {json.dumps({k: f'{v:.3f}' if isinstance(v, float) else v for k, v in best_results.items()})}")
        print(f"{'='*60}\n")

    return {
        "method": "autosizer",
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
    result = run_autosizer("five_transistor_ota", max_sims=50, max_outer_loops=2, verbose=True)
