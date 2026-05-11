"""Traditional optimization baselines (no LLM).

GA: Genetic Algorithm
BO: Bayesian Optimization (Gaussian Process)

These are included for comparison with LLM-based methods.
They use 0 LLM tokens but typically need more simulations.
"""

import json
import os
import random
import math
import numpy as np
from typing import Dict, List, Tuple

from benchmark.sim_wrapper import (
    simulate, check_specs, compute_score, _find_circuit_dir
)


def run_ga(circuit_name: str, max_sims: int = 50,
           pop_size: int = 10, mutation_rate: float = 0.3,
           verbose: bool = True, seed: int = None) -> dict:
    """Genetic Algorithm baseline.

    Simple real-coded GA with tournament selection, crossover, and mutation.
    """
    if seed is not None:
        random.seed(seed)
    circuit_dir = _find_circuit_dir(circuit_name)
    with open(os.path.join(circuit_dir, "config.json")) as f:
        config = json.load(f)

    param_defs = config["parameters"]
    param_names = [p["name"] for p in param_defs]
    bounds = [(p["min"], p["max"]) for p in param_defs]
    n_params = len(param_names)

    def random_individual():
        return [random.uniform(lo, hi) for lo, hi in bounds]

    def to_params(individual):
        return {name: val for name, val in zip(param_names, individual)}

    def evaluate(individual):
        params = to_params(individual)
        results = simulate(circuit_name, params)
        if results is None:
            return 0.0, {}, False
        score = compute_score(circuit_name, results)
        met = check_specs(circuit_name, results)["met"]
        return score, results, met

    def crossover(p1, p2):
        child = []
        for i in range(n_params):
            alpha = random.random()
            val = alpha * p1[i] + (1 - alpha) * p2[i]
            val = max(bounds[i][0], min(bounds[i][1], val))
            child.append(val)
        return child

    def mutate(ind):
        for i in range(n_params):
            if random.random() < mutation_rate:
                lo, hi = bounds[i]
                if lo > 0:
                    # Log-space mutation
                    log_val = math.log10(ind[i])
                    log_range = math.log10(hi) - math.log10(lo)
                    log_val += random.gauss(0, log_range * 0.1)
                    ind[i] = max(lo, min(hi, 10 ** log_val))
                else:
                    ind[i] = random.uniform(lo, hi)
        return ind

    # Initialize population
    population = [random_individual() for _ in range(pop_size)]
    best_score = -1
    best_params = None
    best_results = None
    all_met = False
    sim_count = 0

    # Evaluate initial population
    fitness = []
    for ind in population:
        if sim_count >= max_sims:
            break
        score, results, met = evaluate(ind)
        sim_count += 1
        fitness.append(score)
        if score > best_score:
            best_score = score
            best_params = to_params(ind)
            best_results = results
            all_met = met

    # Evolution loop
    while sim_count < max_sims:
        new_pop = []
        for _ in range(pop_size):
            if sim_count >= max_sims:
                break
            # Tournament selection
            i1, i2 = random.sample(range(len(population)), 2)
            p1 = population[i1] if fitness[i1] > fitness[i2] else population[i2]
            i3, i4 = random.sample(range(len(population)), 2)
            p2 = population[i3] if fitness[i3] > fitness[i4] else population[i4]
            # Crossover + mutation
            child = mutate(crossover(p1, p2))
            score, results, met = evaluate(child)
            sim_count += 1
            new_pop.append(child)
            if score > best_score:
                best_score = score
                best_params = to_params(child)
                best_results = results
                all_met = met

        # Replace population
        population = new_pop
        fitness = []
        for ind in population:
            params = to_params(ind)
            results = simulate(circuit_name, params)
            if results:
                fitness.append(compute_score(circuit_name, results))
            else:
                fitness.append(0)
            # Don't count these re-evaluations against budget
            # (in practice you'd cache, here we just recompute)

    return {
        "best_params": best_params or {},
        "best_results": best_results or {},
        "best_score": best_score,
        "all_met": all_met,
        "sim_count": sim_count,
        "llm_calls": 0,
        "method": "GA",
    }


