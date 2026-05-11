"""LLM-based Equation Derivation + gm/Id Sizing for ANY Topology.

The LLM analyzes the SPICE netlist and derives:
1. Circuit topology identification
2. Key equations for each spec
3. Target gm for each transistor + current allocation
4. Non-transistor parameters (Cc, Rz, resistors)

Then gm/Id lookup tables convert gm targets → W/L values.

This enables the agent to handle ANY circuit without handcoded models.

Usage:
    params = llm_derive_and_size("five_transistor_ota", llm_client, specs, config)
"""

import os
import json
import math
from typing import Dict, Optional

from benchmark.sim_wrapper import _find_circuit_dir


def llm_derive_and_size(circuit_name: str, llm_client, specs_dict: dict,
                        config: dict) -> Optional[dict]:
    """LLM derives equations + gm/Id LUT sizes devices. Drop-in replacement
    for AnalyticalEngine.estimate_initial_params().

    Returns dict of parameter values or None on failure.
    """
    circuit_dir = _find_circuit_dir(circuit_name)
    if circuit_dir is None:
        return None

    # Load template
    template_path = os.path.join(circuit_dir, "template.sp")
    with open(template_path, "r", encoding="utf-8", errors="replace") as f:
        template = f.read()

    # Build spec and param descriptions
    specs_desc = "\n".join(
        f"  - {s['name']}: target={s['target']}, direction={s['direction']}"
        for s in config["specs"]
    )
    params_list = [p["name"] for p in config["parameters"]]
    params_desc = "\n".join(
        f"  - {p['name']}: [{p['min']:.2e}, {p['max']:.2e}]"
        for p in config["parameters"]
    )

    # Identify which params are W/L (transistor sizing) vs others (Cc, Rz, Ibias, R)
    wl_params = [p for p in params_list if p.startswith("W") or p.startswith("L")]
    other_params = [p for p in params_list if p not in wl_params]

    vdd = config.get("vdd", 1.8)
    power_branches = config.get("power_branches", 2)

    prompt = f"""You are an expert analog circuit designer. Analyze this SPICE netlist on SKY130 130nm.

NETLIST:
{template[:2000]}

TARGET SPECS:
{specs_desc}

TUNABLE PARAMETERS (with allowed ranges):
{params_desc}

VDD = {vdd}V

TASK: Derive the circuit equations and compute initial parameter values.

CRITICAL: Start from the POWER BUDGET. This is the most common mistake.

Think step by step:
1. Identify the circuit topology and count how many current branches draw from VDD
2. **POWER FIRST**: Find the power spec target. Compute max total current: I_total = power_target / VDD.
   Then divide by number of branches to get Ibias. Use 70% of max (safety margin).
   Example: power<=500uW, VDD=1.8V, 2 branches → Ibias = 0.7 * 500e-6 / (2 * 1.8) = 97uA
3. Write the key small-signal equation for EACH spec
4. From target specs + the Ibias you computed, work backwards to find gm targets
5. Size transistors: gm = 2*Id/Vov, choose Vov=0.15V, then W/L = 2*Id/(mu_cox*Vov^2)
6. For minimize specs (power, Vout_min), ensure your values are WELL BELOW target, not at boundary

SKY130 device data:
  NMOS: mu_cox=222uA/V2, Vth=0.57V, lambda=0.083/V (at L=1um)
  PFET: mu_cox=47uA/V2, Vth=0.93V, lambda=0.04/V (at L=1um)
  gm = 2*Id/Vov, where Vov = Vgs - Vth (typically 0.1-0.2V for moderate inversion)
  W/L = 2*Id / (mu_cox * Vov^2)

Output ONLY this JSON:
{{
  "topology": "name of the circuit type",
  "equations": {{
    "spec_name": "equation string"
  }},
  "transistor_sizing": [
    {{
      "param_W": "W1",
      "param_L": "L1",
      "device_type": "nmos or pfet",
      "gm_target": 0.001,
      "Id_budget": 5e-05,
      "L_choice": 1e-06,
      "reasoning": "why this gm and Id"
    }}
  ],
  "other_params": {{
    "Ibias": 5e-05,
    "Cc": 2e-12
  }},
  "reasoning": "brief overall analysis"
}}

RULES:
- Every W and L parameter must appear in transistor_sizing
- Every non-W/L parameter must appear in other_params
- gm_target in Siemens (S), Id_budget in Amps (A), L_choice in meters (m)
- other_params values in SI units
- All values must be numbers, not strings
- SELF-CHECK before output: verify gm = 2*Id/Vov gives enough GBW = gm/(2*pi*CL)
- SELF-CHECK: verify total power = sum(branch_currents) * VDD < power_target
- Use shorter L (0.5um) for speed-critical devices, longer L (1-2um) for gain-critical
- Output ONLY the JSON"""

    system = "You are an expert analog circuit designer. Derive equations and size transistors. Output only JSON."

    response = llm_client.generate(prompt, system=system, json_mode=True, temperature=0.2)

    if not response or isinstance(response, str) or "error" in response:
        # Fallback: use simpler derive_equations
        return _fallback_derive(circuit_name, llm_client, specs_dict, config)

    # Build params dict
    params = {}
    param_ranges = {p["name"]: (p["min"], p["max"]) for p in config["parameters"]}

    # 1. Size transistors using gm/Id LUT (or equation fallback)
    transistor_sizing = response.get("transistor_sizing", [])
    for t in transistor_sizing:
        if not isinstance(t, dict):
            continue
        try:
            w_name = t.get("param_W", "")
            l_name = t.get("param_L", "")
            dev_type = t.get("device_type", "nmos")
            gm_target = float(t.get("gm_target", 0.5e-3))
            id_budget = float(t.get("Id_budget", 50e-6))
            l_choice = float(t.get("L_choice", 1e-6))

            # Try gm/Id LUT first
            W, L = _size_with_gmid(dev_type, gm_target, id_budget, l_choice)

            if w_name and w_name in param_ranges:
                lo, hi = param_ranges[w_name]
                params[w_name] = max(lo, min(hi, W))
            if l_name and l_name in param_ranges:
                lo, hi = param_ranges[l_name]
                params[l_name] = max(lo, min(hi, L))
        except (ValueError, TypeError, KeyError):
            continue

    # 2. Set other params (Ibias, Cc, Rz, R, etc.)
    other = response.get("other_params", {})
    if not isinstance(other, dict):
        other = {}
    for k, v in other.items():
        if k in param_ranges:
            try:
                v = float(v)
                lo, hi = param_ranges[k]
                params[k] = max(lo, min(hi, v))
            except (ValueError, TypeError):
                pass

    # 3. Fill missing params with defaults
    for p in config["parameters"]:
        if p["name"] not in params:
            params[p["name"]] = p.get("default", (p["min"] + p["max"]) / 2)

    return params


