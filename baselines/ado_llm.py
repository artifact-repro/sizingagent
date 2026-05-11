"""ADO-LLM Baseline — Bayesian Optimization + LLM parallel proposals.

Reference: Yin et al., "ADO-LLM", arXiv 2406.18770, 2024

Method:
1. LLM generates 5 initial design points (zero-shot)
2. Each iteration: GP-BO proposes 4 candidates + LLM proposes 1 candidate
3. All 5 candidates simulated and added to data pool
4. Top-k designs used as in-context examples for LLM
5. Budget: 5 initial + 5×N iterations = 300 total sims
"""
import json
import numpy as np
from benchmark.sim_wrapper import simulate, check_specs, compute_fom, compute_score, get_circuit_info
from utils.llm_client import llm_query_json, get_llm_call_count, reset_llm_call_count

try:
    from sklearn.gaussian_process import GaussianProcessRegressor
    from sklearn.gaussian_process.kernels import Matern
    HAS_GP = True
except ImportError:
    HAS_GP = False


SYSTEM_PROMPT = """You are an expert analog IC designer. Your task is to propose transistor sizing parameters for a circuit.

You will be given:
- Circuit description and parameter ranges
- Target specifications
- Top-performing designs from previous iterations (if available)

Propose parameter values that you believe will achieve good performance.
Always respond with a JSON object containing parameter values."""


def _params_to_array(params: dict, param_info: list) -> np.ndarray:
    arr = []
    for p in param_info:
        val = params.get(p["name"], p["default"])
        normalized = (val - p["min"]) / (p["max"] - p["min"])
        arr.append(np.clip(normalized, 0, 1))
    return np.array(arr)


def _array_to_params(arr: np.ndarray, param_info: list) -> dict:
    params = {}
    for i, p in enumerate(param_info):
        val = arr[i] * (p["max"] - p["min"]) + p["min"]
        params[p["name"]] = np.clip(val, p["min"], p["max"])
    return params


def _bo_propose(X, y, n_candidates, param_info):
    if not HAS_GP or len(X) < 3:
        candidates = []
        for _ in range(n_candidates):
            arr = np.random.uniform(0, 1, len(param_info))
            candidates.append(_array_to_params(arr, param_info))
        return candidates

    kernel = Matern(nu=2.5)
    gp = GaussianProcessRegressor(kernel=kernel, alpha=1e-6, normalize_y=True)
    gp.fit(X, y)

    n_random = 1000
    X_rand = np.random.uniform(0, 1, (n_random, X.shape[1]))
    mu, sigma = gp.predict(X_rand, return_std=True)

    best_y = np.max(y)
    with np.errstate(divide='ignore', invalid='ignore'):
        z = (mu - best_y) / (sigma + 1e-10)
        from scipy.stats import norm
        ei = (mu - best_y) * norm.cdf(z) + sigma * norm.pdf(z)
        ei[sigma < 1e-10] = 0.0

    top_indices = np.argsort(-ei)[:n_candidates]
    return [_array_to_params(X_rand[idx], param_info) for idx in top_indices]


def _llm_propose(circuit_info, top_designs):
    lines = [
        f"## Circuit: {circuit_info['name']}",
        f"Description: {circuit_info.get('description', '')}",
        f"VDD = {circuit_info.get('vdd', 1.8)}V\n",
        "## Parameter Ranges:",
    ]
    for p in circuit_info["parameters"]:
        lines.append(f"  {p['name']}: [{p['min']:.2e}, {p['max']:.2e}] — {p.get('description', '')}")
    lines.append("\n## Target Specifications:")
    for s in circuit_info["specs"]:
        lines.append(f"  {s['name']}: {s['direction']} target {s['target']} {s.get('unit', '')}")

    if top_designs:
        lines.append(f"\n## Top {len(top_designs)} designs so far (sorted by score):")
        for i, d in enumerate(top_designs):
            lines.append(f"\n### Design {i+1} (score={d['score']:.4f}, FoM={d['fom']:.4f}):")
            lines.append("Parameters:")
            for name, val in d["params"].items():
                lines.append(f"  {name} = {val:.4e}")
            lines.append("Results:")
            for name, val in d["results"].items():
                if isinstance(val, float):
                    lines.append(f"  {name} = {val:.4f}")

    lines.append("\nPropose a NEW design that improves on the best designs above.")
    lines.append("Try to meet ALL target specs simultaneously — balance the tradeoffs.")
    lines.append("Respond with ONLY a JSON object of parameter values.")

    response = llm_query_json(SYSTEM_PROMPT, "\n".join(lines))
    params = {}
    for p in circuit_info["parameters"]:
        if p["name"] in response:
            try:
                params[p["name"]] = float(response[p["name"]])
            except (ValueError, TypeError):
                params[p["name"]] = p["default"]
        else:
            params[p["name"]] = p["default"]
    return params


def _eval_design(circuit_name, circuit_info, params):
    """Simulate and return (results_dict, score, fom, spec_check) or None on error."""
    results = simulate(circuit_name, params.copy())
    if "error" in results:
        return None
    fom = compute_fom(circuit_name, results)
    score = compute_score(circuit_name, results)
    spec_check = check_specs(circuit_name, results)
    clean = {k: v for k, v in results.items() if k != "_raw"}
    return clean, score, fom, spec_check


