"""Structured Feedback Summary (SFS) Generator.

Generates causal diagnostic summaries from simulation results + DC operating points.
This is the core reasoning module of SizingReasoningAgent.

Two modes:
1. Rule-based (no LLM): Uses known circuit equations to identify bottlenecks
2. LLM-augmented: Uses Gemini for complex multi-spec tradeoff reasoning

Usage:
    from agent.sfs_generator import SFSGenerator
    sfs = SFSGenerator()
    feedback = sfs.generate("five_transistor_ota", specs, results, op_data, params)
"""

import json
import math
from typing import Dict, List, Optional, Tuple

from agent.analytical_engine import AnalyticalEngine, SKY130, mosfet_gm, mosfet_ro, mosfet_vov_from_id
from agent.reasoning_chain import ReasoningChain


class SpecGap:
    """Represents the gap between actual and target for one spec."""

    def __init__(self, name: str, target: float, actual: float, direction: str):
        self.name = name
        self.target = target
        self.actual = actual
        self.direction = direction

        if direction == "maximize":
            self.ratio = actual / target if target != 0 else 0
            self.met = actual >= target
            self.gap_pct = (target - actual) / target * 100 if target != 0 else 0
        else:  # minimize
            self.ratio = target / actual if actual != 0 else 0
            self.met = actual <= target
            self.gap_pct = (actual - target) / target * 100 if target != 0 else 0

    @property
    def severity(self) -> str:
        if self.met:
            return "OK"
        if abs(self.gap_pct) < 20:
            return "MILD"
        if abs(self.gap_pct) < 50:
            return "MODERATE"
        return "SEVERE"

    def __repr__(self):
        status = "OK" if self.met else f"MISS({self.gap_pct:+.0f}%)"
        return f"{self.name}: {self.actual:.3g} vs {self.target:.3g} [{status}]"


class CausalChain:
    """A causal chain: spec_gap → root_cause → limiting_device → mechanism → action."""

    def __init__(self, spec_gap: SpecGap, root_cause: str, limiting_device: str,
                 mechanism: str, actions: List[Dict]):
        self.spec_gap = spec_gap
        self.root_cause = root_cause
        self.limiting_device = limiting_device
        self.mechanism = mechanism
        self.actions = actions  # [{"param": "W1", "direction": "increase", "factor": 1.5, "reason": "..."}]

    def to_dict(self) -> dict:
        return {
            "spec": self.spec_gap.name,
            "gap": f"{self.spec_gap.gap_pct:+.1f}%",
            "severity": self.spec_gap.severity,
            "root_cause": self.root_cause,
            "limiting_device": self.limiting_device,
            "mechanism": self.mechanism,
            "actions": self.actions,
        }