def _size_with_gmid(dev_type: str, gm_target: float, id_budget: float,
                    l: float = 1e-6) -> tuple:
    """Size transistor using gm/Id LUT if available, else equations.

    Returns: (W, L)
    """
    # Try gm/Id LUT
    try:
        from agent.gmid_lut import GmIdLUT
        lut = GmIdLUT()
        lut.build()
        w, l_out, _ = lut.size_transistor(dev_type, gm_target, id_budget, l)
        return w, l_out
    except Exception:
        pass

    # Fallback: equation-based sizing
    SKY130 = {
        "nmos": {"mu_cox": 222e-6, "vth": 0.57},
        "pfet": {"mu_cox": 47e-6, "vth": 0.93},
    }
    dev_key = "pfet" if "pfet" in dev_type or "pmos" in dev_type else "nmos"
    mu_cox = SKY130[dev_key]["mu_cox"]

    # gm = 2*Id/Vov → Vov = 2*Id/gm
    if gm_target <= 0:
        gm_target = 0.5e-3
    vov = 2 * id_budget / gm_target
    vov = max(0.05, min(vov, 0.4))

    # W/L = 2*Id / (mu_cox * Vov^2)
    wl = 2 * id_budget / (mu_cox * vov ** 2)
    w = wl * l
    w = max(0.42e-6, min(w, 100e-6))

    return w, l


