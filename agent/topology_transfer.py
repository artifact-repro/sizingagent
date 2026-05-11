"""Cross-Topology Transfer — Reuse sizing strategies across similar circuits.

Inspired by Cathy Wu (MIT): use LLM to extract structured features,
find similar circuits in the experience library, and transfer the
sizing STRATEGY (not parameter values) to new circuits.

Key insight: different circuits may have different parameters, but
the REASONING STRATEGY is often transferable:
  "Calculate Ibias from power budget, then gm from GBW, then W/L from gm/Id"
This strategy works for any single-stage OTA regardless of topology.
"""

import json
import os
from typing import Dict, List, Optional, Tuple

# Feature cache
_feature_cache: Dict[str, dict] = {}

# Strategy cache
_strategy_cache: Dict[str, str] = {}


def extract_features_via_llm(circuit_name: str, netlist: str,
                              config: dict, llm_client) -> dict:
    """Use LLM to extract structured topology features from a circuit.

    These features enable cross-circuit similarity matching.
    """
    if circuit_name in _feature_cache:
        return _feature_cache[circuit_name]

    param_names = [p["name"] for p in config["parameters"]]
    spec_names = [s["name"] for s in config["specs"]]

    prompt = f"""Analyze this analog circuit and extract its topology features.

Circuit: {circuit_name}
Parameters: {', '.join(param_names)}
Specs: {', '.join(spec_names)}
Netlist (first 30 lines):
{chr(10).join(netlist.split(chr(10))[:30])}

Output a JSON object with these exact fields:
{{
  "n_stages": 1,              // Number of gain stages (1, 2, 3)
  "input_type": "nmos",       // "nmos", "pmos", "complementary"
  "load_type": "current_source", // "current_source", "diode", "resistive", "cascode"
  "compensation": "none",     // "none", "miller", "nested_miller", "feedforward"
  "has_feedback": false,       // true for regulators, false for open-loop amps
  "has_cascode": false,        // true if cascode devices present
  "circuit_family": "ota",    // "ota", "amplifier", "mirror", "oscillator", "regulator", "logic"
  "key_tradeoff": "gain_bw",  // "gain_bw", "power_speed", "stability", "matching"
  "sizing_approach": "gm_first" // "gm_first" (compute gm from spec), "bias_first" (set bias then size)
}}

Output ONLY the JSON, no explanation."""

    try:
        response = llm_client.generate(
            prompt,
            system="You are an analog circuit expert. Output only valid JSON.",
            json_mode=True
        )
        if isinstance(response, dict):
            features = response
        else:
            features = json.loads(response)

        _feature_cache[circuit_name] = features
        return features
    except Exception:
        # Fallback: infer from config
        return _infer_features(circuit_name, config)


def _infer_features(circuit_name: str, config: dict) -> dict:
    """Infer features from config without LLM (fallback)."""
    param_names = [p["name"] for p in config["parameters"]]
    spec_names = [s["name"] for s in config["specs"]]

    has_cc = any("Cc" in p or "cc" in p.lower() for p in param_names)
    has_rz = any("Rz" in p or "rz" in p.lower() for p in param_names)
    has_gain = any("gain" in s.lower() for s in spec_names)
    has_gbw = any("gbw" in s.lower() for s in spec_names)
    has_pm = any("phase" in s.lower() for s in spec_names)

    n_w = sum(1 for p in param_names if p.startswith("W"))

    if has_cc and has_rz:
        n_stages = 3
        compensation = "nested_miller"
    elif has_cc:
        n_stages = 2
        compensation = "miller"
    else:
        n_stages = 1
        compensation = "none"

    if "ldo" in circuit_name or "regulator" in circuit_name:
        family = "regulator"
    elif "mirror" in circuit_name:
        family = "mirror"
    elif "osc" in circuit_name or "ring" in circuit_name:
        family = "oscillator"
    elif has_gain and has_gbw:
        family = "ota"
    elif has_gain:
        family = "amplifier"
    else:
        family = "other"

    return {
        "n_stages": n_stages,
        "input_type": "pmos" if "pmos" in circuit_name else "nmos",
        "load_type": "current_source",
        "compensation": compensation,
        "has_feedback": family == "regulator",
        "has_cascode": "cascode" in circuit_name or "telescopic" in circuit_name,
        "circuit_family": family,
        "key_tradeoff": "gain_bw" if has_gbw else "matching" if family == "mirror" else "power_speed",
        "sizing_approach": "gm_first",
    }


