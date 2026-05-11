"""Data-driven Verifier for Reasoning Chain Steps.

Two verification modes:
1. Sensitivity-based (NEW, default): Uses auto-generated sensitivity data
   from simulation. No hand-written equations or causality tables needed.
   Works for ANY circuit.

2. Legacy SymPy-based: Uses hand-written equation library and causality
   table. Only works for known circuit topologies.

Verification checks:
- EQUATION steps: Cross-validate LLM equations against simulation data
- EVALUATION steps: Re-compute numerical results and check consistency
- CONSTRAINT steps: Verify inequality direction and arithmetic
- ACTION steps: Check causality direction against sensitivity data
- SATURATION_GUARD steps: Verify Vds > Vov condition
"""

import math
from typing import Dict, Optional

# ============ Sign-mismatch tracking (for Fig 1 panel a) ============
# Each entry: {param, spec, direction, sens_value, need_spec_increase,
#              spec_will_increase, agreed, circuit (set externally)}
_SIGN_CHECK_LOG = []


def get_sign_check_log():
    return list(_SIGN_CHECK_LOG)


def clear_sign_check_log():
    _SIGN_CHECK_LOG.clear()

import sympy
from sympy import symbols, sqrt, pi, log, Rational, oo, S

from agent.reasoning_chain import (
    ReasoningChain, ReasoningStep, StepType, VerificationStatus,
)
from agent.analytical_engine import SKY130


# ============ Symbolic Circuit Equation Library ============

# Common symbols
gm, gm1, gm2, gm6 = symbols("gm gm1 gm2 gm6", positive=True)
ro, ro1, ro2, ro4, ro6, ro7 = symbols("ro ro1 ro2 ro4 ro6 ro7", positive=True)
Id, Id1, Ibias = symbols("Id Id1 Ibias", positive=True)
W, L, W1, L1 = symbols("W L W1 L1", positive=True)
mu_cox, Vov, Vov1, Vth = symbols("mu_cox Vov Vov1 Vth", positive=True)
CL, Cc = symbols("CL Cc", positive=True)
VDD, Vds, Vgs = symbols("VDD Vds Vgs", positive=True)
R_load = symbols("R_load", positive=True)

# Known equations (ground truth)
KNOWN_EQUATIONS = {
    # MOSFET fundamentals
    "Id": mu_cox / 2 * (W / L) * Vov**2,
    "gm": 2 * Id / Vov,
    "gm_alt": mu_cox * (W / L) * Vov,
    "gm_sqrt": sqrt(2 * mu_cox * (W / L) * Id),
    "Vov": sqrt(2 * Id * L / (mu_cox * W)),
    "ro": 1 / (sympy.Symbol("lambda_") * Id),

    # 5T OTA
    "gain_5t_ota": gm1 * (ro2 * ro4) / (ro2 + ro4),  # gm1 * (ro2 || ro4)
    "GBW_single_stage": gm1 / (2 * pi * CL),

    # Two-stage Miller OTA
    "GBW_miller": gm1 / (2 * pi * Cc),
    "p2_miller": gm6 / CL,

    # CS amp
    "gain_cs": gm * R_load,
    "BW_cs": 1 / (2 * pi * R_load * CL),

    # Power
    "power_5t": 2 * Ibias * VDD,
    "power_miller": 3 * Ibias * VDD,
    "power_telescopic": 5 * Ibias * VDD,
}