def run_ado_llm(
    circuit_name: str,
    max_sims: int = 300,
    n_initial: int = 5,
    n_bo: int = 4,
    top_k: int = 5,
    verbose: bool = True,
) -> dict:
    circuit_info = get_circuit_info(circuit_name)
    if circuit_info is None:
        return {"error": f"Circuit '{circuit_name}' not found"}

    param_info = circuit_info["parameters"]
    all_X, all_y, all_designs = [], [], []
    total_sims = 0
    best_score = 0.0
    reset_llm_call_count()
    best_fom = 0.0
    best_params = None
    best_results = None

    if verbose:
        print(f"\n{'='*60}")
        print(f"ADO-LLM — {circuit_name}")
        print(f"{'='*60}")
        print(f"\n--- Phase 1: LLM initial designs ({n_initial} points) ---")

    # Phase 1: LLM zero-shot
    init_prompt = f"## Circuit: {circuit_info['name']}\nDescription: {circuit_info.get('description', '')}\nVDD = {circuit_info.get('vdd', 1.8)}V\n\n## Parameter Ranges:\n"
    for p in param_info:
        init_prompt += f"  {p['name']}: [{p['min']:.2e}, {p['max']:.2e}] — {p.get('description', '')}\n"
    init_prompt += "\n## Target Specifications:\n"
    for s in circuit_info["specs"]:
        init_prompt += f"  {s['name']}: {s['direction']} target {s['target']} {s.get('unit', '')}\n"
    init_prompt += f"\nPropose {n_initial} different initial designs.\nRespond with a JSON array of {n_initial} objects, each with parameter values."

    try:
        init_response = llm_query_json(SYSTEM_PROMPT, init_prompt)
        initial_designs = init_response if isinstance(init_response, list) else [init_response] if isinstance(init_response, dict) and "error" not in init_response else []
    except Exception:
        initial_designs = []

    while len(initial_designs) < n_initial:
        initial_designs.append({p["name"]: np.random.uniform(p["min"], p["max"]) for p in param_info})

    for i, design in enumerate(initial_designs[:n_initial]):
        params = {}
        for p in param_info:
            try:
                params[p["name"]] = float(design.get(p["name"], p["default"]))
            except (ValueError, TypeError):
                params[p["name"]] = p["default"]

        ev = _eval_design(circuit_name, circuit_info, params)
        total_sims += 1
        if ev is None:
            continue
        clean, score, fom, spec_check = ev

        all_X.append(_params_to_array(params, param_info))
        all_y.append(score)
        all_designs.append({"params": params.copy(), "results": clean, "fom": fom, "score": score, "specs_met": spec_check["met"]})

        if score > best_score:
            best_score, best_fom, best_params, best_results = score, fom, params.copy(), clean

        if verbose:
            print(f"  Init {i+1}: score={score:.4f} FoM={fom:.4f} {'MET' if spec_check['met'] else 'not met'}")

    # Phase 2: BO + LLM iterations
    if verbose:
        print(f"\n--- Phase 2: BO + LLM iterations ---")

    iteration = 0
    while total_sims < max_sims:
        iteration += 1
        sorted_designs = sorted(all_designs, key=lambda d: d["score"], reverse=True)
        top_designs = sorted_designs[:top_k]

        X_arr = np.array(all_X) if all_X else np.empty((0, len(param_info)))
        y_arr = np.array(all_y) if all_y else np.empty(0)
        remaining = max_sims - total_sims
        n_bo_actual = min(n_bo, remaining - 1)
        if n_bo_actual < 0:
            break

        bo_candidates = _bo_propose(X_arr, y_arr, n_bo_actual, param_info)
        try:
            llm_candidate = _llm_propose(circuit_info, top_designs)
            candidates = bo_candidates + [llm_candidate]
        except Exception:
            candidates = bo_candidates

        batch_best = 0
        for c_params in candidates:
            if total_sims >= max_sims:
                break
            ev = _eval_design(circuit_name, circuit_info, c_params)
            total_sims += 1
            if ev is None:
                continue
            clean, score, fom, spec_check = ev

            all_X.append(_params_to_array(c_params, param_info))
            all_y.append(score)
            all_designs.append({"params": c_params.copy(), "results": clean, "fom": fom, "score": score, "specs_met": spec_check["met"]})

            if score > best_score:
                best_score, best_fom, best_params, best_results = score, fom, c_params.copy(), clean
            batch_best = max(batch_best, score)

        if verbose:
            print(f"  Iter {iteration:2d} (sims={total_sims:3d}): batch_best={batch_best:.4f}, overall_best={best_score:.4f}")

    best_specs = check_specs(circuit_name, {**best_results, "_raw": {}}) if best_results else {"met": False}

    if verbose:
        print(f"\n{'='*60}")
        print(f"ADO-LLM Results — {circuit_name}")
        print(f"  Total simulations: {total_sims}")
        print(f"  Best score: {best_score:.4f}, Best FoM: {best_fom:.4f}")
        print(f"  Specs met: {best_specs.get('met', False)}")
        if best_params:
            print(f"  Best params: {json.dumps({k: f'{v:.3e}' for k, v in best_params.items()})}")
        if best_results:
            print(f"  Best results: {json.dumps({k: f'{v:.3f}' if isinstance(v, float) else v for k, v in best_results.items()})}")
        print(f"{'='*60}\n")

    return {
        "method": "ado_llm",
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
    result = run_ado_llm("five_transistor_ota", max_sims=30, verbose=True)
