"""Structured Reasoning Chain for Verifiable Circuit Sizing Decisions.

Each sizing decision is decomposed into a chain of steps, where every step
has a mathematical justification that can be independently verified.

This is the core data structure that differentiates SizingReasoningAgent
from all existing LLM-based sizing methods:
- EEsizer/HeaRT/AutoSizer: LLM outputs parameter values (opaque)
- Ours: LLM outputs a reasoning chain (transparent, verifiable)
"""

from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Optional, Any
import json
import time


class StepType(Enum):
    """Types of reasoning steps."""
    OBSERVATION = "observation"       # Observe current state vs target
    EQUATION = "equation"             # State a governing equation
    EVALUATION = "evaluation"         # Evaluate a quantity numerically
    CONSTRAINT_CHECK = "constraint"   # Check a design constraint
    DIAGNOSIS = "diagnosis"           # Identify root cause
    ACTION = "action"                 # Propose parameter change
    SIDE_EFFECT = "side_effect"       # Analyze side effects of action
    SATURATION_GUARD = "saturation"   # Check device operating region


class VerificationStatus(Enum):
    """Result of verifying a reasoning step."""
    VERIFIED = "verified"       # Step is mathematically correct
    FAILED = "failed"           # Step contains an error
    UNVERIFIABLE = "unverifiable"  # Cannot be checked (e.g., heuristic)
    WARNING = "warning"         # Correct but with caveats
    SKIPPED = "skipped"         # Not checked


@dataclass
class ReasoningStep:
    """A single step in the reasoning chain.

    Each step has:
    - A natural language description (for human readability)
    - A formal representation (for machine verification)
    - A verification result (filled in by the Verifier)
    """
    step_type: StepType
    description: str               # Human-readable explanation
    formal: Dict[str, Any]         # Machine-verifiable representation
    verification: VerificationStatus = VerificationStatus.SKIPPED
    verification_detail: str = ""  # Explanation of verification result

    def to_dict(self) -> dict:
        return {
            "type": self.step_type.value,
            "description": self.description,
            "formal": self.formal,
            "verified": self.verification.value,
            "detail": self.verification_detail,
        }