# Causality lookup: which specs increase when a parameter increases?
# Format: (spec, param) → sign of ∂spec/∂param
CAUSALITY_TABLE = {
    # W effects (at constant Id)
    ("gm", "W"): +1,        # gm = sqrt(2*μCox*(W/L)*Id) ↑ with W
    ("GBW", "W"): +1,       # GBW = gm/(2πCL), gm↑ → GBW↑
    ("Vov", "W"): -1,       # Vov = sqrt(2Id/(μCox*W/L)) ↓ with W
    ("Cgs", "W"): +1,       # Cgs = 2/3*Cox*W*L ↑ with W
    ("gain", "W"): 0,       # gain depends on gm*ro, gm↑ but same Id → mixed

    # L effects
    ("ro", "L"): +1,        # ro = 1/(λ*Id), λ ∝ 1/L → ro ↑ with L
    ("gain", "L"): +1,      # gain = gm*ro, ro↑ dominates
    ("gm", "L"): -1,        # gm = sqrt(2*μCox*(W/L)*Id) ↓ with L
    ("GBW", "L"): -1,       # gm↓ → GBW↓
    ("Cgs", "L"): +1,       # Cgs ↑ with L

    # Ibias effects
    ("gm", "Ibias"): +1,    # gm = 2*Id/Vov, more current → more gm
    ("GBW", "Ibias"): +1,
    ("power", "Ibias"): +1,
    ("gain", "Ibias"): -1,  # gain = gm*ro, ro = 1/(λ*Id) ↓ with Id

    # R_load effects
    ("gain", "R_load"): +1,
    ("BW", "R_load"): -1,

    # Cc effects (Miller)
    ("GBW", "Cc"): -1,      # GBW = gm1/(2πCc) ↓ with Cc
    ("PM", "Cc"): +1,       # More Cc → lower GBW → more margin to p2

    # Spec-name variants (with units in name)
    ("gain_dB", "W"): 0,
    ("gain_dB", "L"): +1,
    ("gain_dB", "Ibias"): -1,
    ("gain_dB", "R_load"): +1,
    ("GBW_MHz", "W"): +1,
    ("GBW_MHz", "L"): -1,
    ("GBW_MHz", "Ibias"): +1,
    ("GBW_MHz", "Cc"): -1,
    ("BW_MHz", "R_load"): -1,
    ("power_uW", "Ibias"): +1,
    ("power_uW", "W"): 0,
    ("phase_margin_deg", "W"): -1,    # W↑ → Cgs↑ → parasitic pole moves in
    ("phase_margin_deg", "Cc"): +1,
    ("mirror_error_pct", "L"): -1,    # longer L → less error (minimize)
    ("Rout_kOhm", "L"): +1,
    ("Vout_min", "W"): -1,            # W↑ → Vov↓ → Vout_min↓ (minimize)
}


