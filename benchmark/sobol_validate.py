"""Sobol achievability validation for the 25-circuit sizing benchmark.

For each circuit:
  1. Generate N=256 quasi-random samples (Sobol sequence) over the
     parameter ranges declared in config.json. W/L parameters are sampled
     log-uniform; voltages, currents, resistors are sampled linearly.
  2. Simulate each sample via sim_wrapper.simulate (parallel).
  3. For each spec, record the Pareto-best value across all samples.
  4. Compute the fraction of samples that meet ALL specs simultaneously.
  5. Save to benchmark/circuits/{level}/{circuit}/sobol_validation.json.

Usage:
  python benchmark/sobol_validate.py                     # all 25, n=256
  python benchmark/sobol_validate.py --n 512             # more samples
  python benchmark/sobol_validate.py --circuits five_transistor_ota
  python benchmark/sobol_validate.py --workers 8 --n 64  # quick test

After all 25 finish, results/sobol_validation_all.json aggregates the
per-circuit summaries; the paper's Appendix C cites the resulting
Pareto-best and met-fraction numbers verbatim.

Requires: scipy>=1.7 for scipy.stats.qmc.Sobol.
"""
import os
import sys
import json
import argparse
import multiprocessing as mp
from typing import Dict, List, Any

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np
from scipy.stats import qmc

from benchmark.sim_wrapper import simulate, _find_circuit_dir, check_specs


def list_all_circuits() -> List[str]:
    """All 25 circuits in canonical order (matches main paper Table 2)."""
    out: List[str] = []
    base = os.path.join(os.path.dirname(__file__), "circuits")
    for level in ("easy", "medium", "hard"):
        d = os.path.join(base, level)
        if not os.path.isdir(d):
            continue
        for name in sorted(os.listdir(d)):
            if os.path.isdir(os.path.join(d, name)):
                out.append(name)
    return out


def gen_sobol_samples(config: Dict, n: int, seed: int = 42) -> List[Dict[str, float]]:
    """Sobol sequence over parameter ranges. W/L log-uniform; rest linear."""
    params = config["parameters"]
    d = len(params)
    sampler = qmc.Sobol(d=d, scramble=True, seed=seed)
    pts = sampler.random(n)  # shape (n, d) in [0, 1)
    samples: List[Dict[str, float]] = []
    for row in pts:
        s: Dict[str, float] = {}
        for i, p in enumerate(params):
            lo, hi = float(p["min"]), float(p["max"])
            name = p["name"]
            # Log-uniform for transistor sizes (W, L, plus W_*, L_*)
            if name == "W" or name == "L" or name.startswith("W") or name.startswith("L"):
                if lo > 0 and hi > 0:
                    s[name] = float(np.exp(np.log(lo) + row[i] * (np.log(hi) - np.log(lo))))
                else:
                    s[name] = lo + row[i] * (hi - lo)
            else:
                # Linear for voltages, currents, resistors
                s[name] = lo + row[i] * (hi - lo)
        samples.append(s)
    return samples


def _run_one(args):
    circuit, params, timeout = args
    try:
        r = simulate(circuit, params, timeout=timeout)
    except Exception as e:
        r = {"error": str(e)}
    return r


def _meets_all(results: Dict, specs: List[Dict]) -> bool:
    for spec in specs:
        name = spec["name"]
        target = spec["target"]
        actual = results.get(name)
        if actual is None:
            return False
        if spec["direction"] == "maximize":
            if actual < target:
                return False
        else:
            if actual > target:
                return False
    return True


def _update_pareto(pareto: Dict[str, float], spec: Dict, actual: float) -> None:
    name = spec["name"]
    if spec["direction"] == "maximize":
        pareto[name] = max(pareto.get(name, -1e30), actual)
    else:
        pareto[name] = min(pareto.get(name, 1e30), actual)