@dataclass
class ReasoningChain:
    """A complete reasoning chain for one sizing iteration.

    Represents the full decision process:
    observation → equation → evaluation → constraint → diagnosis → action → side_effect
    """
    circuit_name: str
    iteration: int
    spec_name: str                  # Which spec gap triggered this chain
    steps: List[ReasoningStep] = field(default_factory=list)
    timestamp: float = field(default_factory=time.time)
    source: str = "rule"            # "rule" or "llm"

    # Final action summary (extracted from ACTION steps)
    actions: List[Dict] = field(default_factory=list)

    @property
    def is_verified(self) -> bool:
        """True if all verifiable steps passed."""
        for step in self.steps:
            if step.verification == VerificationStatus.FAILED:
                return False
        return True

    @property
    def verification_summary(self) -> str:
        """Summary of verification results."""
        counts = {}
        for step in self.steps:
            status = step.verification.value
            counts[status] = counts.get(status, 0) + 1
        parts = [f"{v}:{k}" for k, v in sorted(counts.items())]
        return " | ".join(parts)

    def add_observation(self, spec_name: str, actual: float, target: float,
                        direction: str, gap_pct: float) -> 'ReasoningChain':
        """Add an observation step."""
        met = (actual >= target) if direction == "maximize" else (actual <= target)
        self.steps.append(ReasoningStep(
            step_type=StepType.OBSERVATION,
            description=f"{spec_name} = {actual:.4g} vs target {target:.4g} "
                        f"({'MET' if met else f'GAP {gap_pct:+.1f}%'})",
            formal={
                "spec": spec_name,
                "actual": actual,
                "target": target,
                "direction": direction,
                "gap_pct": gap_pct,
                "met": met,
            }
        ))
        return self

    def add_equation(self, lhs: str, rhs: str, variables: Dict[str, str],
                     description: str = "") -> 'ReasoningChain':
        """Add an equation step.

        Args:
            lhs: Left-hand side (e.g., "GBW")
            rhs: Right-hand side expression (e.g., "gm1 / (2*pi*CL)")
            variables: Variable definitions (e.g., {"gm1": "2*Id/Vov"})
            description: Human-readable explanation
        """
        self.steps.append(ReasoningStep(
            step_type=StepType.EQUATION,
            description=description or f"{lhs} = {rhs}",
            formal={
                "lhs": lhs,
                "rhs": rhs,
                "variables": variables,
            }
        ))
        return self

    def add_evaluation(self, expression: str, variables: Dict[str, float],
                       result: float, unit: str = "",
                       description: str = "") -> 'ReasoningChain':
        """Add a numerical evaluation step.

        Args:
            expression: The expression being evaluated
            variables: Variable values used
            result: Computed result
            unit: Unit of result
        """
        self.steps.append(ReasoningStep(
            step_type=StepType.EVALUATION,
            description=description or f"{expression} = {result:.4g} {unit}",
            formal={
                "expression": expression,
                "variables": variables,
                "result": result,
                "unit": unit,
            }
        ))
        return self

    def add_constraint_check(self, constraint: str, lhs_value: float,
                              rhs_value: float, satisfied: bool,
                              description: str = "") -> 'ReasoningChain':
        """Add a constraint check step.

        Args:
            constraint: Constraint expression (e.g., "power <= 500uW")
            lhs_value: Left-hand side value
            rhs_value: Right-hand side value
            satisfied: Whether constraint is satisfied
        """
        self.steps.append(ReasoningStep(
            step_type=StepType.CONSTRAINT_CHECK,
            description=description or f"Check: {constraint} → "
                        f"{'SATISFIED' if satisfied else 'VIOLATED'}",
            formal={
                "constraint": constraint,
                "lhs_value": lhs_value,
                "rhs_value": rhs_value,
                "satisfied": satisfied,
            }
        ))
        return self

    def add_diagnosis(self, root_cause: str, mechanism: str,
                       limiting_device: str = "",
                       description: str = "") -> 'ReasoningChain':
        """Add a diagnosis step."""
        self.steps.append(ReasoningStep(
            step_type=StepType.DIAGNOSIS,
            description=description or f"Root cause: {root_cause}",
            formal={
                "root_cause": root_cause,
                "mechanism": mechanism,
                "limiting_device": limiting_device,
            }
        ))
        return self

    def add_action(self, param: str, direction: str, factor: float,
                    reason: str, equation_basis: str = "") -> 'ReasoningChain':
        """Add an action step.

        Args:
            param: Parameter to adjust
            direction: "increase" or "decrease"
            factor: Multiplication factor
            reason: Why this action helps
            equation_basis: The equation justifying this action
                           (e.g., "d(gm)/d(W) > 0 at constant Id")
        """
        action = {
            "param": param,
            "direction": direction,
            "factor": factor,
            "reason": reason,
            "equation_basis": equation_basis,
        }
        self.steps.append(ReasoningStep(
            step_type=StepType.ACTION,
            description=f"{direction} {param} by {factor}x: {reason}",
            formal=action,
        ))
        self.actions.append(action)
        return self

    def add_side_effect(self, action_param: str, affected_spec: str,
                         effect: str, severity: str = "low",
                         description: str = "") -> 'ReasoningChain':
        """Add a side effect analysis step."""
        self.steps.append(ReasoningStep(
            step_type=StepType.SIDE_EFFECT,
            description=description or f"Side effect of {action_param}: {effect}",
            formal={
                "action_param": action_param,
                "affected_spec": affected_spec,
                "effect": effect,
                "severity": severity,
            }
        ))
        return self

    def add_saturation_guard(self, device: str, vds: float, vov: float,
                               in_saturation: bool,
                               description: str = "") -> 'ReasoningChain':
        """Add a saturation region check."""
        self.steps.append(ReasoningStep(
            step_type=StepType.SATURATION_GUARD,
            description=description or f"{device}: Vds={vds*1e3:.0f}mV vs "
                        f"Vov={vov*1e3:.0f}mV → "
                        f"{'IN SAT' if in_saturation else 'WARNING: may leave saturation'}",
            formal={
                "device": device,
                "vds": vds,
                "vov": vov,
                "in_saturation": in_saturation,
                "margin": vds - vov,
            }
        ))
        return self

    def to_dict(self) -> dict:
        return {
            "circuit": self.circuit_name,
            "iteration": self.iteration,
            "spec": self.spec_name,
            "source": self.source,
            "steps": [s.to_dict() for s in self.steps],
            "actions": self.actions,
            "verified": self.is_verified,
            "verification_summary": self.verification_summary,
        }

    def to_readable(self) -> str:
        """Generate human-readable reasoning trace."""
        lines = [
            f"=== Reasoning Chain: {self.spec_name} (iter {self.iteration}) ===",
            f"Source: {self.source}",
            "",
        ]
        for i, step in enumerate(self.steps, 1):
            status = {
                VerificationStatus.VERIFIED: "✓",
                VerificationStatus.FAILED: "✗",
                VerificationStatus.WARNING: "⚠",
                VerificationStatus.UNVERIFIABLE: "?",
                VerificationStatus.SKIPPED: "-",
            }.get(step.verification, "-")

            lines.append(f"  [{status}] Step {i} ({step.step_type.value}): {step.description}")
            if step.verification_detail:
                lines.append(f"      Detail: {step.verification_detail}")

        if self.actions:
            lines.append("\n  Actions:")
            for a in self.actions:
                lines.append(f"    → {a['direction']} {a['param']} by {a['factor']}x")

        lines.append(f"\n  Verification: {self.verification_summary}")
        return "\n".join(lines)


@dataclass
class SizingTrace:
    """Complete trace of a sizing session — all reasoning chains across iterations."""
    circuit_name: str
    chains: List[ReasoningChain] = field(default_factory=list)
    total_sims: int = 0
    total_llm_calls: int = 0

    def add_chain(self, chain: ReasoningChain):
        self.chains.append(chain)

    def to_readable(self) -> str:
        """Full readable trace."""
        lines = [
            f"╔══════════════════════════════════════════════╗",
            f"║  Sizing Trace: {self.circuit_name:<30}║",
            f"║  {len(self.chains)} reasoning chains, "
            f"{self.total_sims} sims, {self.total_llm_calls} LLM calls  ║",
            f"╚══════════════════════════════════════════════╝",
            "",
        ]
        for chain in self.chains:
            lines.append(chain.to_readable())
            lines.append("")
        return "\n".join(lines)

    def save(self, filepath: str):
        """Save trace to JSON."""
        data = {
            "circuit": self.circuit_name,
            "total_sims": self.total_sims,
            "total_llm_calls": self.total_llm_calls,
            "chains": [c.to_dict() for c in self.chains],
        }
        with open(filepath, "w") as f:
            json.dump(data, f, indent=2, default=str)