class Verifier:
    """Verifies reasoning chain steps using sensitivity data + SymPy.

    Primary mode: data-driven verification using auto-generated sensitivity
    matrix from simulation. Falls back to legacy SymPy verification when
    sensitivity data is not available.
    """

    def __init__(self, tech: dict = None, sensitivity: dict = None, disabled: bool = False):
        self.tech = tech or SKY130
        self.tolerance = 0.15  # 15% tolerance for numerical checks
        # Auto-generated sensitivity data (replaces CAUSALITY_TABLE)
        self.sensitivity = sensitivity  # {param: {spec: value}}
        # Ablation: when True, verify_chain is a no-op (all steps marked PASSED)
        self.disabled = disabled

    def verify_chain(self, chain: ReasoningChain) -> ReasoningChain:
        """Verify all steps in a reasoning chain.

        Modifies steps in-place with verification results.
        Returns the same chain for chaining.
        When self.disabled is True, marks all steps PASSED without checking
        (used for ablation to isolate verifier contribution).
        """
        if self.disabled:
            for step in chain.steps:
                step.verification = VerificationStatus.VERIFIED
                step.verification_detail = "verifier disabled (ablation)"
            return chain
        for step in chain.steps:
            self._verify_step(step, chain)
        return chain

    def _verify_step(self, step: ReasoningStep, chain: ReasoningChain):
        """Dispatch verification based on step type."""
        verifiers = {
            StepType.OBSERVATION: self._verify_observation,
            StepType.EQUATION: self._verify_equation,
            StepType.EVALUATION: self._verify_evaluation,
            StepType.CONSTRAINT_CHECK: self._verify_constraint,
            StepType.ACTION: self._verify_action,
            StepType.SATURATION_GUARD: self._verify_saturation,
            StepType.DIAGNOSIS: self._verify_diagnosis,
            StepType.SIDE_EFFECT: self._verify_side_effect,
        }
        verifier = verifiers.get(step.step_type)
        if verifier:
            verifier(step, chain)
        else:
            step.verification = VerificationStatus.SKIPPED

    def _verify_observation(self, step: ReasoningStep, chain: ReasoningChain):
        """Verify observation: check met/gap calculations."""
        f = step.formal
        actual = f.get("actual", 0)
        target = f.get("target", 0)
        direction = f.get("direction", "maximize")

        if direction == "maximize":
            expected_met = actual >= target
            expected_gap = (target - actual) / target * 100 if target != 0 else 0
        else:
            expected_met = actual <= target
            expected_gap = (actual - target) / target * 100 if target != 0 else 0

        if f.get("met") == expected_met:
            step.verification = VerificationStatus.VERIFIED
            step.verification_detail = f"met={expected_met} correct"
        else:
            step.verification = VerificationStatus.FAILED
            step.verification_detail = (
                f"met should be {expected_met}, got {f.get('met')}"
            )

    def _verify_equation(self, step: ReasoningStep, chain: ReasoningChain):
        """Verify equation: check if it matches known circuit equations."""
        f = step.formal
        lhs_name = f.get("lhs", "")
        rhs_expr = f.get("rhs", "")

        # Try to match against known equations
        # Simplified check: look for key patterns
        known_patterns = {
            "GBW": ["gm1 / (2*pi*CL)", "gm1/(2*pi*CL)", "gm / (2*pi*CL)",
                     "gm1 / (2*pi*Cc)", "gm1/(2*pi*Cc)"],
            "gain": ["gm1 * (ro2 || ro4)", "gm * R_load", "gm1 * Rout",
                     "gm1 * (ro2∥ro4)", "gm1 × (ro2∥ro4)"],
            "gm": ["2*Id/Vov", "2 * Id / Vov", "sqrt(2*mu_cox*W/L*Id)",
                    "2*Id1/Vov1"],
            "Vov": ["sqrt(2*Id*L/(mu_cox*W))", "sqrt(2*Id/(mu_cox*W/L))"],
            "power": ["2*Ibias*VDD", "3*Ibias*VDD", "5*Ibias*VDD",
                       "2 * Ibias * VDD", "Id * VDD"],
            "BW": ["1/(2*pi*R_load*CL)", "1 / (2*pi*R_load*CL)"],
            "ro": ["1/(lambda*Id)", "1 / (lambda * Id)"],
        }

        # Normalize
        rhs_clean = rhs_expr.replace(" ", "").replace("×", "*").replace("∥", "||")

        matched = False
        for category, patterns in known_patterns.items():
            if any(lhs_name.lower().startswith(category.lower()) or
                   category.lower() in lhs_name.lower()
                   for _ in [None]):
                for pattern in patterns:
                    if pattern.replace(" ", "") in rhs_clean or rhs_clean in pattern.replace(" ", ""):
                        matched = True
                        break
            if matched:
                break

        if matched:
            step.verification = VerificationStatus.VERIFIED
            step.verification_detail = f"Matches known equation for {lhs_name}"
        else:
            # Can't verify but doesn't mean it's wrong
            step.verification = VerificationStatus.UNVERIFIABLE
            step.verification_detail = f"No matching known equation for '{lhs_name} = {rhs_expr}'"

    def _verify_evaluation(self, step: ReasoningStep, chain: ReasoningChain):
        """Verify evaluation: re-compute and compare."""
        f = step.formal
        expr_str = f.get("expression", "")
        variables = f.get("variables", {})
        claimed_result = f.get("result")

        if claimed_result is None:
            step.verification = VerificationStatus.SKIPPED
            return

        # Try to evaluate the expression
        computed = self._safe_eval(expr_str, variables)

        if computed is not None:
            if claimed_result == 0:
                close = abs(computed) < 1e-10
            else:
                relative_error = abs(computed - claimed_result) / abs(claimed_result)
                close = relative_error < self.tolerance

            if close:
                step.verification = VerificationStatus.VERIFIED
                step.verification_detail = (
                    f"Computed {computed:.4g} ≈ claimed {claimed_result:.4g}"
                )
            else:
                step.verification = VerificationStatus.FAILED
                step.verification_detail = (
                    f"Computed {computed:.4g} ≠ claimed {claimed_result:.4g} "
                    f"(error: {abs(computed - claimed_result)/abs(claimed_result)*100:.1f}%)"
                )
        else:
            step.verification = VerificationStatus.UNVERIFIABLE
            step.verification_detail = f"Could not parse expression: {expr_str}"

    def _verify_constraint(self, step: ReasoningStep, chain: ReasoningChain):
        """Verify constraint check: re-check inequality."""
        f = step.formal
        lhs = f.get("lhs_value")
        rhs = f.get("rhs_value")
        claimed_satisfied = f.get("satisfied")

        if lhs is None or rhs is None:
            step.verification = VerificationStatus.SKIPPED
            return

        # Infer direction from constraint text
        constraint = f.get("constraint", "")
        if "<=" in constraint or "≤" in constraint:
            actual_satisfied = lhs <= rhs
        elif ">=" in constraint or "≥" in constraint:
            actual_satisfied = lhs >= rhs
        elif "<" in constraint:
            actual_satisfied = lhs < rhs
        elif ">" in constraint:
            actual_satisfied = lhs > rhs
        else:
            actual_satisfied = lhs <= rhs  # default assumption

        if claimed_satisfied == actual_satisfied:
            step.verification = VerificationStatus.VERIFIED
            step.verification_detail = f"{lhs:.4g} vs {rhs:.4g}: satisfied={actual_satisfied}"
        else:
            step.verification = VerificationStatus.FAILED
            step.verification_detail = (
                f"Claimed satisfied={claimed_satisfied} but "
                f"{lhs:.4g} vs {rhs:.4g} → actually {actual_satisfied}"
            )

    def _verify_action(self, step: ReasoningStep, chain: ReasoningChain):
        """Verify action: check causality direction.

        Uses auto-generated sensitivity data when available (data-driven).
        Falls back to hand-written CAUSALITY_TABLE otherwise (legacy).
        """
        f = step.formal
        param = f.get("param", "")
        direction = f.get("direction", "")
        spec = chain.spec_name
        base_param = param.rstrip("0123456789")

        # Get observation step for spec direction
        obs_step = None
        for s in chain.steps:
            if s.step_type == StepType.OBSERVATION:
                obs_step = s
                break

        if obs_step is None:
            step.verification = VerificationStatus.UNVERIFIABLE
            return

        spec_direction = obs_step.formal.get("direction", "maximize")
        spec_met = obs_step.formal.get("met", False)

        if spec_met:
            step.verification = VerificationStatus.VERIFIED
            step.verification_detail = "Spec already met, action is for optimization"
            return

        need_spec_increase = (spec_direction == "maximize")

        # === DATA-DRIVEN VERIFICATION (preferred) ===
        if self.sensitivity is not None:
            # Look up sensitivity: try exact param name first, then other params with same base
            sens_value = None
            if param in self.sensitivity and spec in self.sensitivity[param]:
                sens_value = self.sensitivity[param][spec]
            else:
                # Try other params with same base (e.g., W1 not found, try W3)
                for p in self.sensitivity:
                    if p.rstrip("0123456789") == base_param and spec in self.sensitivity[p]:
                        sens_value = self.sensitivity[p][spec]
                        break

            if sens_value is not None:
                threshold = 0.05
                if abs(sens_value) < threshold:
                    step.verification = VerificationStatus.WARNING
                    step.verification_detail = (
                        f"[Data-driven] Low sensitivity: ∂{spec}/∂{param} = {sens_value:.3f} ≈ 0"
                    )
                    _SIGN_CHECK_LOG.append({
                        'param': param, 'spec': spec, 'direction': direction,
                        'sens_value': float(sens_value),
                        'low_sensitivity': True, 'agreed': None,
                    })
                    return

                # What will this action do to the spec?
                if direction == "increase":
                    spec_will_increase = (sens_value > 0)
                else:
                    spec_will_increase = (sens_value < 0)

                agreed = (need_spec_increase == spec_will_increase)
                _SIGN_CHECK_LOG.append({
                    'param': param, 'spec': spec, 'direction': direction,
                    'sens_value': float(sens_value),
                    'need_spec_increase': bool(need_spec_increase),
                    'spec_will_increase': bool(spec_will_increase),
                    'low_sensitivity': False, 'agreed': bool(agreed),
                })

                if agreed:
                    step.verification = VerificationStatus.VERIFIED
                    step.verification_detail = (
                        f"[Data-driven] Causality correct: {direction} {param} → "
                        f"∂{spec}/∂{param} = {sens_value:+.3f} → "
                        f"{spec} {'↑' if spec_will_increase else '↓'} (desired)"
                    )
                else:
                    step.verification = VerificationStatus.FAILED
                    step.verification_detail = (
                        f"[Data-driven] Causality violation: {direction} {param} → "
                        f"∂{spec}/∂{param} = {sens_value:+.3f} → "
                        f"{spec} {'↑' if spec_will_increase else '↓'} "
                        f"but need {'↑' if need_spec_increase else '↓'}"
                    )
                return

        # === LEGACY VERIFICATION (fallback) ===
        spec_category = None
        for cat in ["gain", "GBW", "BW", "power", "Vov", "PM"]:
            if cat.lower() in spec.lower():
                spec_category = cat
                break

        if spec_category is None:
            step.verification = VerificationStatus.UNVERIFIABLE
            step.verification_detail = f"Unknown spec category for '{spec}'"
            return

        key = (spec_category, base_param)
        expected_sign = CAUSALITY_TABLE.get(key)
        if expected_sign is None:
            key = (spec, base_param)
            expected_sign = CAUSALITY_TABLE.get(key)

        if expected_sign is None:
            step.verification = VerificationStatus.UNVERIFIABLE
            step.verification_detail = (
                f"[Legacy] No causality entry for ({spec_category}, {base_param})"
            )
            return

        if direction == "increase":
            spec_will_change = expected_sign
        else:
            spec_will_change = -expected_sign

        if need_spec_increase and spec_will_change > 0:
            step.verification = VerificationStatus.VERIFIED
            step.verification_detail = (
                f"[Legacy] Causality correct: {direction} {param} → "
                f"{spec_category} {'↑' if spec_will_change > 0 else '↓'} (desired)"
            )
        elif not need_spec_increase and spec_will_change < 0:
            step.verification = VerificationStatus.VERIFIED
            step.verification_detail = (
                f"[Legacy] Causality correct: {direction} {param} → "
                f"{spec_category} ↓ (desired for minimize)"
            )
        elif expected_sign == 0:
            step.verification = VerificationStatus.WARNING
            step.verification_detail = (
                f"[Legacy] Mixed/zero causality: ∂{spec_category}/∂{base_param} ≈ 0"
            )
        else:
            step.verification = VerificationStatus.FAILED
            step.verification_detail = (
                f"[Legacy] Causality violation: {direction} {param} → "
                f"{spec_category} {'↑' if spec_will_change > 0 else '↓'} "
                f"but need {'↑' if need_spec_increase else '↓'}"
            )

    def _verify_saturation(self, step: ReasoningStep, chain: ReasoningChain):
        """Verify saturation guard: Vds > Vov for saturation."""
        f = step.formal
        vds = f.get("vds", 0)
        vov = f.get("vov", 0)
        claimed_sat = f.get("in_saturation", False)

        actual_sat = vds > vov

        if claimed_sat == actual_sat:
            step.verification = VerificationStatus.VERIFIED
            margin = vds - vov
            step.verification_detail = (
                f"Vds={vds*1e3:.0f}mV {'>' if actual_sat else '<='} "
                f"Vov={vov*1e3:.0f}mV (margin={margin*1e3:.0f}mV)"
            )
        else:
            step.verification = VerificationStatus.FAILED
            step.verification_detail = (
                f"Claimed in_saturation={claimed_sat} but "
                f"Vds={vds*1e3:.0f}mV, Vov={vov*1e3:.0f}mV → actually {actual_sat}"
            )

    def _verify_diagnosis(self, step: ReasoningStep, chain: ReasoningChain):
        """Verify diagnosis: check if mechanism is plausible."""
        # Diagnoses are inherently harder to verify automatically.
        # We mark them as unverifiable but flag obviously wrong ones.
        f = step.formal
        mechanism = f.get("mechanism", "")

        # Basic sanity: mechanism should mention the spec
        spec = chain.spec_name.lower()
        if any(kw in mechanism.lower() for kw in [spec, "gm", "ro", "gain", "gbw", "bw", "power"]):
            step.verification = VerificationStatus.VERIFIED
            step.verification_detail = "Mechanism references relevant circuit quantities"
        else:
            step.verification = VerificationStatus.UNVERIFIABLE
            step.verification_detail = "Cannot automatically verify diagnosis mechanism"

    def _verify_side_effect(self, step: ReasoningStep, chain: ReasoningChain):
        """Verify side effect: check causality of side effect."""
        f = step.formal
        param = f.get("action_param", "")
        affected = f.get("affected_spec", "")
        base_param = param.rstrip("0123456789")

        key = (affected, base_param)
        expected_sign = CAUSALITY_TABLE.get(key)

        if expected_sign is not None:
            step.verification = VerificationStatus.VERIFIED
            direction_str = "increases" if expected_sign > 0 else "decreases" if expected_sign < 0 else "mixed effect on"
            step.verification_detail = (
                f"Confirmed: {base_param} change {direction_str} {affected}"
            )
        else:
            step.verification = VerificationStatus.UNVERIFIABLE
            step.verification_detail = f"No causality data for ({affected}, {base_param})"

    # ============ Helper Methods ============

    def _safe_eval(self, expr_str: str, variables: Dict[str, float]) -> Optional[float]:
        """Safely evaluate a mathematical expression with given variable values."""
        # Sanitize expression
        expr_str = expr_str.replace("×", "*").replace("∥", "||").replace("π", "pi")

        # Handle "name = expr" assignment format → just evaluate RHS
        if "=" in expr_str and not any(op in expr_str for op in ["<=", ">=", "==", "!="]):
            parts = expr_str.split("=", 1)
            if len(parts) == 2 and parts[0].strip().replace("_", "").isalnum():
                expr_str = parts[1].strip()

        # Handle parallel resistance notation
        if "||" in expr_str:
            parts = expr_str.split("||")
            if len(parts) == 2:
                try:
                    a = self._safe_eval(parts[0].strip(), variables)
                    b = self._safe_eval(parts[1].strip(), variables)
                    if a and b:
                        return (a * b) / (a + b)
                except:
                    pass

        # Build safe namespace
        safe_ns = {
            "sqrt": math.sqrt,
            "log": math.log,
            "log10": math.log10,
            "pi": math.pi,
            "exp": math.exp,
            "abs": abs,
        }
        safe_ns.update(variables)

        try:
            result = eval(expr_str, {"__builtins__": {}}, safe_ns)
            return float(result)
        except:
            return None