def validate_circuit(circuit: str, n: int, workers: int, timeout: int) -> Dict[str, Any]:
    cdir = _find_circuit_dir(circuit)
    if cdir is None:
        return {"circuit": circuit, "error": "not found"}
    with open(os.path.join(cdir, "config.json"), encoding="utf-8") as f:
        config = json.load(f)

    samples = gen_sobol_samples(config, n)
    print(f"  [{circuit}] {n} samples, {workers} workers, timeout={timeout}s")

    sim_args = [(circuit, s, timeout) for s in samples]
    if workers > 1:
        with mp.Pool(workers) as pool:
            results = pool.map(_run_one, sim_args)
    else:
        results = [_run_one(a) for a in sim_args]

    pareto: Dict[str, float] = {}
    valid_count = 0
    error_count = 0
    all_met_count = 0

    for r in results:
        if not r or "error" in r:
            error_count += 1
            continue
        valid_count += 1
        for spec in config["specs"]:
            actual = r.get(spec["name"])
            if actual is None:
                continue
            try:
                _update_pareto(pareto, spec, float(actual))
            except (TypeError, ValueError):
                continue
        if _meets_all(r, config["specs"]):
            all_met_count += 1

    summary = {
        "circuit": circuit,
        "n_samples": n,
        "valid_samples": valid_count,
        "errored_samples": error_count,
        "per_spec_pareto_best": {k: float(v) for k, v in pareto.items()},
        "spec_targets": {s["name"]: {"target": s["target"], "direction": s["direction"]}
                         for s in config["specs"]},
        "samples_meeting_all_specs": all_met_count,
        "all_met_fraction": (all_met_count / valid_count) if valid_count else 0.0,
    }

    save_path = os.path.join(cdir, "sobol_validation.json")
    with open(save_path, "w") as f:
        json.dump(summary, f, indent=2)
    return summary


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=256, help="samples per circuit")
    ap.add_argument("--circuits", nargs="*", default=None,
                    help="specific circuits (default: all 25)")
    ap.add_argument("--workers", type=int, default=12, help="parallel ngspice processes")
    ap.add_argument("--timeout", type=int, default=30, help="per-sim timeout sec")
    ap.add_argument("--skip-existing", action="store_true",
                    help="skip circuits that already have sobol_validation.json")
    args = ap.parse_args()

    circuits = args.circuits if args.circuits else list_all_circuits()
    print(f"Sobol validation: {len(circuits)} circuits × {args.n} samples × "
          f"{args.workers} workers (timeout={args.timeout}s)\n")

    aggregate = {}
    for c in circuits:
        cdir = _find_circuit_dir(c)
        sval = os.path.join(cdir, "sobol_validation.json") if cdir else None
        if args.skip_existing and sval and os.path.exists(sval):
            with open(sval) as f:
                aggregate[c] = json.load(f)
            print(f"  [{c}] skipped (already validated)")
            continue
        out = validate_circuit(c, n=args.n, workers=args.workers, timeout=args.timeout)
        aggregate[c] = out
        if "error" not in out:
            frac = out["all_met_fraction"] * 100
            print(f"    {out['samples_meeting_all_specs']}/{out['valid_samples']} "
                  f"meet all specs ({frac:.1f}%); errored={out['errored_samples']}")
            print(f"    Pareto best: {out['per_spec_pareto_best']}")
        else:
            print(f"    ERROR: {out['error']}")

    os.makedirs("results", exist_ok=True)
    with open("results/sobol_validation_all.json", "w") as f:
        json.dump(aggregate, f, indent=2)

    print("\n=== aggregate ===")
    for c, s in aggregate.items():
        if "error" in s:
            print(f"  {c:<28} ERROR")
            continue
        frac = s["all_met_fraction"] * 100
        print(f"  {c:<28} {s['samples_meeting_all_specs']:>3}/{s['valid_samples']:>3} "
              f"({frac:>5.1f}%) errored={s['errored_samples']}")


if __name__ == "__main__":
    main()