def compute_similarity(feat1: dict, feat2: dict) -> float:
    """Compute similarity between two feature sets.

    Returns 0.0 to 1.0. Higher = more similar.
    """
    if not feat1 or not feat2:
        return 0.0

    score = 0.0
    total = 0.0

    # Circuit family (strongest signal)
    total += 4
    if feat1.get("circuit_family") == feat2.get("circuit_family"):
        score += 4

    # Number of stages
    total += 3
    s1, s2 = feat1.get("n_stages", 0), feat2.get("n_stages", 0)
    if s1 == s2:
        score += 3
    elif abs(s1 - s2) == 1:
        score += 1

    # Compensation type
    total += 2
    if feat1.get("compensation") == feat2.get("compensation"):
        score += 2

    # Other binary features
    for key in ["input_type", "load_type", "has_feedback", "has_cascode",
                "key_tradeoff", "sizing_approach"]:
        total += 1
        if feat1.get(key) == feat2.get(key):
            score += 1

    return score / total if total > 0 else 0.0


def save_strategy(circuit_name: str, features: dict, strategy: str):
    """Save a successful sizing strategy for future transfer."""
    strategy_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)),
                                "experience_library")
    os.makedirs(strategy_dir, exist_ok=True)

    filepath = os.path.join(strategy_dir, f"{circuit_name}_strategy.json")
    data = {
        "circuit_name": circuit_name,
        "features": features,
        "strategy": strategy,
    }
    with open(filepath, "w") as f:
        json.dump(data, f, indent=2)

    _strategy_cache[circuit_name] = strategy


def find_transferable_strategy(circuit_name: str, features: dict,
                                threshold: float = 0.65) -> Optional[Tuple[str, str, float]]:
    """Find the most similar circuit with a saved strategy.

    Returns (source_circuit, strategy_text, similarity) or None.
    """
    strategy_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)),
                                "experience_library")
    if not os.path.exists(strategy_dir):
        return None

    best = None
    best_sim = 0.0

    for fname in os.listdir(strategy_dir):
        if not fname.endswith("_strategy.json"):
            continue
        try:
            with open(os.path.join(strategy_dir, fname)) as f:
                data = json.load(f)
            if data["circuit_name"] == circuit_name:
                continue  # Don't transfer from self
            sim = compute_similarity(features, data.get("features", {}))
            if sim > best_sim and sim >= threshold:
                best_sim = sim
                best = (data["circuit_name"], data["strategy"], sim)
        except Exception:
            continue

    return best


def build_transfer_prompt(new_circuit: str, new_config: dict,
                           source_circuit: str, source_strategy: str,
                           similarity: float) -> str:
    """Build a prompt that transfers strategy from a similar circuit.

    This is the key: instead of deriving from scratch, the LLM
    ADAPTS a known-good strategy to a new circuit.
    """
    param_info = [f"  {p['name']}: [{p['min']:.2e}, {p['max']:.2e}]"
                  for p in new_config["parameters"]]
    spec_info = [f"  {s['name']}: target={s['target']}, {s['direction']}"
                 for s in new_config["specs"]]

    return f"""You are sizing a new circuit: {new_circuit}

Parameters:
{chr(10).join(param_info)}

Specifications:
{chr(10).join(spec_info)}

I have a successful sizing strategy from a similar circuit ({source_circuit},
similarity={similarity:.0%}):

{source_strategy}

ADAPT this strategy to the new circuit. The approach should be similar but
the specific equations and parameter names may differ. Output the adapted
sizing parameters as JSON.

Important:
- Use the parameter names from the NEW circuit, not the source
- Recalculate values based on the NEW circuit's specs and bounds
- The strategy (which parameters to prioritize, how to allocate current) should transfer
- Output ONLY a JSON dict of parameter_name: value"""


def extract_strategy_from_reasoning(circuit_name: str, reasoning_chains: list,
                                     params: dict, specs_dict: dict) -> str:
    """Extract a reusable strategy description from successful reasoning chains.

    This converts specific reasoning into a general strategy template.
    """
    steps = []
    for chain in reasoning_chains:
        for step in chain.steps:
            desc = step.description if hasattr(step, 'description') else str(step)
            steps.append(f"  - {desc}")

    strategy = f"""Sizing strategy for {circuit_name}:

Reasoning steps used:
{chr(10).join(steps[:15])}

Final successful parameters:
{json.dumps({k: f'{v:.3e}' for k, v in params.items()}, indent=2)}

Target specs: {json.dumps({k: v['target'] for k, v in specs_dict.items()})}

Key decisions:
- Power allocation: Ibias = {params.get('Ibias', params.get('Iref', 'N/A'))}
- This strategy prioritized {'GBW/bandwidth' if any('gbw' in k.lower() or 'bw' in k.lower() for k in specs_dict) else 'gain/accuracy'}
"""
    return strategy