def _fallback_derive(circuit_name: str, llm_client, specs_dict: dict,
                     config: dict) -> Optional[dict]:
    """Simpler fallback: just ask LLM for initial params directly."""
    circuit_dir = _find_circuit_dir(circuit_name)
    template_path = os.path.join(circuit_dir, "template.sp")
    with open(template_path, "r", encoding="utf-8", errors="replace") as f:
        template = f.read()

    params_desc = ", ".join(
        f"{p['name']}[{p['min']:.1e},{p['max']:.1e}]"
        for p in config["parameters"]
    )
    specs_desc = ", ".join(
        f"{s['name']}{'>=' if s['direction']=='maximize' else '<='}{s['target']}"
        for s in config["specs"]
    )

    prompt = f"""Analyze this analog circuit (SKY130) and suggest initial parameter values.

NETLIST (first 1000 chars):
{template[:1000]}

Specs: {specs_desc}
Params: {params_desc}

SKY130: NMOS Vth=0.57V mu_cox=222uA/V2. PFET |Vth|=0.93V mu_cox=47uA/V2. VDD=1.8V.

Output JSON: {{"params": {{{", ".join(f'"{p["name"]}": value' for p in config["parameters"])}}}}}
Values in SI units (meters, amps, farads). Output ONLY JSON."""

    response = llm_client.generate(prompt, system="Expert analog designer. Output JSON only.",
                                   json_mode=True, temperature=0.3)
    if not response or "error" in response:
        return None

    raw_params = response.get("params", response.get("initial_params", {}))
    if not raw_params:
        return None

    param_ranges = {p["name"]: (p["min"], p["max"]) for p in config["parameters"]}
    params = {}
    for p in config["parameters"]:
        name = p["name"]
        if name in raw_params:
            try:
                v = float(raw_params[name])
                lo, hi = param_ranges[name]
                params[name] = max(lo, min(hi, v))
            except (ValueError, TypeError):
                params[name] = p.get("default", (p["min"] + p["max"]) / 2)
        else:
            params[name] = p.get("default", (p["min"] + p["max"]) / 2)

    return params


# Keep backward compatibility
def derive_equations(circuit_name, llm_client, config=None):
    """Legacy API — now delegates to llm_derive_and_size."""
    if config is None:
        circuit_dir = _find_circuit_dir(circuit_name)
        with open(os.path.join(circuit_dir, "config.json")) as f:
            config = json.load(f)
    specs_dict = {s['name']: {'target': s['target'], 'direction': s['direction']}
                  for s in config['specs']}
    return {"initial_params": llm_derive_and_size(circuit_name, llm_client, specs_dict, config)}


def derive_and_estimate(circuit_name, llm_client, specs_dict, config):
    """Legacy API — drop-in replacement for AnalyticalEngine."""
    return llm_derive_and_size(circuit_name, llm_client, specs_dict, config)


if __name__ == "__main__":
    from utils.llm_client import GeminiClient
    import sys

    circuit = sys.argv[1] if len(sys.argv) > 1 else "five_transistor_ota"
    llm = GeminiClient()

    print(f"LLM derive + gm/Id sizing for: {circuit}")
    from benchmark.sim_wrapper import _find_circuit_dir, simulate, check_specs, compute_score
    circuit_dir = _find_circuit_dir(circuit)
    with open(os.path.join(circuit_dir, "config.json")) as f:
        config = json.load(f)
    specs = {s['name']: {'target': s['target'], 'direction': s['direction']}
             for s in config['specs']}

    params = llm_derive_and_size(circuit, llm, specs, config)
    print(f"Params: {json.dumps({k: f'{v:.3e}' for k,v in params.items()}, indent=2)}")

    results = simulate(circuit, params)
    score = compute_score(circuit, results)
    sp = check_specs(circuit, results)
    print(f"Score: {score:.3f} Met: {sp['met']}")
    for name, d in sp['details'].items():
        print(f"  {name}: {d['actual']:.4g} vs {d['target']}")