class SFSGenerator:
    """Generates Structured Feedback Summaries for circuit sizing."""

    def __init__(self, engine: AnalyticalEngine = None):
        self.engine = engine or AnalyticalEngine()

    def generate(self, circuit_name: str, specs: dict, results: dict,
                 op_data: Optional[dict], params: dict) -> dict:
        """Generate SFS from simulation results.

        Args:
            circuit_name: Circuit identifier
            specs: Target specs from config
            results: Simulation results (gain_dB, GBW_MHz, etc.)
            op_data: DC operating point data from DCExtractor (optional)
            params: Current sizing parameters

        Returns:
            {
                "spec_gaps": [...],
                "causal_chains": [...],
                "priority_actions": [...],
                "tradeoff_warnings": [...],
                "summary": "..."
            }
        """
        # Step 1: Compute spec gaps
        spec_gaps = self._compute_spec_gaps(specs, results)

        # Step 2: Generate causal chains for unmet specs
        causal_chains = []
        method = getattr(self, f"_diagnose_{circuit_name}", None)
        if method:
            for gap in spec_gaps:
                if not gap.met:
                    chain = method(gap, results, op_data, params)
                    if chain:
                        causal_chains.append(chain)

        # Step 3: Resolve conflicts and prioritize actions
        priority_actions = self._prioritize_actions(causal_chains, spec_gaps)

        # Step 4: Detect tradeoff warnings
        tradeoff_warnings = self._detect_tradeoffs(causal_chains, spec_gaps)

        # Step 5: Generate summary
        summary = self._generate_summary(spec_gaps, causal_chains, priority_actions)

        return {
            "spec_gaps": [str(g) for g in spec_gaps],
            "causal_chains": [c.to_dict() for c in causal_chains],
            "priority_actions": priority_actions,
            "tradeoff_warnings": tradeoff_warnings,
            "summary": summary,
        }

    def generate_reasoning_chains(self, circuit_name: str, specs: dict, results: dict,
                                     op_data: Optional[dict], params: dict,
                                     iteration: int = 0) -> List[ReasoningChain]:
        """Generate verifiable ReasoningChain objects for each unmet spec.

        This is the structured reasoning version of generate(). Each chain contains
        steps that can be independently verified by the Verifier.

        Returns:
            List of ReasoningChain, one per unmet spec
        """
        spec_gaps = self._compute_spec_gaps(specs, results)
        chains = []

        for gap in spec_gaps:
            if gap.met:
                continue

            chain = ReasoningChain(
                circuit_name=circuit_name,
                iteration=iteration,
                spec_name=gap.name,
                source="rule",
            )

            # Step 1: Observation
            chain.add_observation(
                spec_name=gap.name,
                actual=gap.actual,
                target=gap.target,
                direction=gap.direction,
                gap_pct=gap.gap_pct,
            )

            # Step 2-N: Circuit-specific reasoning
            method = getattr(self, f"_reason_{circuit_name}", None)
            if method:
                method(chain, gap, results, op_data, params)
            else:
                # Generic fallback: use parameter sensitivity heuristics
                self._reason_generic(chain, gap, results, op_data, params)

            if chain.actions:
                chains.append(chain)

        return chains

    def _reason_five_transistor_ota(self, chain: ReasoningChain, gap: SpecGap,
                                     results: dict, op_data: Optional[dict],
                                     params: dict):
        """Generate verifiable reasoning chain for 5T OTA."""
        nmos = SKY130["nmos"]
        pfet = SKY130["pfet"]
        ibias = params.get("Ibias", 50e-6)
        id_branch = ibias / 2
        w1, l1 = params["W1"], params["L1"]
        w3, l3 = params["W3"], params["L3"]
        vdd = 1.8

        vov1 = mosfet_vov_from_id(id_branch, w1, l1, nmos["mu_cox"])
        gm1 = mosfet_gm(id_branch, vov1)
        ro2 = mosfet_ro(id_branch, nmos["lambda"] * 1e-6 / l1)
        ro4 = mosfet_ro(id_branch, pfet["lambda"] * 1e-6 / l3)
        ro_out = 1 / (1/ro2 + 1/ro4)
        power_actual = results.get("power_uW", 2 * ibias * vdd * 1e6)

        if gap.name == "gain_dB":
            # Equation: gain = gm1 * (ro2 || ro4)
            chain.add_equation(
                lhs="gain",
                rhs="gm1 * (ro2 || ro4)",
                variables={"gm1": "2*Id/Vov", "ro": "1/(lambda*Id)"},
                description="5T OTA gain equation: Av = gm1 × (ro2 ∥ ro4)",
            )
            chain.add_evaluation(
                expression="gm1 = 2*Id/Vov",
                variables={"Id": id_branch, "Vov": vov1},
                result=gm1,
                unit="S",
            )
            chain.add_evaluation(
                expression="ro2 || ro4",
                variables={"ro2": ro2, "ro4": ro4},
                result=ro_out,
                unit="Ω",
            )
            gain_linear = gm1 * ro_out
            gain_db_pred = 20 * math.log10(max(gain_linear, 1e-10))
            chain.add_evaluation(
                expression="gain_dB = 20*log10(gm1 * ro_out)",
                variables={"gm1": gm1, "ro_out": ro_out},
                result=gain_db_pred,
                unit="dB",
                description=f"Predicted gain = {gain_db_pred:.1f}dB",
            )

            if ro2 < ro4:
                chain.add_diagnosis(
                    root_cause=f"NMOS ro limits gain (ro2={ro2:.0f}Ω < ro4={ro4:.0f}Ω)",
                    mechanism="gain = gm1 × (ro2∥ro4). ro2 limits because L1 short → high λ",
                    limiting_device="M1/M2",
                )
                chain.add_action("L1", "increase", 1.5,
                                  "Increase L1 → reduce λ → increase ro2",
                                  "∂ro/∂L > 0 (ro = L/(λ₀·Id))")
                chain.add_action("W1", "increase", 1.5,
                                  "Scale W1 to maintain W/L ratio",
                                  "Keep gm constant while increasing L")
            else:
                chain.add_diagnosis(
                    root_cause=f"PMOS ro limits gain (ro4={ro4:.0f}Ω < ro2={ro2:.0f}Ω)",
                    mechanism="gain = gm1 × (ro2∥ro4). ro4 limits because L3 short",
                    limiting_device="M3/M4",
                )
                chain.add_action("L3", "increase", 1.5,
                                  "Increase L3 → reduce PMOS λ → increase ro4",
                                  "∂ro/∂L > 0")
                chain.add_action("W3", "increase", 1.5,
                                  "Scale W3 to maintain current match",
                                  "Keep mirror ratio consistent")

            chain.add_side_effect("L1", "GBW_MHz", "L↑ → Cgs↑ → GBW may decrease", "medium")

        elif gap.name == "GBW_MHz":
            chain.add_equation(
                lhs="GBW",
                rhs="gm1 / (2*pi*CL)",
                variables={"gm1": "2*Id/Vov", "CL": "5pF"},
                description="GBW = gm1 / (2π·CL), need to increase gm1",
            )
            chain.add_evaluation(
                expression="gm1 = 2*Id/Vov",
                variables={"Id": id_branch, "Vov": vov1},
                result=gm1,
                unit="S",
                description=f"Current gm1 = {gm1*1e3:.2f}mS (Vov={vov1*1e3:.0f}mV)",
            )

            gbw_target = gap.target * 1e6
            gm1_needed = 2 * math.pi * gbw_target * 5e-12
            chain.add_evaluation(
                expression="gm1_needed = 2*pi*GBW_target*CL",
                variables={"GBW_target": gbw_target, "CL": 5e-12},
                result=gm1_needed,
                unit="S",
                description=f"Need gm1 = {gm1_needed*1e3:.2f}mS for target GBW",
            )

            # Power constraint check
            chain.add_constraint_check(
                constraint="power_uW <= 500",
                lhs_value=power_actual,
                rhs_value=500,
                satisfied=power_actual <= 500,
                description=f"Power budget: {power_actual:.0f}μW vs 500μW limit",
            )

            if power_actual > 400:
                chain.add_diagnosis(
                    root_cause=f"GBW limited but power-constrained ({power_actual:.0f}μW)",
                    mechanism="gm1 = sqrt(2μCox·W/L·Id). At fixed Id: increase W → lower Vov → higher gm",
                    limiting_device="M1/M2 (power-constrained)",
                )
                chain.add_action("W1", "increase", 1.5,
                                  "Increase W at fixed Id → lower Vov → higher gm",
                                  "∂gm/∂W > 0 at constant Id (gm = sqrt(2μCox·W/L·Id))")
                chain.add_side_effect("W1", "gain_dB", "W↑ → gm↑ → gain may increase", "low")
            elif vov1 > 0.25:
                chain.add_diagnosis(
                    root_cause=f"High overdrive (Vov={vov1*1e3:.0f}mV > 250mV)",
                    mechanism="High Vov → low gm for given Id. Increase W/L to reduce Vov",
                    limiting_device="M1/M2",
                )
                chain.add_action("W1", "increase", 2.0,
                                  "Increase W/L → reduce Vov → increase gm1",
                                  "Vov = sqrt(2Id/(μCox·W/L)), ∂Vov/∂W < 0")
            else:
                chain.add_diagnosis(
                    root_cause=f"Insufficient Id (Id={id_branch*1e6:.1f}μA, Vov={vov1*1e3:.0f}mV)",
                    mechanism="GBW = gm1/(2πCL). Need more gm via both more Id and lower Vov",
                    limiting_device="M5 (tail)",
                )
                chain.add_action("Ibias", "increase", 1.3,
                                  "More current → higher gm1",
                                  "gm = 2*Id/Vov, ∂gm/∂Id > 0")
                chain.add_action("W1", "increase", 1.3,
                                  "Also lower Vov for compound gm improvement",
                                  "∂gm/∂W > 0 at constant Id")
                chain.add_side_effect("Ibias", "power_uW",
                                       "Ibias↑ → power = 2·Ibias·VDD ↑", "high")

        elif gap.name == "power_uW":
            chain.add_equation(
                lhs="power",
                rhs="2 * Ibias * VDD",
                variables={"Ibias": f"{ibias*1e6:.1f}μA", "VDD": "1.8V"},
            )
            chain.add_evaluation(
                expression="2 * Ibias * VDD * 1e6",
                variables={"Ibias": ibias, "VDD": vdd},
                result=2 * ibias * vdd * 1e6,
                unit="μW",
            )
            chain.add_diagnosis(
                root_cause=f"Excessive Ibias ({ibias*1e6:.1f}μA)",
                mechanism="Power = 2×Ibias×VDD. Must reduce Ibias",
                limiting_device="M5",
            )
            chain.add_action("Ibias", "decrease", 1.3,
                              "Reduce bias current",
                              "∂power/∂Ibias > 0")
            chain.add_side_effect("Ibias", "GBW_MHz",
                                   "Ibias↓ → gm↓ → GBW↓", "high")

    def _reason_common_source_amp(self, chain: ReasoningChain, gap: SpecGap,
                                    results: dict, op_data: Optional[dict],
                                    params: dict):
        """Verifiable reasoning for CS amplifier."""
        nmos = SKY130["nmos"]
        w1, l1 = params["W1"], params["L1"]
        r_load = params.get("R_load", 10000)
        vbias = params.get("Vbias", 0.65)
        vov = max(vbias - nmos["vth"], 0.01)
        id_val = 0.5 * nmos["mu_cox"] * (w1 / l1) * vov ** 2
        gm = 2 * id_val / vov

        if gap.name == "gain_dB":
            chain.add_equation("gain", "gm * R_load",
                                {"gm": "2*Id/Vov"},
                                "CS amp gain = gm × R_load")
            chain.add_evaluation("gm * R_load",
                                  {"gm": gm, "R_load": r_load},
                                  gm * r_load, "V/V")
            chain.add_diagnosis(
                f"Low gm·Rload (gm={gm*1e3:.2f}mS, Rload={r_load:.0f}Ω)",
                "gain = gm × R_load", "M1 + R_load")
            chain.add_action("R_load", "increase", 2.0,
                              "Increase R_load for more gain",
                              "∂gain/∂R_load > 0")
            chain.add_side_effect("R_load", "BW_MHz", "R_load↑ → BW↓", "medium")
        elif gap.name == "BW_MHz":
            chain.add_equation("BW", "1/(2*pi*R_load*CL)", {"CL": "1pF"})
            chain.add_diagnosis(f"R_load too large ({r_load:.0f}Ω)",
                                 "BW = 1/(2πR_load·CL)", "R_load")
            chain.add_action("R_load", "decrease", 1.5,
                              "Decrease R_load for more BW",
                              "∂BW/∂R_load < 0")
            chain.add_side_effect("R_load", "gain_dB", "R_load↓ → gain↓", "medium")
        elif gap.name == "power_uW":
            chain.add_equation("power", "Id * VDD", {"Id": "0.5*μCox*W/L*Vov²"})
            chain.add_diagnosis("Excessive drain current", "Power = Id × VDD", "M1")
            chain.add_action("Vbias", "decrease", 1.1,
                              "Reduce Vov → lower Id",
                              "Id = 0.5*μCox*W/L*Vov², ∂Id/∂Vov > 0")

    def _reason_two_stage_miller_ota(self, chain: ReasoningChain, gap: SpecGap,
                                       results: dict, op_data: Optional[dict],
                                       params: dict):
        """Verifiable reasoning for two-stage Miller OTA."""
        ibias = params.get("Ibias", 50e-6)
        id1 = ibias / 2
        w1, l1 = params.get("W1", 10e-6), params.get("L1", 1e-6)
        cc = params.get("Cc", 5e-12)
        vdd = 1.8
        nmos = SKY130["nmos"]
        vov1 = mosfet_vov_from_id(id1, w1, l1, nmos["mu_cox"])
        gm1 = mosfet_gm(id1, vov1)
        power_actual = results.get("power_uW", 3 * ibias * vdd * 1e6)

        if gap.name == "gain_dB":
            gbw_actual = results.get("GBW_MHz", 0)
            chain.add_equation("gain", "gm1*(ro2∥ro4) × gm6*(ro6∥ro7)",
                                {"gm": "2*Id/Vov", "ro": "1/(λ·Id)"},
                                "Two-stage gain = A1 × A2")
            # Two-stage gain is highly sensitive to parameter interactions in SKY130.
            # Simple W↑ or L changes can degrade gain. Use Cc reduction cautiously.
            chain.add_diagnosis("Two-stage gain limited by complex parameter interactions. "
                                 "Simple rules often degrade gain in SKY130.",
                                 "Cc↓ may help; exploration needed for optimal point",
                                 "Multi-device interaction")
            cc = params.get("Cc", 5e-12)
            if cc > 1.5e-12:
                chain.add_action("Cc", "decrease", 1.3,
                                  "Smaller Cc reduces Miller feedback attenuation",
                                  "Less Cc → less signal attenuation in feedback path")
        elif gap.name == "GBW_MHz":
            chain.add_equation("GBW", "gm1 / (2*pi*Cc)",
                                {"gm1": "2*Id/Vov", "Cc": f"{cc*1e12:.1f}pF"},
                                "Miller GBW = gm1/(2π·Cc)")
            chain.add_evaluation("gm1", {"Id": id1, "Vov": vov1}, gm1, "S")
            chain.add_constraint_check("power_uW <= 500", power_actual, 500,
                                         power_actual <= 500)
            if power_actual > 400:
                chain.add_diagnosis(f"Power-constrained ({power_actual:.0f}μW)",
                                     "Increase W1 for more gm at fixed Id, or decrease Cc",
                                     "M1/M2 + Cc")
                chain.add_action("W1", "increase", 1.5,
                                  "More gm via lower Vov", "∂gm/∂W > 0 at const Id")
                chain.add_action("Cc", "decrease", 1.2,
                                  "Smaller Cc → higher GBW", "GBW = gm1/(2πCc)")
                chain.add_side_effect("Cc", "phase_margin_deg", "Cc↓ → PM may decrease", "high")
            else:
                chain.add_diagnosis("Low GBW = gm1/(2πCc)",
                                     "Increase gm1 or decrease Cc", "M1/M2 + Cc")
                chain.add_action("Ibias", "increase", 1.3,
                                  "More current → higher gm1", "∂gm/∂Id > 0")
                chain.add_side_effect("Ibias", "power_uW", "Ibias↑ → power↑", "high")
        elif gap.name == "phase_margin_deg":
            chain.add_equation("p2", "gm6 / CL", {"CL": "5pF"},
                                "Non-dominant pole p2 = gm6/CL. Need p2 > 2.2×GBW")
            chain.add_diagnosis("p2 too close to GBW",
                                 "Need p2 > 2.2×GBW for PM > 60°", "M6 + Cc")
            chain.add_action("W6", "increase", 2.0, "Increase gm6 → push p2 higher",
                              "p2 = gm6/CL, ∂gm6/∂W6 > 0")
            chain.add_action("Cc", "increase", 1.3, "Lower GBW → more margin from p2",
                              "GBW = gm1/(2πCc), ∂GBW/∂Cc < 0")
        elif gap.name == "power_uW":
            chain.add_equation("power", "3 * Ibias * VDD", {})
            chain.add_diagnosis(f"Total current ~3×Ibias={3*ibias*1e6:.0f}μA",
                                 "Power ≈ 3×Ibias×VDD", "Bias")
            chain.add_action("Ibias", "decrease", 1.3, "Reduce bias current",
                              "∂power/∂Ibias > 0")

    def _reason_telescopic_ota(self, chain: ReasoningChain, gap: SpecGap,
                                 results: dict, op_data: Optional[dict],
                                 params: dict):
        """Verifiable reasoning for telescopic cascode OTA."""
        ibias = params.get("Ibias", 50e-6)
        id1 = ibias / 2
        w1, l1 = params.get("W1", 10e-6), params.get("L1", 0.5e-6)
        vdd = 1.8
        nmos = SKY130["nmos"]
        vov1 = mosfet_vov_from_id(id1, w1, l1, nmos["mu_cox"])
        gm1 = mosfet_gm(id1, vov1)
        power_actual = results.get("power_uW", 5 * ibias * vdd * 1e6)

        if gap.name == "gain_dB":
            chain.add_equation("gain", "gm1 * Rout_cascode",
                                {"Rout": "(gm_cas·ro_cas)·ro_in"},
                                "Telescopic gain = gm1 × cascode Rout")
            chain.add_diagnosis("Insufficient cascode impedance",
                                 "Increase L for higher ro in cascode stack",
                                 "M3/M7 (cascode)")
            chain.add_action("L3", "increase", 1.5, "Increase cascode ro",
                              "∂ro/∂L > 0")
            chain.add_action("L7", "increase", 1.5, "Increase PMOS cascode ro",
                              "∂ro/∂L > 0")
        elif gap.name == "GBW_MHz":
            chain.add_equation("GBW", "gm1 / (2*pi*CL)",
                                {"gm1": f"{gm1*1e3:.2f}mS", "CL": "5pF"})
            chain.add_evaluation("gm1", {"Id": id1, "Vov": vov1}, gm1, "S",
                                  f"gm1={gm1*1e3:.2f}mS, Vov={vov1*1e3:.0f}mV")
            chain.add_constraint_check("power_uW <= 500", power_actual, 500,
                                         power_actual <= 500)
            if power_actual > 400:
                chain.add_diagnosis(
                    f"GBW limited, power-constrained ({power_actual:.0f}μW)",
                    "Increase W at fixed Id → lower Vov → higher gm",
                    "M1/M2")
                chain.add_action("W1", "increase", 1.5,
                                  "More gm without more current",
                                  "∂gm/∂W > 0 at constant Id")
            else:
                chain.add_diagnosis("Low gm1", "Need more current or lower Vov", "M1/M2")
                chain.add_action("Ibias", "increase", 1.3, "More current → higher gm1",
                                  "∂gm/∂Ibias > 0")
                chain.add_action("W1", "increase", 1.3, "Lower Vov → higher gm",
                                  "∂gm/∂W > 0")
                chain.add_side_effect("Ibias", "power_uW",
                                       "power=5·Ibias·VDD, Ibias↑ → power↑", "high")
        elif gap.name == "power_uW":
            chain.add_equation("power", "5 * Ibias * VDD", {})
            chain.add_evaluation("5*Ibias*VDD*1e6",
                                  {"Ibias": ibias, "VDD": vdd},
                                  5*ibias*vdd*1e6, "μW")
            chain.add_diagnosis(f"Ibias too high ({ibias*1e6:.0f}μA)",
                                 "Power=5×Ibias×VDD", "M9 (tail)")
            chain.add_action("Ibias", "decrease", 1.3, "Reduce bias current",
                              "∂power/∂Ibias > 0")

    def _reason_current_mirror(self, chain: ReasoningChain, gap: SpecGap,
                                 results: dict, op_data: Optional[dict],
                                 params: dict):
        """Verifiable reasoning for current mirror."""
        if gap.name == "mirror_error_pct":
            chain.add_equation("error", "λ·ΔVds / (1+λ·Vds)",
                                {"λ": "λ₀/L"})
            chain.add_diagnosis("Channel length modulation mismatch",
                                 "Longer L → smaller λ → less Vds sensitivity", "M1/M2")
            chain.add_action("L1", "increase", 2.0, "Longer L → smaller λ",
                              "∂λ/∂L < 0")
            chain.add_action("L2", "increase", 2.0, "Match L1 and L2", "symmetry")
        elif gap.name == "Rout_kOhm":
            chain.add_equation("Rout", "1/(lambda*Id)", {"lambda": "λ₀/L"})
            chain.add_diagnosis("Low output resistance",
                                 "Rout = 1/(λ·Id). Increase L to reduce λ", "M2")
            chain.add_action("L2", "increase", 2.0, "Longer L → higher Rout",
                              "∂Rout/∂L > 0")
        elif gap.name == "Vout_min":
            chain.add_equation("Vout_min", "Vov = sqrt(2*Id/(mu_cox*W/L))", {})
            chain.add_diagnosis("High overdrive voltage",
                                 "Vov = sqrt(2Id/(μCox·W/L)). Increase W", "M2")
            chain.add_action("W2", "increase", 2.0, "Larger W → lower Vov",
                              "∂Vov/∂W < 0")

    def _reason_folded_cascode_ota(self, chain: ReasoningChain, gap: SpecGap,
                                    results: dict, op_data: Optional[dict], params: dict):
        """Folded-cascode OTA: NMOS diff pair + ideal folds + NMOS cascode + PMOS load.

        gain ≈ gm1 × gm_casc × (ro_n || ro_p) (cascode boosted)
        GBW = gm1 / (2π·CL)
        Power = 5 × Ibias × VDD
        """
        power_val = results.get("power_uW", 0)
        gain_val = results.get("gain_dB", 0)
        gbw_val = results.get("GBW_MHz", 0)

        if gap.name == "gain_dB":
            chain.add_equation("gain", "gm1 × gm5·ro5·(ro_load)", {"gm": "2·Id/Vov"})
            chain.add_evaluation(
                expression=f"gain_dB = {gain_val:.1f}", variables={},
                result=gain_val, description=f"Current gain = {gain_val:.1f}dB"
            )
            if gbw_val < 10:  # GBW also low — increase W (helps both)
                chain.add_diagnosis(f"Gain {gain_val:.1f}dB low, GBW {gbw_val:.1f}MHz also low",
                                     "Increase W1 for more gm (helps both gain and GBW)",
                                     "M1/M2 input pair")
                chain.add_action("W1", "increase", 1.3, "More gm → gain AND GBW improve",
                                  "∂gm/∂W > 0")
            else:  # GBW OK, safe to increase W5/W7 for more gm_cascode
                chain.add_diagnosis(f"Gain {gain_val:.1f}dB < {gap.target:.1f}dB (GBW OK)",
                                     "Increase cascode W for more gm_casc",
                                     "M5/M6 cascode")
                chain.add_action("W5", "increase", 1.3, "More gm_casc → more Rout",
                                  "∂Rout/∂gm_casc > 0")

        elif gap.name == "GBW_MHz":
            chain.add_equation("GBW", "gm1 / (2π·CL)", {"gm1": "2·Id/Vov1"})
            if power_val > gap.target * 0.8:  # power-constrained
                chain.add_constraint_check("power_uW", power_val, 500, True)
                chain.add_diagnosis(f"GBW {gbw_val:.1f}MHz limited, power at {power_val:.0f}μW",
                                     "Increase W1 at fixed Ibias → lower Vov → more gm",
                                     "M1/M2 input pair")
                chain.add_action("W1", "increase", 1.5,
                                  "Wider W at fixed Id → lower Vov → higher gm → more GBW",
                                  "∂GBW/∂W > 0 (via gm)")
            else:
                chain.add_diagnosis(f"GBW {gbw_val:.1f}MHz < {gap.target:.1f}MHz, power has room",
                                     "Increase Ibias for more gm", "M1/M2 input pair")
                chain.add_action("Ibias", "increase", 1.3,
                                  "More current → higher gm → more GBW",
                                  "∂GBW/∂Ibias > 0")
                chain.add_action("W1", "increase", 1.2,
                                  "Also widen input pair", "∂GBW/∂W > 0")

        elif gap.name == "power_uW":
            chain.add_equation("power", "5 × Ibias × VDD", {})
            chain.add_diagnosis(f"Power {power_val:.0f}μW > {gap.target:.0f}μW",
                                 "Reduce Ibias. Compensate gm loss with wider W.",
                                 "tail bias")
            chain.add_action("Ibias", "decrease", 1.3,
                              "Less current → less power", "∂power/∂Ibias > 0")
            chain.add_action("W1", "increase", 1.2,
                              "Compensate gm loss from lower Ibias",
                              "∂gm/∂W > 0 at fixed Vov")

    def _reason_generic(self, chain: ReasoningChain, gap: SpecGap,
                         results: dict, op_data: Optional[dict], params: dict):
        """Generic reasoning for circuits without topology-specific rules.

        Uses parameter sensitivity heuristics: for 'maximize' specs, try
        increasing W params (more gm) and Ibias (more current). For 'minimize'
        specs (power), try decreasing Ibias.
        """
        # Simple heuristic: classify the unmet spec
        spec_name = gap.name.lower()
        is_gain = "gain" in spec_name
        is_bw = "bw" in spec_name or "gbw" in spec_name
        is_power = "power" in spec_name
        is_error = "error" in spec_name

        if is_gain and gap.direction == "maximize":
            chain.add_equation("gain", "gm × Rout", {"gm": "2·Id/Vov", "Rout": "1/(λ·Id)"})
            chain.add_diagnosis(f"Gain {gap.actual:.1f}dB < {gap.target:.1f}dB",
                                 "Need higher gm·Rout: increase L (more Rout) or W (more gm)", "input pair")
            # Find an L param to increase
            for k in params:
                if k.startswith("L") and k[1:].isdigit():
                    chain.add_action(k, "increase", 1.5, f"Longer L → higher Rout → more gain",
                                      "∂gain/∂L > 0 (via Rout)")
                    break

        elif is_bw and gap.direction == "maximize":
            chain.add_equation("BW", "gm / (2π·CL) or 1/(2π·R·CL)", {})
            chain.add_diagnosis(f"BW {gap.actual:.1f} < {gap.target:.1f}",
                                 "Need higher gm or lower R/CL", "input pair")
            for k in params:
                if k.startswith("W") and k[1:].isdigit():
                    chain.add_action(k, "increase", 1.5, f"Wider W → higher gm → more BW",
                                      "∂BW/∂W > 0")
                    break
            if "Ibias" in params:
                power_val = results.get("power_uW", 0)
                if power_val < gap.target * 0.8:  # power has room
                    chain.add_action("Ibias", "increase", 1.3, "More current → higher gm",
                                      "∂gm/∂Id > 0")

        elif is_power and gap.direction == "minimize":
            chain.add_equation("power", "N × Ibias × VDD", {})
            chain.add_diagnosis(f"Power {gap.actual:.0f}μW > {gap.target:.0f}μW",
                                 "Reduce bias current", "tail/bias")
            if "Ibias" in params:
                chain.add_action("Ibias", "decrease", 1.3, "Less current → less power",
                                  "∂power/∂Ibias > 0")

        elif is_error and gap.direction == "minimize":
            chain.add_diagnosis(f"Error {gap.actual:.1f}% > {gap.target:.1f}%",
                                 "Match transistor dimensions", "mirror pair")
            # Find W params to match
            w_params = [k for k in params if k.startswith("W")]
            if len(w_params) >= 2:
                chain.add_action(w_params[1], "increase", 1.2,
                                  f"Match {w_params[1]} to {w_params[0]}",
                                  "symmetry matching")

        else:
            # Last resort: try adjusting the largest W parameter
            w_params = [(k, v) for k, v in params.items() if k.startswith("W")]
            if w_params:
                biggest_w = max(w_params, key=lambda x: x[1])[0]
                if gap.direction == "maximize":
                    chain.add_action(biggest_w, "increase", 1.3,
                                      f"Increase {biggest_w} to improve {gap.name}",
                                      "heuristic: more W generally helps")
                else:
                    chain.add_action(biggest_w, "decrease", 1.3,
                                      f"Decrease {biggest_w} to reduce {gap.name}",
                                      "heuristic")

    def suggest_new_params(self, params: dict, sfs_result: dict, config: dict) -> dict:
        """Apply SFS actions to generate new parameter set.

        Args:
            params: Current parameters
            sfs_result: Output from generate()
            config: Circuit config (for clamping)

        Returns:
            New parameter dict
        """
        new_params = dict(params)
        param_ranges = {p["name"]: (p["min"], p["max"]) for p in config["parameters"]}

        for action in sfs_result["priority_actions"]:
            pname = action["param"]
            direction = action["direction"]
            factor = action.get("factor", 1.5)

            if pname in new_params:
                if direction == "increase":
                    new_params[pname] *= factor
                elif direction == "decrease":
                    new_params[pname] /= factor
                elif direction == "set":
                    new_params[pname] = action["value"]

                # Clamp to valid range
                if pname in param_ranges:
                    lo, hi = param_ranges[pname]
                    new_params[pname] = max(lo, min(hi, new_params[pname]))

        return new_params

    # ============ Internal Methods ============

    def _compute_spec_gaps(self, specs: dict, results: dict) -> List[SpecGap]:
        """Compute gaps for all specs."""
        gaps = []
        for spec in specs:
            name = spec["name"]
            target = spec["target"]
            direction = spec["direction"]
            actual = results.get(name, 0)
            if actual is None:
                actual = 0
            gaps.append(SpecGap(name, target, actual, direction))
        return gaps

    def _prioritize_actions(self, chains: List[CausalChain],
                            gaps: List[SpecGap]) -> List[Dict]:
        """Merge and prioritize actions from all causal chains.

        Priority rules:
        1. Severe gaps first
        2. If two chains suggest opposite actions on same param, pick the one
           for the more severe gap
        3. Limit to top-5 actions to avoid over-correction
        """
        # Collect all actions with their source severity
        all_actions = []
        severity_order = {"SEVERE": 3, "MODERATE": 2, "MILD": 1, "OK": 0}
        for chain in chains:
            sev = severity_order.get(chain.spec_gap.severity, 0)
            for action in chain.actions:
                all_actions.append({**action, "_severity": sev, "_spec": chain.spec_gap.name})

        # De-duplicate: if same param appears with conflicting directions, keep higher severity
        param_actions = {}
        for a in all_actions:
            key = a["param"]
            if key not in param_actions or a["_severity"] > param_actions[key]["_severity"]:
                param_actions[key] = a

        # Sort by severity, return top-5
        sorted_actions = sorted(param_actions.values(), key=lambda x: -x["_severity"])
        return [{k: v for k, v in a.items() if not k.startswith("_")} for a in sorted_actions[:5]]

    def _detect_tradeoffs(self, chains: List[CausalChain],
                          gaps: List[SpecGap]) -> List[str]:
        """Detect conflicting actions that indicate tradeoffs."""
        warnings = []
        param_dirs = {}  # param → [(direction, spec_name)]

        for chain in chains:
            for action in chain.actions:
                key = action["param"]
                entry = (action["direction"], chain.spec_gap.name)
                param_dirs.setdefault(key, []).append(entry)

        for param, dirs in param_dirs.items():
            directions = set(d[0] for d in dirs)
            if "increase" in directions and "decrease" in directions:
                specs_inc = [d[1] for d in dirs if d[0] == "increase"]
                specs_dec = [d[1] for d in dirs if d[0] == "decrease"]
                warnings.append(
                    f"Tradeoff on {param}: increase for {specs_inc} vs decrease for {specs_dec}"
                )

        return warnings

    def _generate_summary(self, gaps: List[SpecGap], chains: List[CausalChain],
                          actions: List[Dict]) -> str:
        """Generate human-readable summary."""
        met = [g for g in gaps if g.met]
        unmet = [g for g in gaps if not g.met]

        lines = []
        if not unmet:
            lines.append("All specs met!")
        else:
            lines.append(f"{len(unmet)}/{len(gaps)} specs unmet:")
            for g in unmet:
                lines.append(f"  - {g}")

        if chains:
            lines.append("\nRoot causes:")
            for c in chains:
                lines.append(f"  - {c.spec_gap.name}: {c.root_cause} ({c.limiting_device})")

        if actions:
            lines.append("\nRecommended actions:")
            for a in actions:
                lines.append(f"  - {a['direction']} {a['param']} by {a.get('factor', '?')}x: {a.get('reason', '')}")

        return "\n".join(lines)

    # ============ Circuit-Specific Diagnosis ============

    def _diagnose_five_transistor_ota(self, gap: SpecGap, results: dict,
                                       op_data: Optional[dict], params: dict) -> Optional[CausalChain]:
        """Diagnose 5T OTA spec violations."""
        nmos = SKY130["nmos"]
        pfet = SKY130["pfet"]
        ibias = params.get("Ibias", 50e-6)
        id_branch = ibias / 2

        if gap.name == "gain_dB":
            # Gain = gm1 * (ro2 || ro4)
            # Low gain → either gm1 too low or ro too low
            w1, l1 = params["W1"], params["L1"]
            w3, l3 = params["W3"], params["L3"]

            vov1 = mosfet_vov_from_id(id_branch, w1, l1, nmos["mu_cox"])
            gm1 = mosfet_gm(id_branch, vov1)
            ro2 = mosfet_ro(id_branch, nmos["lambda"] * 1e-6 / l1)
            ro4 = mosfet_ro(id_branch, pfet["lambda"] * 1e-6 / l3)

            if ro2 < ro4:
                # NMOS output resistance is limiting
                return CausalChain(
                    gap,
                    root_cause=f"Low output resistance (ro_nmos={ro2:.0f}Ω < ro_pmos={ro4:.0f}Ω)",
                    limiting_device="M1/M2 (input pair)",
                    mechanism="gain = gm1 × (ro2∥ro4). ro2 limits because L1 is short → high λ",
                    actions=[
                        {"param": "L1", "direction": "increase", "factor": 1.5,
                         "reason": "Increase L1 to reduce λ and increase ro2"},
                        {"param": "W1", "direction": "increase", "factor": 1.5,
                         "reason": "Increase W1 to maintain W/L (keep gm)"},
                    ]
                )
            else:
                return CausalChain(
                    gap,
                    root_cause=f"Low output resistance (ro_pmos={ro4:.0f}Ω < ro_nmos={ro2:.0f}Ω)",
                    limiting_device="M3/M4 (PMOS load)",
                    mechanism="gain = gm1 × (ro2∥ro4). ro4 limits because L3 is short → high λ",
                    actions=[
                        {"param": "L3", "direction": "increase", "factor": 1.5,
                         "reason": "Increase L3 to reduce PMOS λ and increase ro4"},
                        {"param": "W3", "direction": "increase", "factor": 1.5,
                         "reason": "Increase W3 to maintain W/L (keep current match)"},
                    ]
                )

        elif gap.name == "GBW_MHz":
            # GBW = gm1 / (2π CL), where gm1 = sqrt(2 * μCox * W/L * Id)
            # Three knobs: increase Id, increase W/L, or decrease L
            w1, l1 = params["W1"], params["L1"]
            vov1 = mosfet_vov_from_id(id_branch, w1, l1, nmos["mu_cox"])

            # Check if power spec exists and is close to limit
            power_actual = results.get("power_uW", 0)
            power_tight = any(
                s.name == "power_uW" and s.actual > s.target * 0.7
                for s in self._compute_spec_gaps(
                    [{"name": "power_uW", "target": 500, "direction": "minimize"}],
                    results
                )
            ) if power_actual else False

            if vov1 > 0.25:
                # High Vov → increase W to lower it
                return CausalChain(
                    gap,
                    root_cause=f"High overdrive voltage (Vov1={vov1*1e3:.0f}mV > 250mV)",
                    limiting_device="M1/M2 (input pair)",
                    mechanism="GBW = gm1/(2πCL). gm1 = 2Id/Vov. High Vov → low gm for given Id",
                    actions=[
                        {"param": "W1", "direction": "increase", "factor": 2.0,
                         "reason": "Increase W/L to reduce Vov → increase gm1"},
                    ]
                )
            elif power_tight or power_actual > 400:
                # Power-constrained: can't increase Ibias. Use W/L knob instead.
                # gm = sqrt(2 * μCox * W/L * Id), so increasing W at fixed Id still helps
                return CausalChain(
                    gap,
                    root_cause=f"GBW limited but power-constrained (power={power_actual:.0f}μW)",
                    limiting_device="M1/M2 (input pair)",
                    mechanism="gm1 = sqrt(2μCox·W/L·Id). Increase W1 at fixed Id → lower Vov → higher gm. "
                              "Also try shorter L1 for less parasitic cap (but hurts gain).",
                    actions=[
                        {"param": "W1", "direction": "increase", "factor": 1.5,
                         "reason": "Increase W to get more gm without more current"},
                        {"param": "L1", "direction": "decrease", "factor": 1.2,
                         "reason": "Shorter L for less Cgs (slight gain tradeoff)"},
                    ]
                )
            else:
                # Power has room: increase Ibias + W
                return CausalChain(
                    gap,
                    root_cause=f"Insufficient drain current (Id={id_branch*1e6:.1f}μA, Vov={vov1*1e3:.0f}mV)",
                    limiting_device="M5 (tail current source)",
                    mechanism="GBW = gm1/(2πCL). gm1 = 2Id/Vov. Increase both Id and W/L for max gm",
                    actions=[
                        {"param": "Ibias", "direction": "increase", "factor": 1.3,
                         "reason": "Moderate Ibias increase"},
                        {"param": "W1", "direction": "increase", "factor": 1.3,
                         "reason": "Increase W1 to also lower Vov → compound gm improvement"},
                        {"param": "W5", "direction": "increase", "factor": 1.3,
                         "reason": "Scale tail transistor with Ibias"},
                    ]
                )

        elif gap.name == "power_uW":
            # Power = 2 * Ibias * VDD
            return CausalChain(
                gap,
                root_cause=f"Excessive bias current (Ibias={ibias*1e6:.1f}μA)",
                limiting_device="M5 (tail current source)",
                mechanism="Power = 2×Ibias×VDD. Reducing Ibias directly reduces power",
                actions=[
                    {"param": "Ibias", "direction": "decrease", "factor": 1.3,
                     "reason": "Reduce bias current to lower power"},
                    {"param": "W5", "direction": "decrease", "factor": 1.3,
                     "reason": "Scale tail transistor down with Ibias"},
                ]
            )

        elif gap.name == "phase_margin_deg":
            # 5T OTA is single pole → PM should always be ~90° (or 180° in sim)
            # PM issue usually means parasitic poles or wrong measurement
            return CausalChain(
                gap,
                root_cause="Parasitic poles or measurement artifact",
                limiting_device="Output node",
                mechanism="5T OTA is single-pole. Low PM suggests parasitic pole from large W",
                actions=[
                    {"param": "W1", "direction": "decrease", "factor": 1.3,
                     "reason": "Reduce input capacitance"},
                    {"param": "W3", "direction": "decrease", "factor": 1.3,
                     "reason": "Reduce mirror capacitance at output"},
                ]
            )

        return None

    def _diagnose_common_source_amp(self, gap: SpecGap, results: dict,
                                     op_data: Optional[dict], params: dict) -> Optional[CausalChain]:
        """Diagnose common source amplifier spec violations."""
        nmos = SKY130["nmos"]

        if gap.name == "gain_dB":
            # gain = gm * R_load
            r_load = params.get("R_load", 10000)
            w1, l1 = params["W1"], params["L1"]
            vbias = params.get("Vbias", 0.65)
            vov = max(vbias - nmos["vth"], 0.01)
            id_val = 0.5 * nmos["mu_cox"] * (w1 / l1) * vov ** 2
            gm = 2 * id_val / vov

            return CausalChain(
                gap,
                root_cause=f"Low gm×Rload product (gm={gm*1e3:.2f}mS, Rload={r_load:.0f}Ω)",
                limiting_device="M1",
                mechanism="gain = gm × R_load",
                actions=[
                    {"param": "R_load", "direction": "increase", "factor": 2.0,
                     "reason": "Increase R_load for more gain (at cost of BW)"},
                    {"param": "W1", "direction": "increase", "factor": 1.5,
                     "reason": "Increase W/L to increase gm"},
                ]
            )

        elif gap.name == "BW_MHz":
            r_load = params.get("R_load", 10000)
            return CausalChain(
                gap,
                root_cause=f"R_load too large ({r_load:.0f}Ω)",
                limiting_device="R_load",
                mechanism="BW = 1/(2π R_load CL). Large R_load limits bandwidth",
                actions=[
                    {"param": "R_load", "direction": "decrease", "factor": 1.5,
                     "reason": "Decrease R_load for more BW (at cost of gain)"},
                ]
            )

        elif gap.name == "power_uW":
            return CausalChain(
                gap,
                root_cause="Excessive drain current",
                limiting_device="M1",
                mechanism="Power = Id × VDD. Reduce W/L or Vbias",
                actions=[
                    {"param": "Vbias", "direction": "decrease", "factor": 1.1,
                     "reason": "Reduce Vov to lower Id"},
                ]
            )
        return None

    def _diagnose_two_stage_miller_ota(self, gap: SpecGap, results: dict,
                                        op_data: Optional[dict], params: dict) -> Optional[CausalChain]:
        """Diagnose two-stage Miller OTA spec violations."""
        ibias = params.get("Ibias", 50e-6)

        if gap.name == "gain_dB":
            # Two-stage miller gain is highly sensitive to parameter interactions.
            # Simple rules (W↑ or L↓) often degrade gain in SKY130.
            # Best handled by Phase 3 exploration or LLM reasoning.
            # Use conservative Cc decrease which indirectly helps gain margin.
            cc = params.get("Cc", 5e-12)
            actions = []
            if cc > 1.5e-12:
                actions.append({"param": "Cc", "direction": "decrease", "factor": 1.3,
                                "reason": "Smaller Cc reduces Miller feedback, may improve gain"})
            return CausalChain(
                gap,
                root_cause="Two-stage gain limited by SKY130 process (high λ, parasitic C)",
                limiting_device="Complex interaction between stages",
                mechanism="gain = A1×A2. Parameter interactions make simple rules ineffective.",
                actions=actions,
            )

        elif gap.name == "GBW_MHz":
            power_actual = results.get("power_uW", 0)
            if power_actual > 400:
                # Power-constrained: don't increase Ibias
                return CausalChain(
                    gap,
                    root_cause=f"GBW limited but power-constrained (power={power_actual:.0f}μW)",
                    limiting_device="M1/M2 + Cc",
                    mechanism="GBW = gm1/(2πCc). Increase W1 for more gm at fixed Id, or decrease Cc",
                    actions=[
                        {"param": "W1", "direction": "increase", "factor": 1.5,
                         "reason": "More gm at fixed current via lower Vov"},
                        {"param": "Cc", "direction": "decrease", "factor": 1.2,
                         "reason": "Smaller Cc → higher GBW (watch PM)"},
                    ]
                )
            else:
                return CausalChain(
                    gap,
                    root_cause="Low GBW = gm1/(2πCc)",
                    limiting_device="M1/M2 + Cc",
                    mechanism="GBW = gm1/(2πCc). Increase gm1 or decrease Cc",
                    actions=[
                        {"param": "Ibias", "direction": "increase", "factor": 1.3,
                         "reason": "More current → higher gm1"},
                        {"param": "W1", "direction": "increase", "factor": 1.3,
                         "reason": "Higher W/L → lower Vov → higher gm at same Id"},
                    ]
                )

        elif gap.name == "phase_margin_deg":
            return CausalChain(
                gap,
                root_cause="Non-dominant pole too close to GBW",
                limiting_device="M6 (2nd stage) + Cc",
                mechanism="PM depends on p2=gm6/CL vs GBW. Need p2 > 2.2×GBW",
                actions=[
                    {"param": "W6", "direction": "increase", "factor": 2.0,
                     "reason": "Increase gm6 → push p2 higher"},
                    {"param": "Cc", "direction": "increase", "factor": 1.3,
                     "reason": "Larger Cc → lower GBW → more margin from p2"},
                    {"param": "Rz", "direction": "increase", "factor": 1.5,
                     "reason": "Nulling resistor to cancel RHP zero"},
                ]
            )

        elif gap.name == "power_uW":
            return CausalChain(
                gap,
                root_cause=f"Excessive total current (~3×Ibias={3*ibias*1e6:.0f}μA)",
                limiting_device="Bias network",
                mechanism="Power ≈ 3×Ibias×VDD for two-stage",
                actions=[
                    {"param": "Ibias", "direction": "decrease", "factor": 1.3,
                     "reason": "Reduce bias current"},
                ]
            )
        return None

    def _diagnose_telescopic_ota(self, gap: SpecGap, results: dict,
                                  op_data: Optional[dict], params: dict) -> Optional[CausalChain]:
        """Diagnose telescopic OTA spec violations."""
        ibias = params.get("Ibias", 50e-6)

        if gap.name == "gain_dB":
            return CausalChain(
                gap,
                root_cause="Insufficient cascode output impedance",
                limiting_device="Cascode devices (M3, M7)",
                mechanism="gain = gm1 × Rout_cascode. Rout = (gm_cas × ro_cas) × ro_input",
                actions=[
                    {"param": "L3", "direction": "increase", "factor": 1.5,
                     "reason": "Increase cascode ro for higher output impedance"},
                    {"param": "L7", "direction": "increase", "factor": 1.5,
                     "reason": "Increase PMOS cascode ro"},
                    {"param": "L1", "direction": "increase", "factor": 1.3,
                     "reason": "Increase input pair ro (cascoded, so less critical)"},
                ]
            )

        elif gap.name == "GBW_MHz":
            # GBW = gm1/(2πCL). Power = 5*Ibias*VDD for telescopic.
            power_actual = results.get("power_uW", 0)

            if power_actual > 400:
                # Power-constrained: don't increase Ibias
                return CausalChain(
                    gap,
                    root_cause=f"GBW limited but power-constrained (power={power_actual:.0f}μW)",
                    limiting_device="M1/M2 (input pair)",
                    mechanism="gm1 = sqrt(2μCox·W/L·Id). Increase W1 at fixed Id → lower Vov → higher gm. "
                              "Also try shorter L1 for less Cgs.",
                    actions=[
                        {"param": "W1", "direction": "increase", "factor": 1.5,
                         "reason": "Increase W to get more gm without more current"},
                        {"param": "L1", "direction": "decrease", "factor": 1.2,
                         "reason": "Shorter L for less Cgs (slight gain tradeoff)"},
                    ]
                )
            else:
                return CausalChain(
                    gap,
                    root_cause="Low gm1",
                    limiting_device="M1/M2 (input pair)",
                    mechanism="GBW = gm1/(2πCL). Need more current or lower Vov",
                    actions=[
                        {"param": "Ibias", "direction": "increase", "factor": 1.3,
                         "reason": "More current → higher gm1"},
                        {"param": "W1", "direction": "increase", "factor": 1.3,
                         "reason": "Lower Vov → higher gm at same Id"},
                    ]
                )

        elif gap.name == "power_uW":
            return CausalChain(
                gap,
                root_cause=f"Bias current too high (Ibias={ibias*1e6:.0f}μA)",
                limiting_device="M9 (tail)",
                mechanism="Power = 5×Ibias×VDD for telescopic (3 bias branches + signal)",
                actions=[
                    {"param": "Ibias", "direction": "decrease", "factor": 1.3,
                     "reason": "Reduce bias current"},
                    {"param": "W9", "direction": "decrease", "factor": 1.3,
                     "reason": "Scale tail transistor with Ibias"},
                ]
            )

        elif gap.name == "phase_margin_deg":
            return CausalChain(
                gap,
                root_cause="Parasitic poles from cascode stack",
                limiting_device="Cascode nodes",
                mechanism="Telescopic has internal poles at cascode nodes. Reduce W to lower Cgs",
                actions=[
                    {"param": "W3", "direction": "decrease", "factor": 1.3,
                     "reason": "Reduce parasitic cap at cascode node"},
                    {"param": "W7", "direction": "decrease", "factor": 1.3,
                     "reason": "Reduce parasitic cap at PMOS cascode node"},
                ]
            )
        return None

    def _diagnose_current_mirror(self, gap: SpecGap, results: dict,
                                  op_data: Optional[dict], params: dict) -> Optional[CausalChain]:
        """Diagnose current mirror spec violations."""
        if gap.name == "mirror_error_pct":
            return CausalChain(
                gap,
                root_cause="Channel length modulation mismatch",
                limiting_device="M1, M2",
                mechanism="Error from Vds mismatch × λ. Longer L reduces λ",
                actions=[
                    {"param": "L1", "direction": "increase", "factor": 2.0,
                     "reason": "Longer L → smaller λ → less Vds sensitivity"},
                    {"param": "L2", "direction": "increase", "factor": 2.0,
                     "reason": "Match L1 and L2"},
                ]
            )

        elif gap.name == "Rout_kOhm":
            return CausalChain(
                gap,
                root_cause="Low output resistance",
                limiting_device="M2",
                mechanism="Rout = 1/(λ×Id). Increase L to reduce λ",
                actions=[
                    {"param": "L2", "direction": "increase", "factor": 2.0,
                     "reason": "Longer L → higher Rout"},
                ]
            )

        elif gap.name == "Vout_min":
            return CausalChain(
                gap,
                root_cause="High overdrive voltage",
                limiting_device="M2",
                mechanism="Vout_min = Vov = sqrt(2Id/(μCox W/L)). Increase W/L",
                actions=[
                    {"param": "W2", "direction": "increase", "factor": 2.0,
                     "reason": "Larger W → lower Vov → lower Vout_min"},
                ]
            )
        return None
