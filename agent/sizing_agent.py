"""SizingReasoningAgent — Main Agent Loop.

A three-phase approach to analog circuit sizing:
1. Analytical Initialization (no LLM): Use equations to get a good starting point
2. Rule-based SFS Refinement (no LLM): Iterative causal diagnosis + parameter adjustment
3. LLM-augmented Reasoning (uses LLM): When tradeoffs detected, ask LLM for creative solutions

The key insight: most sizing work can be done analytically. LLM is only called
when the agent encounters genuine tradeoffs that require higher-level reasoning.

Usage:
    from agent.sizing_agent import SizingReasoningAgent
    agent = SizingReasoningAgent()
    result = agent.size("five_transistor_ota", max_sims=50)
"""

import json
import os
import time
from typing import Dict, List, Optional, Tuple

from agent.analytical_engine import AnalyticalEngine
from agent.dc_extractor import DCExtractor
from agent.sfs_generator import SFSGenerator
from agent.reasoning_chain import ReasoningChain, SizingTrace
from agent.verifier import Verifier
from benchmark.sim_wrapper import (
    simulate, check_specs, compute_score, compute_fom,
    _find_circuit_dir
)


class SizingReasoningAgent:
    """Analog circuit sizing agent with structured reasoning."""

    def __init__(self, llm_client=None, verbose: bool = True):
        """Initialize agent.

        Args:
            llm_client: Optional LLM client for tradeoff reasoning.
                        If None, falls back to rule-based only.
            verbose: Print progress during sizing.
        """
        self.engine = AnalyticalEngine()
        self.extractor = DCExtractor()
        self.sfs = SFSGenerator(self.engine)
        self.verifier = Verifier()
        self.llm_client = llm_client
        self.verbose = verbose

        # Tracking
        self.history = []  # [{params, results, score, feedback}]
        self.llm_calls = 0
        self.sim_count = 0
        self.trace = None  # SizingTrace: full reasoning record

    def size(self, circuit_name: str, max_sims: int = 50,
             reasoning_mode: str = "auto",
             disable_verifier: bool = False,
             disable_phase3: bool = False,
             disable_competing: bool = False,
             disable_phase2: bool = False,
             disable_physics_init: bool = False) -> dict:
        """Run the full sizing flow.

        Args:
            circuit_name: Circuit to size
            max_sims: Maximum number of simulations allowed
            reasoning_mode: "rule" / "llm" / "auto"
            disable_verifier: Skip sensitivity-direction check on LLM actions (for ablation)
            disable_phase3: Skip sensitivity-guided search fallback (for ablation)
            disable_competing: Skip analytical competing-init, use only LLM init (for ablation)
            disable_phase2: Skip Phase 2 LLM reasoning entirely; go directly from Phase 1
                init (and Phase 1.5 sensitivity if computed) to Phase 3 search. Used to
                isolate Phase 2 LLM reasoning's contribution from the framework's
                non-LLM components (analytical init, sensitivity matrix, gradient
                ascent search).
            disable_physics_init: Replace Phase 1 Physics Initializer (LLM equation
                derivation + gm/Id LUT + analytical engine) with uniform random
                sampling within parameter ranges. Multi-Start Init still draws N=3
                candidates and keeps the simulation-best; Phase 2/3 modules are
                unchanged. Used to isolate the value of physics-grounded
                initialization.
        """
        # Store ablation flags for downstream methods to read
        self._disable_verifier = disable_verifier
        self._disable_phase3 = disable_phase3
        self._disable_competing = disable_competing
        self._disable_phase2 = disable_phase2
        self._disable_physics_init = disable_physics_init
        # Hyperparameters (read by downstream methods via getattr with defaults)
        self._sens_delta = getattr(self, '_sens_delta', 0.2)
        self.history = []
        self.llm_calls = 0
        self.sim_count = 0
        self.trace = SizingTrace(circuit_name=circuit_name)
        start_time = time.time()

        # Load config
        circuit_dir = _find_circuit_dir(circuit_name)
        if circuit_dir is None:
            raise ValueError(f"Circuit not found: {circuit_name}")

        with open(os.path.join(circuit_dir, "config.json"), "r") as f:
            config = json.load(f)

        specs = config["specs"]
        specs_dict = {s["name"]: {"target": s["target"], "direction": s["direction"]}
                      for s in specs}

        best_params = None
        best_score = -1
        best_results = None
        phases_used = {"analytical": False, "rule_sfs": False, "llm_reasoning": False}

        # ========== Phase 1: Analytical Initialization ==========
        if self.verbose:
            print(f"\n{'='*60}")
            print(f"  SizingReasoningAgent: {circuit_name}")
            print(f"  Budget: {max_sims} simulations")
            print(f"{'='*60}")
            print(f"\n--- Phase 1: Analytical Initialization ---")

        if reasoning_mode in ("llm", "auto") and self.llm_client is not None:
            # LLM mode: use LLM to derive equations + gm/Id sizing
            # Multi-init: try up to 2 times, pick best (handles LLM variance)
            # Ablation: when disable_physics_init=True, replace Physics Initializer
            # (LLM equation derivation + gm/Id LUT + analytical engine) with uniform
            # random sampling. Multi-Start Init still draws N=3 candidates.
            if self.verbose:
                if disable_physics_init:
                    print("  [ablation] random init replacing Physics Initializer...")
                else:
                    print("  LLM deriving equations + gm/Id sizing...")
            from agent.llm_equation_derive import llm_derive_and_size
            import random as _random_mod
            best_init_score = -1
            best_init_params = None
            n_inits = min(3, max(1, max_sims // 10))  # 1-3 init attempts
            for init_i in range(n_inits):
                try:
                    if disable_physics_init:
                        candidate = {p['name']: _random_mod.uniform(p['min'], p['max'])
                                     for p in config['parameters']}
                    else:
                        candidate = llm_derive_and_size(circuit_name, self.llm_client, specs_dict, config)
                        self.llm_calls += 1
                    if candidate:
                        r_test = simulate(circuit_name, candidate)
                        self.sim_count += 1
                        s_test = compute_score(circuit_name, r_test)
                        if s_test > best_init_score:
                            best_init_score = s_test
                            best_init_params = candidate
                        if self.verbose and n_inits > 1:
                            print(f"  Init {init_i+1}: score={s_test:.3f}")
                        if check_specs(circuit_name, r_test)["met"]:
                            break  # Already met, no need for more inits
                except Exception:
                    continue
            # Also try analytical engine as a competing candidate.
            # Skip if --disable-competing (no analytical competitor) or
            # --disable-physics-init (analytical engine is part of Physics Initializer).
            if not disable_competing and not disable_physics_init:
                try:
                    analytical_params = self.engine.estimate_initial_params(circuit_name, specs_dict, config)
                    if analytical_params:
                        r_anal = simulate(circuit_name, analytical_params)
                        self.sim_count += 1
                        s_anal = compute_score(circuit_name, r_anal)
                        if s_anal > best_init_score:
                            best_init_score = s_anal
                            best_init_params = analytical_params
                            if self.verbose:
                                print(f"  Analytical init wins: score={s_anal:.3f}")
                except Exception:
                    pass
            params = best_init_params
            # Final fallback: if still poor, use defaults
            if params is None or best_init_score < 0.1:
                params = {p['name']: p.get('default', (p['min']+p['max'])/2)
                          for p in config['parameters']}
            if params and self.verbose:
                print(f"  Best init: score={best_init_score:.3f}")
        else:
            # Rule mode: use handcoded analytical engine (for ablation comparison)
            params = self.engine.estimate_initial_params(circuit_name, specs_dict, config)

        if params is None:
            # Fallback: use default params
            params = {p["name"]: p.get("default", (p["min"] + p["max"]) / 2)
                      for p in config["parameters"]}
            if self.verbose:
                print("  Using default parameters (no model available)")
        else:
            phases_used["analytical"] = True
            if self.verbose:
                print("  Initial estimate computed")

        # Validate with simulation
        results = simulate(circuit_name, params)
        if not (reasoning_mode in ("llm", "auto") and self.llm_client is not None):
            self.sim_count += 1  # Only count if not already counted in multi-init
        score = compute_score(circuit_name, results)
        spec_check = check_specs(circuit_name, results)

        self._record(params, results, score, "analytical_init")
        best_params, best_results, best_score = params, results, score

        if self.verbose:
            self._print_status(0, results, score, spec_check["met"])

        if spec_check["met"]:
            if self.verbose:
                print("  Phase 1 solved it! All specs met.")
            return self._make_result(best_params, best_results, best_score,
                                     circuit_name, phases_used, start_time, specs_dict, config)

        # ========== Phase 1.5: Auto Sensitivity Analysis (on-demand) ==========
        from agent.sensitivity import compute_sensitivity, sensitivity_to_causality
        # Calculate max gap to decide if sensitivity analysis is worth it
        max_gap = 0
        for s in specs:
            actual = results.get(s["name"], 0) or 0
            if s["direction"] == "maximize" and s["target"] > 0:
                gap = (s["target"] - actual) / s["target"]
            elif s["direction"] == "minimize" and s["target"] > 0:
                gap = (actual - s["target"]) / s["target"]
            else:
                gap = 0
            max_gap = max(max_gap, gap)

        # Only run sensitivity if gap > 20% (otherwise LLM can handle without it)
        # Use forward difference (N sims) instead of central (2N) to save budget
        if max_gap > 0.20 and len(params) * 1 < max_sims * 0.4:
            n_sens_sims = len(params)  # forward difference: N sims
            if self.verbose:
                print(f"\n--- Sensitivity Analysis ({n_sens_sims} sims, gap={max_gap:.0%}) ---")
            # delta overridable via self._sens_delta for hyperparameter sweep
            _delta = getattr(self, '_sens_delta', 0.2)
            self.sensitivity = compute_sensitivity(
                circuit_name, params, delta=_delta, timeout=30
            )
            self.sim_count += n_sens_sims  # forward diff reuses base from Phase 1
            self.causality = sensitivity_to_causality(self.sensitivity)
            self.verifier = Verifier(sensitivity=self.sensitivity,
                                     disabled=getattr(self, '_disable_verifier', False))
            if self.verbose:
                n_sig = sum(1 for p in self.sensitivity for s in self.sensitivity[p]
                            if abs(self.sensitivity[p][s]) >= 0.05)
                print(f"  Found {n_sig} significant param→spec relationships")
        else:
            self.sensitivity = None
            self.causality = None
            if self.verbose:
                if max_gap <= 0.20:
                    print(f"\n  Skipping sensitivity (gap={max_gap:.0%} ≤ 20%, LLM can handle)")
                else:
                    print(f"\n  Skipping sensitivity (too many params vs budget)")

        # ========== Phase 2: Verified Reasoning Chain Refinement ==========
        use_llm_in_phase2 = (reasoning_mode == "llm" and self.llm_client is not None) and not disable_phase2
        mode_label = "LLM" if use_llm_in_phase2 else ("SKIPPED (ablation)" if disable_phase2 else "Rule")
        if self.verbose:
            print(f"\n--- Phase 2: {mode_label} Reasoning Chain + Verification ---")

        phases_used["rule_sfs"] = not disable_phase2
        if use_llm_in_phase2:
            phases_used["llm_reasoning"] = True
        stall_count = 0
        prev_score = score
        phase2_budget = 0 if disable_phase2 else min(max_sims // 2, max_sims - self.sim_count)

        for i in range(phase2_budget):
            if self.sim_count >= max_sims:
                break

            if use_llm_in_phase2:
                # LLM mode with verify-correct loop
                chains = self._generate_llm_chains(
                    circuit_name, config, specs, results, params
                )
                # Retry on verification failure (up to 1 retry)
                if chains and self.llm_client:
                    for ci, chain in enumerate(chains):
                        self.verifier.verify_chain(chain)
                        failed = [s for s in chain.steps if s.verification.value == "failed"]
                        if failed:
                            error_lines = [f"- {s.description}: {s.verification_detail}" for s in failed]
                            # Add sensitivity hints so LLM knows the RIGHT direction
                            if hasattr(self, 'sensitivity') and self.sensitivity:
                                spec = chain.spec_name
                                hints = []
                                for p in sorted(self.sensitivity.keys()):
                                    sv = self.sensitivity[p].get(spec, 0)
                                    if abs(sv) >= 0.1:
                                        hints.append(f"  {p}: ∂{spec}/∂{p} = {sv:+.3f}")
                                if hints:
                                    error_lines.append("\nSensitivity data (use THIS to pick correct param+direction):")
                                    error_lines.extend(hints)
                            error_fb = "\n".join(error_lines)
                            retry_chains = self._generate_llm_chains(
                                circuit_name, config, specs, results, params,
                                error_feedback=error_fb
                            )
                            if retry_chains:
                                self.verifier.verify_chain(retry_chains[0])
                                chains[ci] = retry_chains[0]
                            if self.verbose:
                                new_failed = [s for s in chains[ci].steps if s.verification.value == "failed"]
                                print(f"  Verify-correct: {len(failed)}→{len(new_failed)} errors")
            else:
                # Rule mode: use hardcoded circuit-specific rules
                chains = self.sfs.generate_reasoning_chains(
                    circuit_name, specs, results, None, params,
                    iteration=self.sim_count
                )

            if not chains:
                if self.verbose:
                    print(f"  Iter {i+1}: All specs met (or no chains generated)!")
                break

            # Verify each chain (rule chains + already-verified LLM chains)
            for chain in chains:
                if not use_llm_in_phase2:  # LLM chains already verified above
                    self.verifier.verify_chain(chain)
                self.trace.add_chain(chain)

            # In auto mode: detect tradeoff but don't break yet
            # Only escalate to LLM when BOTH stalled AND tradeoff detected
            has_tradeoff = False
            if reasoning_mode == "auto":
                feedback = self.sfs.generate(circuit_name, specs, results, None, params)
                has_tradeoff = bool(feedback.get("tradeoff_warnings"))

            # Collect actions from verified chains with adaptive step size
            all_actions = []
            # Compute gap sizes for adaptive factor capping
            gap_map = {}
            for chain in chains:
                obs = [s for s in chain.steps if s.step_type.value == "observation"]
                if obs:
                    gap_map[chain.spec_name] = abs(obs[0].formal.get("gap_pct", 10))

            for chain in chains:
                if chain.is_verified:
                    for a in chain.actions:
                        a_copy = dict(a)
                        # Adaptive factor cap based on gap size
                        gap = gap_map.get(chain.spec_name, 10)
                        if gap > 30:
                            max_factor = 2.0  # Large gap: allow bigger steps
                        elif gap > 15:
                            max_factor = 1.5
                        else:
                            max_factor = 1.2  # Small gap: conservative
                        if a_copy.get("factor", 1) > max_factor:
                            a_copy["factor"] = max_factor
                        all_actions.append(a_copy)

            if not all_actions and hasattr(self, 'sensitivity') and self.sensitivity:
                # Verifier rejected all LLM actions → use sensitivity to pick action
                spec_check_now = check_specs(circuit_name, results)
                for s in specs:
                    actual = results.get(s["name"], 0) or 0
                    if s["direction"] == "maximize" and actual < s["target"]:
                        gap = (s["target"] - actual) / max(s["target"], 1e-12)
                        # Find param with highest positive sensitivity
                        best_p, best_sv = None, 0
                        for p in self.sensitivity:
                            sv = self.sensitivity[p].get(s["name"], 0)
                            if sv > best_sv:
                                best_p, best_sv = p, sv
                        if best_p:
                            from agent.sensitivity import compute_action_factor
                            factor = compute_action_factor(self.sensitivity, best_p, s["name"], gap)
                            all_actions.append({"param": best_p, "direction": "increase",
                                                "factor": min(factor, 2.0), "reason": f"sensitivity-driven: ∂{s['name']}/∂{best_p}={best_sv:+.3f}"})
                            break
                    elif s["direction"] == "minimize" and actual > s["target"]:
                        gap = (actual - s["target"]) / max(s["target"], 1e-12)
                        best_p, best_sv = None, 0
                        for p in self.sensitivity:
                            sv = self.sensitivity[p].get(s["name"], 0)
                            if sv < -abs(best_sv):
                                best_p, best_sv = p, abs(sv)
                        if best_p:
                            from agent.sensitivity import compute_action_factor
                            factor = compute_action_factor(self.sensitivity, best_p, s["name"], gap)
                            all_actions.append({"param": best_p, "direction": "decrease",
                                                "factor": min(factor, 2.0), "reason": f"sensitivity-driven fallback"})
                            break

            if not all_actions:
                for chain in chains:
                    for a in chain.actions:
                        a_copy = dict(a)
                        a_copy["factor"] = min(a_copy.get("factor", 1), 1.1)
                        all_actions.append(a_copy)

            # Apply actions
            sfs_result = {"priority_actions": all_actions[:5]}
            new_params = self.sfs.suggest_new_params(params, sfs_result, config)

            # Simulate
            new_results = simulate(circuit_name, new_params)
            self.sim_count += 1
            new_score = compute_score(circuit_name, new_results)
            new_check = check_specs(circuit_name, new_results)

            phase_label = "llm_chain" if use_llm_in_phase2 else "rule_chain"
            self._record(new_params, new_results, new_score, phase_label)

            # Prefer spec-met solutions, even if score is slightly lower
            old_met = check_specs(circuit_name, best_results)["met"] if best_results else False
            if (new_check["met"] and not old_met) or new_score > best_score:
                best_params, best_results, best_score = new_params, new_results, new_score
                stall_count = 0
            else:
                stall_count += 1

            if self.verbose:
                self._print_status(i + 1, new_results, new_score, new_check["met"])

            if new_check["met"]:
                if self.verbose:
                    print(f"  Phase 2 solved it at iter {i+1}!")
                return self._make_result(best_params, best_results, best_score,
                                         circuit_name, phases_used, start_time, specs_dict, config)

            # Stall detection
            if stall_count >= 3:
                if reasoning_mode == "auto" and has_tradeoff and self.llm_client is not None:
                    if self.verbose:
                        print(f"  Stalled + tradeoff detected → escalating to LLM")
                    break
                elif stall_count >= 5:
                    # Hard stall: no improvement for 5 iters, give up Phase 2
                    if self.verbose:
                        print(f"  Hard stall ({stall_count} iters) → moving to exploration")
                    break
                # Otherwise continue: stall may recover with different action priority

            params, results, score = new_params, new_results, new_score

        # ========== Phase 3: LLM-augmented Reasoning (auto/rule mode only) ==========
        # In "llm" mode, Phase 2 already used LLM, so Phase 3 just explores
        # Skip entirely if --disable-phase3 (ablation)
        if self.sim_count < max_sims and not disable_phase3:
            if self.llm_client is not None and reasoning_mode != "llm":
                if self.verbose:
                    print(f"\n--- Phase 3: LLM-augmented Reasoning ---")

                phases_used["llm_reasoning"] = True
                params, results, score = self._llm_reasoning_loop(
                    circuit_name, config, specs,
                    best_params, best_results, best_score,
                    max_sims
                )

                if score > best_score:
                    best_params, best_results, best_score = params, results, score
            else:
                # No LLM → extended rule-based with randomized exploration
                if self.verbose:
                    print(f"\n--- Phase 3: Extended exploration (no LLM) ---")
                params, results, score = self._explore_without_llm(
                    circuit_name, config, specs,
                    best_params, best_results, best_score,
                    max_sims
                )
                if score > best_score:
                    best_params, best_results, best_score = params, results, score

        return self._make_result(best_params, best_results, best_score,
                                 circuit_name, phases_used, start_time, specs_dict, config)

    def _generate_llm_chains(self, circuit_name, config, specs,
                              results, params,
                              error_feedback: str = None) -> List[ReasoningChain]:
        """Generate reasoning chains via LLM for Phase 2 llm mode.

        Args:
            error_feedback: If provided, prepend verification error info to prompt.

        Returns list of ReasoningChain objects.
        """
        prompt = self._build_reasoning_prompt(
            circuit_name, config, params, results, None, None
        )

        if error_feedback:
            prompt = (
                f"Your previous reasoning had verification errors:\n{error_feedback}\n\n"
                f"Fix these errors and regenerate. Ensure causality directions are correct.\n\n"
                f"{prompt}"
            )

        try:
            llm_response = self.llm_client.generate(
                prompt,
                system=self._reasoning_system_prompt(),
                json_mode=True,
                temperature=0.3,
            )
            self.llm_calls += 1

            if not llm_response or "error" in llm_response:
                return []

            chain = self._parse_llm_chain(llm_response, circuit_name)
            return [chain] if chain else []

        except Exception as e:
            if self.verbose:
                print(f"  LLM error: {e}")
            return []

    def _llm_reasoning_loop(self, circuit_name, config, specs,
                             best_params, best_results, best_score,
                             max_sims) -> Tuple[dict, dict, float]:
        """Phase 3: LLM generates verifiable reasoning chains.

        The LLM doesn't output parameter values directly — it outputs
        a structured reasoning chain that is verified before execution.
        If verification fails, the error is fed back to the LLM.
        """
        params = dict(best_params)
        results = dict(best_results)
        param_ranges = {p["name"]: (p["min"], p["max"]) for p in config["parameters"]}
        max_retries = 2  # max verify-correct retries per iteration

        while self.sim_count < max_sims:
            # Get DC operating point
            # Build context for LLM
            prompt = self._build_reasoning_prompt(
                circuit_name, config, params, results, None, None
            )

            # Verify-correct loop
            chain = None
            for retry in range(max_retries + 1):
                try:
                    llm_response = self.llm_client.generate(
                        prompt,
                        system=self._reasoning_system_prompt(),
                        json_mode=True,
                        temperature=0.3,
                    )
                    self.llm_calls += 1

                    if not llm_response or "error" in llm_response:
                        if self.verbose:
                            print(f"  LLM parse error, falling back")
                        break

                    # Parse LLM response into ReasoningChain
                    chain = self._parse_llm_chain(llm_response, circuit_name)
                    if chain is None:
                        if self.verbose:
                            print(f"  Could not parse reasoning chain")
                        break

                    # Verify the chain
                    self.verifier.verify_chain(chain)
                    self.trace.add_chain(chain)

                    # Check for verification failures
                    failed_steps = [s for s in chain.steps
                                    if s.verification.value == "failed"]

                    if failed_steps and retry < max_retries:
                        # Feed verification errors back to LLM
                        if self.verbose:
                            print(f"  Verification failed ({len(failed_steps)} errors), "
                                  f"correcting (retry {retry+1})...")
                        error_feedback = "\n".join(
                            f"- Step '{s.description}': {s.verification_detail}"
                            for s in failed_steps
                        )
                        prompt = (
                            f"Your previous reasoning had verification errors:\n"
                            f"{error_feedback}\n\n"
                            f"Please fix these errors and regenerate the reasoning chain. "
                            f"Make sure causality directions are correct and numerical "
                            f"evaluations match the equations.\n\n"
                            f"Original context:\n{prompt}"
                        )
                        chain = None
                        continue
                    else:
                        break  # Verified or out of retries

                except Exception as e:
                    if self.verbose:
                        print(f"  LLM error: {e}")
                    break

            if chain is None or not chain.actions:
                if self.verbose:
                    print(f"  No valid actions from LLM, falling back to exploration")
                break

            # Apply verified actions
            new_params = dict(params)
            for action in chain.actions:
                pname = action.get("param", "")
                direction = action.get("direction", "")
                if "value" in action and action["value"] is not None:
                    # LLM suggested an absolute value
                    new_params[pname] = float(action["value"])
                else:
                    factor = action.get("factor", 1.2)
                    if direction == "increase":
                        new_params[pname] = params.get(pname, 1) * factor
                    elif direction == "decrease":
                        new_params[pname] = params.get(pname, 1) / factor

                # Clamp to valid range
                if pname in param_ranges:
                    lo, hi = param_ranges[pname]
                    new_params[pname] = max(lo, min(hi, new_params[pname]))

            # Simulate with LLM-suggested params
            new_results = simulate(circuit_name, new_params)
            self.sim_count += 1
            new_score = compute_score(circuit_name, new_results)
            new_check = check_specs(circuit_name, new_results)

            self._record(new_params, new_results, new_score, "llm_verified")

            if self.verbose:
                v_status = chain.verification_summary
                self._print_status(self.sim_count, new_results, new_score, new_check["met"])
                print(f"         chain: {v_status}")

            old_met3 = check_specs(circuit_name, best_results)["met"] if best_results else False
            if (new_check["met"] and not old_met3) or new_score > best_score:
                best_params, best_results, best_score = new_params, new_results, new_score

            if new_check["met"]:
                if self.verbose:
                    print(f"  LLM verified reasoning solved it!")
                return best_params, best_results, best_score

            params, results = new_params, new_results

        return best_params, best_results, best_score

    def _reasoning_system_prompt(self) -> str:
        """System prompt for reasoning chain generation."""
        return "You are an analog circuit expert. Output ONLY valid JSON, no markdown fences, no text before or after."

    def _build_reasoning_prompt(self, circuit_name, config, params,
                                 results, feedback=None, op_data=None) -> str:
        """Build prompt that reliably produces structured reasoning chains."""
        import json as _json

        # Clean results (remove _raw)
        clean_results = {k: v for k, v in results.items() if k != "_raw"}

        # Build specs status
        specs_status = []
        for s in config["specs"]:
            actual = clean_results.get(s["name"])
            if actual is None:
                actual = 0
            met = (actual >= s["target"]) if s["direction"] == "maximize" else (actual <= s["target"])
            gap = ((s["target"] - actual) / s["target"] * 100) if s["direction"] == "maximize" and s["target"] != 0 else \
                  ((actual - s["target"]) / s["target"] * 100) if s["target"] != 0 else 0
            specs_status.append({
                "name": s["name"], "actual": round(actual, 3),
                "target": s["target"], "direction": s["direction"],
                "met": met, "gap_pct": round(abs(gap), 1)
            })

        # Find most critical unmet spec
        unmet = [s for s in specs_status if not s["met"]]
        critical = max(unmet, key=lambda s: s["gap_pct"]) if unmet else None

        # Parameter ranges
        p_ranges = {p["name"]: f"[{p['min']:.2e}, {p['max']:.2e}]" for p in config["parameters"]}

        # History summary
        hist = []
        for h in self.history[-5:]:
            hist.append(f"score={h['score']:.3f} ({h.get('phase','?')})")

        # Build sensitivity table for LLM (data-driven, no hand-coded knowledge)
        sens_text = ""
        if hasattr(self, 'sensitivity') and self.sensitivity:
            sens_lines = ["Sensitivity analysis (from simulation, ∂spec/∂param normalized):"]
            for param_name in sorted(self.sensitivity.keys()):
                sig = {s: v for s, v in self.sensitivity[param_name].items() if abs(v) >= 0.05}
                if sig:
                    effects = ", ".join(f"{s}: {v:+.3f}" for s, v in sig.items())
                    sens_lines.append(f"  {param_name}: {effects}")
            sens_text = "\n".join(sens_lines)

        prompt = f"""You are sizing a {circuit_name} circuit (SKY130 130nm process).

Current parameters: {_json.dumps({k: f"{v:.2e}" for k, v in sorted(params.items())})}

Simulation results:
{_json.dumps(specs_status, indent=2)}

{"Most critical gap: " + critical["name"] + f" (actual={critical['actual']}, target={critical['target']}, gap={critical['gap_pct']}%)" if critical else "All specs met!"}

{sens_text}

Parameter ranges: {_json.dumps(p_ranges)}

History: {', '.join(hist) if hist else 'first iteration'}

Analyze the circuit and output a reasoning chain as JSON:
{{
  "reasoning_steps": [
    {{"type": "observation", "spec": "{critical['name'] if critical else 'gain_dB'}", "actual": {critical['actual'] if critical else 0}, "target": {critical['target'] if critical else 0}, "direction": "{critical['direction'] if critical else 'maximize'}", "gap_pct": {critical['gap_pct'] if critical else 0}}},
    {{"type": "equation", "lhs": "spec_name", "rhs": "equation_expression", "predicted_value": 0.0, "description": "the equation and why it applies"}},
    {{"type": "constraint", "constraint": "power_uW <= 500", "lhs_value": 180, "rhs_value": 500, "satisfied": true}},
    {{"type": "diagnosis", "root_cause": "what limits this spec", "mechanism": "physical explanation", "limiting_device": "M1"}},
    {{"type": "action", "param": "param_name", "direction": "increase", "factor": 1.5, "reason": "why this helps", "equation_basis": "the equation"}}
  ],
  "actions": [
    {{"param": "param_name", "direction": "increase", "factor": 1.5, "reason": "why"}}
  ]
}}

Rules:
- Output ONLY valid JSON, no markdown, no explanation
- Use the sensitivity data to choose parameter and direction
- For equations: include predicted_value so it can be cross-validated against simulation
- factor should be between 1.05 and 3.0, calculated from the gap and sensitivity
- Check constraints BEFORE suggesting current/power increases
- Focus on the most critical unmet spec
- Maximum 2 actions per response"""

        return prompt

    @staticmethod
    def _safe_float(val, default=0.0):
        """Safely convert a value to float."""
        try:
            return float(val)
        except (ValueError, TypeError):
            return default

    def _parse_llm_chain(self, response: dict, circuit_name: str) -> Optional[ReasoningChain]:
        """Parse LLM JSON response into a ReasoningChain."""
        try:
            steps_data = response.get("reasoning_steps", [])
            actions_data = response.get("actions", [])

            if not steps_data and not actions_data:
                return None

            # Determine spec name from first observation step
            spec_name = "unknown"
            for s in steps_data:
                if s.get("type") == "observation" and "spec" in s:
                    spec_name = s["spec"]
                    break

            chain = ReasoningChain(
                circuit_name=circuit_name,
                iteration=self.sim_count,
                spec_name=spec_name,
                source="llm",
            )

            for s in steps_data:
                stype = s.get("type", "")
                if stype == "observation":
                    chain.add_observation(
                        spec_name=s.get("spec", ""),
                        actual=self._safe_float(s.get("actual", 0)),
                        target=self._safe_float(s.get("target", 0)),
                        direction=s.get("direction", "maximize"),
                        gap_pct=self._safe_float(s.get("gap_pct", 0)),
                    )
                elif stype == "equation":
                    chain.add_equation(
                        lhs=s.get("lhs", ""),
                        rhs=s.get("rhs", ""),
                        variables=s.get("variables", {}),
                        description=s.get("description", ""),
                    )
                elif stype == "evaluation":
                    chain.add_evaluation(
                        expression=s.get("expression", ""),
                        variables=s.get("variables", {}),
                        result=self._safe_float(s.get("result", 0)),
                        unit=s.get("unit", ""),
                        description=s.get("description", ""),
                    )
                elif stype == "constraint":
                    chain.add_constraint_check(
                        constraint=s.get("constraint", ""),
                        lhs_value=self._safe_float(s.get("lhs_value", 0)),
                        rhs_value=self._safe_float(s.get("rhs_value", 0)),
                        satisfied=bool(s.get("satisfied", False)),
                        description=s.get("description", ""),
                    )
                elif stype == "diagnosis":
                    chain.add_diagnosis(
                        root_cause=s.get("root_cause", ""),
                        mechanism=s.get("mechanism", ""),
                        limiting_device=s.get("limiting_device", ""),
                        description=s.get("description", ""),
                    )
                elif stype == "action":
                    chain.add_action(
                        param=s.get("param", ""),
                        direction=s.get("direction", "increase"),
                        factor=self._safe_float(s.get("factor", 1.2), 1.2),
                        reason=s.get("reason", ""),
                        equation_basis=s.get("equation_basis", ""),
                    )
                elif stype == "side_effect":
                    chain.add_side_effect(
                        action_param=s.get("action_param", ""),
                        affected_spec=s.get("affected_spec", ""),
                        effect=s.get("effect", ""),
                        severity=s.get("severity", "low"),
                    )

            # Also add standalone actions if reasoning_steps didn't include them
            if not chain.actions and actions_data:
                for a in actions_data:
                    chain.add_action(
                        param=a.get("param", ""),
                        direction=a.get("direction", "increase"),
                        factor=self._safe_float(a.get("factor", 1.2), 1.2),
                        reason=a.get("reason", ""),
                        equation_basis=a.get("equation_basis", ""),
                    )

            return chain if chain.actions else None

        except Exception as e:
            if self.verbose:
                print(f"  Chain parse error: {e}")
            return None

    def _explore_without_llm(self, circuit_name, config, specs,
                              best_params, best_results, best_score,
                              max_sims) -> Tuple[dict, dict, float]:
        """Sensitivity-guided exploration (replaces random search).

        Uses sensitivity data to:
        1. Pick the most impactful parameter to change
        2. Choose the correct direction
        3. Calculate appropriate step size from gap and sensitivity
        Falls back to random perturbation if no sensitivity data.
        """
        import random
        import math
        param_ranges = {p["name"]: (p["min"], p["max"]) for p in config["parameters"]}
        param_names = list(param_ranges.keys())
        has_sens = hasattr(self, 'sensitivity') and self.sensitivity

        while self.sim_count < max_sims:
            new_params = dict(best_params)
            spec_check = check_specs(circuit_name, best_results)

            if has_sens and random.random() < 0.7:
                # === SENSITIVITY-GUIDED SEARCH (70% of the time) ===
                # Find worst unmet spec
                unmet = []
                for s in specs:
                    actual = best_results.get(s["name"], 0) or 0
                    if s["direction"] == "maximize" and actual < s["target"]:
                        gap = (s["target"] - actual) / max(s["target"], 1e-12)
                        unmet.append((s["name"], gap, "increase"))
                    elif s["direction"] == "minimize" and actual > s["target"]:
                        gap = (actual - s["target"]) / max(s["target"], 1e-12)
                        unmet.append((s["name"], gap, "decrease"))

                if unmet:
                    # Pick worst spec
                    target_spec, gap_frac, need_dir = max(unmet, key=lambda x: x[1])

                    # Find best param to adjust (highest abs sensitivity for this spec)
                    best_param = None
                    best_sens = 0
                    for p in param_names:
                        s_val = self.sensitivity.get(p, {}).get(target_spec, 0)
                        # Want param where increasing it moves spec in desired direction
                        if need_dir == "increase" and s_val > best_sens:
                            best_param, best_sens = p, s_val
                        elif need_dir == "decrease" and s_val < -abs(best_sens):
                            best_param, best_sens = p, abs(s_val)

                    if best_param and abs(best_sens) > 0.01:
                        # Calculate factor from gap and sensitivity
                        from agent.sensitivity import compute_action_factor
                        factor = compute_action_factor(
                            self.sensitivity, best_param, target_spec,
                            gap_frac, max_factor=3.0
                        )
                        # Add small random noise to avoid exact repeats
                        noise = 10 ** random.gauss(0, 0.03)
                        factor *= noise

                        lo, hi = param_ranges[best_param]
                        s_val = self.sensitivity.get(best_param, {}).get(target_spec, 0)
                        if (need_dir == "increase" and s_val > 0) or \
                           (need_dir == "decrease" and s_val < 0):
                            new_params[best_param] = max(lo, min(hi, best_params[best_param] * factor))
                        else:
                            new_params[best_param] = max(lo, min(hi, best_params[best_param] / factor))
                    else:
                        # No good sensitivity info, random perturbation
                        k = random.choice(param_names)
                        lo, hi = param_ranges[k]
                        factor = 10 ** random.gauss(0, 0.1)
                        new_params[k] = max(lo, min(hi, best_params[k] * factor))
                else:
                    # All specs met, try to optimize further
                    k = random.choice(param_names)
                    lo, hi = param_ranges[k]
                    factor = 10 ** random.gauss(0, 0.05)
                    new_params[k] = max(lo, min(hi, best_params[k] * factor))
            else:
                # === RANDOM EXPLORATION (30% for diversity) ===
                n_perturb = random.randint(1, min(2, len(param_names)))
                keys = random.sample(param_names, n_perturb)
                for k in keys:
                    lo, hi = param_ranges[k]
                    factor = 10 ** random.gauss(0, 0.1)
                    new_params[k] = max(lo, min(hi, best_params[k] * factor))

            new_results = simulate(circuit_name, new_params)
            self.sim_count += 1
            new_score = compute_score(circuit_name, new_results)
            new_check = check_specs(circuit_name, new_results)

            self._record(new_params, new_results, new_score, "sens_explore")

            old_met = check_specs(circuit_name, best_results)["met"] if best_results else False
            if (new_check["met"] and not old_met) or new_score > best_score:
                best_params, best_results, best_score = new_params, new_results, new_score
                if self.verbose:
                    self._print_status(self.sim_count, new_results, new_score, new_check["met"])

            if new_check["met"]:
                if self.verbose:
                    print(f"  Sensitivity-guided search found solution at sim {self.sim_count}!")
                return best_params, best_results, best_score

        return best_params, best_results, best_score

    def _record(self, params, results, score, phase):
        """Record a simulation result."""
        self.history.append({
            "params": dict(params),
            "results": {k: v for k, v in results.items() if k != "_raw"},
            "score": score,
            "phase": phase,
        })

    def _print_status(self, iteration, results, score, all_met):
        """Print current iteration status."""
        metrics = []
        for k, v in results.items():
            if k != "_raw" and isinstance(v, (int, float)):
                if "dB" in k:
                    metrics.append(f"{k}={v:.1f}")
                elif "MHz" in k:
                    metrics.append(f"{k}={v:.1f}")
                elif "deg" in k:
                    metrics.append(f"{k}={v:.0f}")
                elif "uW" in k:
                    metrics.append(f"{k}={v:.0f}")
        status = "YES" if all_met else "no"
        print(f"  [{self.sim_count:3d}] score={score:.3f} {' '.join(metrics)} met={status}")

    def _make_result(self, best_params, best_results, best_score,
                     circuit_name, phases_used, start_time,
                     specs_dict=None, config=None):
        """Package final result."""
        self.trace.total_sims = self.sim_count
        self.trace.total_llm_calls = self.llm_calls
        n_chains = len(self.trace.chains) if hasattr(self.trace, 'chains') else 0
        n_steps = sum(len(c.steps) for c in self.trace.chains) if n_chains > 0 else 0
        n_verified = sum(
            1 for c in self.trace.chains for s in c.steps
            if str(getattr(s, 'verification', '')).lower() in ('verified', 'verificationstatus.verified')
        ) if n_chains > 0 else 0

        all_met = check_specs(circuit_name, best_results)["met"]

        return {
            "best_params": best_params,
            "best_results": {k: v for k, v in best_results.items() if k != "_raw"},
            "best_score": best_score,
            "best_fom": compute_fom(circuit_name, best_results),
            "all_met": all_met,
            "sim_count": self.sim_count,
            "llm_calls": self.llm_calls,
            "n_chains": n_chains,
            "n_steps": n_steps,
            "n_verified": n_verified,
            "history": self.history,
            "phases": phases_used,
            "elapsed_s": time.time() - start_time,
            "trace": self.trace,
        }


def run_sizing_agent(circuit_name: str, max_sims: int = 50,
                     use_llm: bool = False,
                     reasoning_mode: str = "auto",
                     disable_verifier: bool = False,
                     disable_phase3: bool = False,
                     disable_competing: bool = False,
                     disable_phase2: bool = False,
                     disable_physics_init: bool = False,
                     verbose: bool = True) -> dict:
    """Convenience function to run the agent."""
    llm_client = None
    if use_llm or reasoning_mode == "llm":
        from utils.llm_client import GeminiClient
        llm_client = GeminiClient()

    agent = SizingReasoningAgent(llm_client=llm_client, verbose=verbose)
    return agent.size(circuit_name, max_sims=max_sims, reasoning_mode=reasoning_mode,
                      disable_verifier=disable_verifier,
                      disable_phase3=disable_phase3,
                      disable_competing=disable_competing,
                      disable_phase2=disable_phase2,
                      disable_physics_init=disable_physics_init)
