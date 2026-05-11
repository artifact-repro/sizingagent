"""Circuit topology knowledge base.

Provides structured knowledge about circuit topologies for LLM prompting
and analytical engine. Each entry describes the topology's key equations,
parameter sensitivities, and design tradeoffs.
"""

CIRCUIT_KNOWLEDGE = {
    "current_mirror": {
        "topology": "Simple NMOS current mirror",
        "key_equations": [
            "Iout/Iref = (W2/L2) / (W1/L1)",
            "mirror_error = |Iout - Iref| / Iref * 100",
            "Rout = ro = 1/(lambda * Id)",
            "Vout_min = Vov = sqrt(2*Id*L / (mu_cox*W))"
        ],
        "tradeoffs": [
            "L↑ → Rout↑ but Vout_min↑ (headroom loss)",
            "W↑ → Vout_min↓ but area↑ and mismatch↓",
        ],
        "design_rules": [
            "Match W/L ratios precisely for low mirror error",
            "Use L >= 1um for reasonable Rout (>100kOhm)",
        ],
    },
    "five_transistor_ota": {
        "topology": "5-transistor OTA (NMOS diff pair + PMOS current mirror load)",
        "key_equations": [
            "gain = gm1 * (ro2 || ro4)",
            "GBW = gm1 / (2*pi*CL)",
            "PM ≈ 90° - arctan(GBW/p2) where p2 is 2nd pole",
            "gm1 = 2*Id/Vov = sqrt(2*mu_cox*W/L*Id)",
            "power = 2 * Ibias * VDD"
        ],
        "tradeoffs": [
            "GBW vs Power: GBW = gm/(2πCL), gm ~ sqrt(Id), power ~ Id",
            "Gain vs GBW: gain ~ gm*ro ~ sqrt(Id)/Id = 1/sqrt(Id), higher Id = lower gain but higher GBW",
            "Power-constrained GBW: increase W (lower Vov → higher gm at same Id)",
        ],
        "design_rules": [
            "Start with Ibias from power budget: Ibias = power_max / (2*VDD)",
            "GBW sets gm: gm = 2*pi*GBW*CL",
            "Gain sets L: longer L = higher ro = higher gain (but SKY130: check!)",
            "SKY130 short-channel: shorter L may give higher gain (gm/gds peaks at L~0.5um)",
        ],
    },
    "two_stage_miller_ota": {
        "topology": "Two-stage Miller compensated OTA",
        "key_equations": [
            "gain = A1 * A2 = [gm1*(ro2||ro4)] * [gm6*(ro6||ro7)]",
            "GBW = gm1 / (2*pi*Cc)",
            "p2 = gm6 / CL (non-dominant pole)",
            "PM requirement: p2 > 2.2 * GBW for PM > 60°",
            "Rz ≈ 1/gm6 (nulling resistor to cancel RHP zero)"
        ],
        "tradeoffs": [
            "GBW vs PM: GBW = gm1/(2πCc), p2 = gm6/CL. For PM: need p2 >> GBW → need large gm6",
            "Gain vs GBW: both stages contribute gain, but Cc limits GBW",
            "Small Cc → high GBW but poor PM; Large Cc → good PM but low GBW",
            "SKY130 specific: W↑ for gain can DECREASE gain due to parasitic C effects",
        ],
        "design_rules": [
            "Use small Cc (2-3pF) for high GBW, compensate PM with Rz",
            "Short L1/L3 (0.5um) in SKY130 for best gm/gds ratio",
            "Large W6 for p2 > 2.2*GBW",
            "Rz ≈ 1/gm6 to cancel RHP zero",
        ],
    },
    "telescopic_ota": {
        "topology": "Telescopic cascode OTA (NMOS input, PMOS cascode load)",
        "key_equations": [
            "gain = gm1 * Rout_cascode",
            "Rout = (gm_cascode * ro_cascode * ro_input)",
            "GBW = gm1 / (2*pi*CL)",
            "power = N_branches * Ibias * VDD"
        ],
        "tradeoffs": [
            "Gain vs Swing: cascode stacking reduces output swing",
            "GBW vs Power: same as 5T OTA",
        ],
        "design_rules": [
            "Cascode devices need careful Vds biasing",
            "Input pair sizing dominates GBW",
            "Load cascode sizing affects output swing",
        ],
    },
    "folded_cascode_ota": {
        "topology": "Folded cascode OTA (NMOS input, folded PMOS cascode)",
        "key_equations": [
            "gain = gm1 * Rout_folded_cascode",
            "GBW = gm1 / (2*pi*CL)",
            "power = N_branches * Ibias * VDD (typically 4-5 branches)"
        ],
        "tradeoffs": [
            "Wider input CM range than telescopic",
            "More power (more current branches)",
            "GBW vs Power: limited by total current budget",
        ],
        "design_rules": [
            "W5 (cascode) dominates GBW sensitivity",
            "Ibias → GBW sensitivity is highest (~3x)",
            "Short L1 (0.5um) for best gain in SKY130",
        ],
    },
    "ldo_regulator": {
        "topology": "LDO: error amplifier (5T OTA) + PMOS pass transistor + resistive divider",
        "key_equations": [
            "Vout = Vref * (R1+R2)/R2",
            "PSRR ≈ 1/(1 + loop_gain)",
            "loop_gain = A_ea * gm_pass * (Rout_pass || Rload)",
            "dropout = Vds_pass_min ≈ Vov_pass"
        ],
        "tradeoffs": [
            "Dropout vs current capability: larger Wpass → lower dropout but higher gate cap",
            "PSRR vs BW: high loop gain improves PSRR but may reduce stability",
        ],
        "design_rules": [
            "Error amp gain sets PSRR and accuracy",
            "Large Wpass for low dropout",
            "R1/R2 ratio sets output voltage",
        ],
    },
    "three_stage_ota": {
        "topology": "Three-stage nested Miller compensated OTA (NMCNR)",
        "key_equations": [
            "gain = A1 * A2 * A3",
            "Nested compensation: Cc1 (stage 1→3), Cc2 (stage 2→3)",
            "Rz1, Rz2 for zero cancellation"
        ],
        "tradeoffs": [
            "Very high gain possible but stability is critical",
            "Three nested feedback loops make compensation complex",
            "17 parameters create a high-dimensional search space",
        ],
        "design_rules": [
            "Start with all stages at moderate L (0.5um)",
            "Cc1 > Cc2 for proper nesting",
            "Rz values critical for stability",
            "This circuit benefits most from LLM reasoning (too complex for simple rules)",
        ],
    },
}


def get_knowledge(circuit_name):
    """Get knowledge for a circuit, or generic knowledge if not found."""
    return CIRCUIT_KNOWLEDGE.get(circuit_name, {
        "topology": f"Unknown topology: {circuit_name}",
        "key_equations": [],
        "tradeoffs": [],
        "design_rules": ["Use generic SFS rules or LLM reasoning"],
    })


def format_for_llm(circuit_name):
    """Format circuit knowledge as a text prompt for LLM."""
    k = get_knowledge(circuit_name)
    lines = [f"Circuit: {k['topology']}"]
    if k['key_equations']:
        lines.append("\nKey Equations:")
        for eq in k['key_equations']:
            lines.append(f"  - {eq}")
    if k['tradeoffs']:
        lines.append("\nDesign Tradeoffs:")
        for t in k['tradeoffs']:
            lines.append(f"  - {t}")
    if k['design_rules']:
        lines.append("\nDesign Rules:")
        for r in k['design_rules']:
            lines.append(f"  - {r}")
    return "\n".join(lines)