def run_bo(circuit_name: str, max_sims: int = 50, n_init: int = 10,
           verbose: bool = True, seed: int = None) -> dict:
    """Bayesian Optimization baseline (Gaussian Process).

    Uses sklearn's GP with Expected Improvement acquisition.
    """
    from sklearn.gaussian_process import GaussianProcessRegressor
    from sklearn.gaussian_process.kernels import Matern
    import warnings
    warnings.filterwarnings("ignore")

    if seed is not None:
        random.seed(seed)
        np.random.seed(seed)

    circuit_dir = _find_circuit_dir(circuit_name)
    with open(os.path.join(circuit_dir, "config.json")) as f:
        config = json.load(f)

    param_defs = config["parameters"]
    param_names = [p["name"] for p in param_defs]
    n_params = len(param_names)

    # Use log-space for parameters (all positive)
    log_bounds = []
    for p in param_defs:
        lo = max(p["min"], 1e-15)
        hi = max(p["max"], 1e-14)
        log_bounds.append((math.log10(lo), math.log10(hi)))
    log_bounds = np.array(log_bounds)

    def to_params(x_log):
        vals = [10 ** x for x in x_log]
        return {name: max(param_defs[i]["min"], min(param_defs[i]["max"], val))
                for i, (name, val) in enumerate(zip(param_names, vals))}

    def evaluate(x_log):
        params = to_params(x_log)
        results = simulate(circuit_name, params, timeout=30)
        if results is None:
            return 0.0, {}, False
        score = compute_score(circuit_name, results)
        met = check_specs(circuit_name, results)["met"]
        return score, results, met

    # Latin Hypercube initial sampling
    X = []
    y = []
    best_score = -1
    best_params = None
    best_results = None
    all_met = False
    sim_count = 0

    for _ in range(min(n_init, max_sims)):
        x = [random.uniform(lo, hi) for lo, hi in log_bounds]
        score, results, met = evaluate(x)
        sim_count += 1
        X.append(x)
        y.append(score)
        if score > best_score:
            best_score = score
            best_params = to_params(x)
            best_results = results
            all_met = met

    X = np.array(X)
    y = np.array(y)

    # BO loop
    gp = GaussianProcessRegressor(
        kernel=Matern(nu=2.5),
        n_restarts_optimizer=2,
        alpha=1e-6,
    )

    while sim_count < max_sims:
        try:
            gp.fit(X, y)
        except Exception:
            # GP fit failed, fall back to random
            x_next = [random.uniform(lo, hi) for lo, hi in log_bounds]
            score, results, met = evaluate(x_next)
            sim_count += 1
            X = np.vstack([X, x_next])
            y = np.append(y, score)
            if score > best_score:
                best_score = score
                best_params = to_params(x_next)
                best_results = results
                all_met = met
            continue

        # Expected Improvement acquisition
        best_so_far = y.max()
        best_x = None
        best_ei = -1

        for _ in range(200):  # random candidate search
            x_cand = [random.uniform(lo, hi) for lo, hi in log_bounds]
            mu, sigma = gp.predict([x_cand], return_std=True)
            if sigma[0] < 1e-10:
                continue
            z = (mu[0] - best_so_far) / sigma[0]
            # EI = sigma * (z*Phi(z) + phi(z))
            from scipy.stats import norm
            ei = sigma[0] * (z * norm.cdf(z) + norm.pdf(z))
            if ei > best_ei:
                best_ei = ei
                best_x = x_cand

        if best_x is None:
            best_x = [random.uniform(lo, hi) for lo, hi in log_bounds]

        score, results, met = evaluate(best_x)
        sim_count += 1
        X = np.vstack([X, best_x])
        y = np.append(y, score)

        if score > best_score:
            best_score = score
            best_params = to_params(best_x)
            best_results = results
            all_met = met

    return {
        "best_params": best_params or {},
        "best_results": best_results or {},
        "best_score": best_score,
        "all_met": all_met,
        "sim_count": sim_count,
        "llm_calls": 0,
        "method": "BO",
    }
