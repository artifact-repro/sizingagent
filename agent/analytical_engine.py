"""Analytical Engine for Circuit Sizing.

Provides small-signal equations and initial parameter estimation
for common analog circuit topologies. No LLM calls needed.

Usage:
    from agent.analytical_engine import AnalyticalEngine
    engine = AnalyticalEngine()
    params = engine.estimate_initial_params("five_transistor_ota", specs, config)
"""

import math
from typing import Dict, Optional

# gm/Id lookup table (lazy-loaded)
_gmid_lut = None

def _get_gmid_lut():
    """Lazy-load gm/Id LUT (builds from ngspice on first call, then cached)."""
    global _gmid_lut
    if _gmid_lut is None:
        try:
            from agent.gmid_lut import GmIdLUT
            _gmid_lut = GmIdLUT()
            _gmid_lut.build()
        except Exception:
            _gmid_lut = False  # Mark as unavailable
    return _gmid_lut if _gmid_lut else None


# SKY130 technology parameters — extracted from ngspice simulation
# See agent/tech_extractor.py for extraction methodology
SKY130 = {
    "nmos": {
        "mu_cox": 222e-6,   # A/V^2 (extracted: Id-Vgs sweep at W=5u L=1u)
        "vth": 0.57,        # V (extracted: Id threshold crossing)
        "lambda": 0.083,    # 1/V at L=1um (extracted: Id-Vds slope)
        "cox": 8.6e-3,      # F/m^2
    },
    "pfet": {
        "mu_cox": 47e-6,    # A/V^2 (extracted: ratio method from two bias points)
        "vth": 0.93,        # V |Vtp| (extracted: much higher than typical textbook!)
        "lambda": 0.04,     # 1/V at L=1um (extracted)
        "cox": 8.6e-3,
    }
}


def mosfet_id(w, l, vov, mu_cox):
    """Drain current in saturation: Id = 0.5 * mu_cox * W/L * Vov^2."""
    return 0.5 * mu_cox * (w / l) * vov ** 2


def mosfet_gm(id_val, vov):
    """Transconductance: gm = 2*Id/Vov."""
    if vov <= 0:
        return 0
    return 2 * id_val / vov


def mosfet_gds(id_val, lam):
    """Output conductance: gds = lambda * Id."""
    return lam * id_val


def mosfet_ro(id_val, lam):
    """Output resistance: ro = 1 / (lambda * Id)."""
    if id_val <= 0 or lam <= 0:
        return 1e12
    return 1 / (lam * id_val)


def mosfet_vov_from_id(id_val, w, l, mu_cox):
    """Overdrive voltage from drain current: Vov = sqrt(2*Id*L / (mu_cox*W))."""
    if w <= 0 or mu_cox <= 0:
        return 0.2
    return math.sqrt(2 * id_val * l / (mu_cox * w))


class AnalyticalEngine:
    """Small-signal equation library + initial parameter estimator."""

    def __init__(self, tech=None):
        self.tech = tech or SKY130
        self._lut = _get_gmid_lut()

    def _size_device(self, dev_type: str, gm_target: float, id_budget: float,
                     l: float = 1e-6) -> tuple:
        """Size a transistor using gm/Id LUT if available, else equations.

        Returns: (W, L)
        """
        if self._lut:
            w, l_out, _ = self._lut.size_transistor(dev_type, gm_target, id_budget, l)
            return w, l_out
        # Fallback: equation-based
        mu_cox = self.tech[dev_type]["mu_cox"]
        vov = 2 * id_budget / gm_target  # gm = 2Id/Vov → Vov = 2Id/gm
        vov = max(0.05, min(vov, 0.4))
        w = 2 * id_budget / (mu_cox * vov**2) * l
        w = max(0.42e-6, min(w, 100e-6))
        return w, l

    def estimate_initial_params(self, circuit_name: str, specs: dict, config: dict) -> Optional[dict]:
        """Estimate initial sizing parameters from target specs.

        Args:
            circuit_name: Circuit identifier
            specs: Target specs {name: {"target": val, "direction": str}}
            config: Circuit config with parameter ranges

        Returns:
            Dict of estimated parameter values, or None if unsupported topology
        """
        method = getattr(self, f"_estimate_{circuit_name}", None)
        if method is None:
            return None
        return method(specs, config)

    def predict_performance(self, circuit_name: str, params: dict) -> Optional[dict]:
        """Predict circuit performance analytically (no simulation).

        Args:
            circuit_name: Circuit identifier
            params: Sizing parameters

        Returns:
            Dict of predicted performance metrics
        """
        method = getattr(self, f"_predict_{circuit_name}", None)
        if method is None:
            return None
        return method(params)

    # ======== Five-Transistor OTA ========

    def _estimate_five_transistor_ota(self, specs: dict, config: dict) -> dict:
        """Estimate 5T OTA parameters from specs.

        Key equations:
        - gain = gm1 * (ro2 || ro4) = gm1 * ro_out
        - GBW = gm1 / (2*pi*CL)
        - Power = 2 * Ibias * VDD
        """
        nmos = self.tech["nmos"]
        pfet = self.tech["pfet"]

        # Extract targets
        gain_target = 10 ** (specs.get("gain_dB", {}).get("target", 40) / 20)
        gbw_target = specs.get("GBW_MHz", {}).get("target", 30) * 1e6
        power_max = specs.get("power_uW", {}).get("target", 500) * 1e-6
        vdd = config.get("vdd", 1.8)

        # Start from power budget → Ibias
        ibias = power_max / (2 * vdd)
        ibias = min(ibias, 200e-6)  # cap at 200uA

        # Each branch carries Ibias/2
        id_branch = ibias / 2

        # gm1 needed for GBW
        cl = 5e-12  # typical load cap
        gm1_target = 2 * math.pi * gbw_target * cl

        # Adjust Ibias if needed for GBW (use gm/Id ~ 15 as estimate)
        id_needed = gm1_target / 15  # moderate inversion
        if id_needed > id_branch:
            ibias = 2 * id_needed
            id_branch = ibias / 2

        # Input pair (NMOS): size via gm/Id LUT or equations
        l1 = 0.5e-6  # short L for speed
        w1, l1 = self._size_device("nmos", gm1_target, id_branch, l1)

        # PMOS load: match current, longer L for gain
        l3 = 1e-6
        gm3 = 2 * id_branch / 0.2  # target gm for load
        w3, l3 = self._size_device("pfet", gm3, id_branch, l3)

        # Tail current source: match Ibias
        l5 = 1e-6
        gm5 = 2 * ibias / 0.2
        w5, l5 = self._size_device("nmos", gm5, ibias, l5)

        # Note: gain-check L adjustment removed — it caused power budget
        # violations. SFS Phase 2 handles gain optimization instead.

        return {
            "W1": min(max(w1, 0.42e-6), 100e-6),
            "L1": min(max(l1, 0.15e-6), 10e-6),
            "W3": min(max(w3, 0.42e-6), 100e-6),
            "L3": min(max(l3, 0.15e-6), 10e-6),
            "W5": min(max(w5, 0.42e-6), 100e-6),
            "L5": min(max(l5, 0.15e-6), 10e-6),
            "Ibias": min(max(ibias, 1e-6), 500e-6),
        }

    def _predict_five_transistor_ota(self, params: dict) -> dict:
        """Predict 5T OTA performance from parameters."""
        nmos = self.tech["nmos"]
        pfet = self.tech["pfet"]

        w1, l1 = params["W1"], params["L1"]
        w3, l3 = params["W3"], params["L3"]
        ibias = params["Ibias"]
        id_branch = ibias / 2
        cl = 5e-12

        # Input pair
        vov1 = mosfet_vov_from_id(id_branch, w1, l1, nmos["mu_cox"])
        gm1 = mosfet_gm(id_branch, vov1)
        ro2 = mosfet_ro(id_branch, nmos["lambda"] * 1e-6 / max(l1, 0.15e-6))

        # PMOS load
        vov3 = mosfet_vov_from_id(id_branch, w3, l3, pfet["mu_cox"])
        ro4 = mosfet_ro(id_branch, pfet["lambda"] * 1e-6 / max(l3, 0.15e-6))

        # Performance
        ro_out = 1 / (1/ro2 + 1/ro4)
        gain = gm1 * ro_out
        gain_db = 20 * math.log10(max(gain, 1e-10))
        gbw_hz = gm1 / (2 * math.pi * cl)
        gbw_mhz = gbw_hz / 1e6
        power_uw = 2 * ibias * 1.8 * 1e6

        return {
            "gain_dB": gain_db,
            "GBW_MHz": gbw_mhz,
            "phase_margin_deg": 89.0,  # single pole → ~90°
            "power_uW": power_uw,
        }

    # ======== Common-Source Amplifier ========

    def _estimate_common_source_amp(self, specs: dict, config: dict) -> dict:
        """Estimate CS amp parameters.

        Key equations:
        - gain = -gm * R_load (for resistive load)
        - BW = 1 / (2*pi*R_load*CL)
        - Power = Id * VDD = (VDD - Vout) / R_load * VDD
        """
        nmos = self.tech["nmos"]

        gain_target = 10 ** (specs.get("gain_dB", {}).get("target", 20) / 20)
        bw_target = specs.get("BW_MHz", {}).get("target", 50) * 1e6
        power_max = specs.get("power_uW", {}).get("target", 200) * 1e-6
        vdd = config.get("vdd", 1.8)
        cl = 1e-12

        # BW sets max R_load
        r_load = 1 / (2 * math.pi * bw_target * cl)
        r_load = min(r_load, 100000)

        # gain = gm * R_load → gm = gain / R_load
        gm_target = gain_target / r_load

        # gm = 2*Id/Vov → choose Vov, compute Id
        vov = 0.2
        id_target = gm_target * vov / 2

        # Power constraint
        if id_target * vdd > power_max:
            id_target = power_max / vdd
            gm_target = 2 * id_target / vov

        # W/L from Id
        wl = 2 * id_target / (nmos["mu_cox"] * vov ** 2)
        l1 = 0.5e-6
        w1 = wl * l1

        # Vbias = Vth + Vov
        vbias = nmos["vth"] + vov

        return {
            "W1": min(max(w1, 0.42e-6), 100e-6),
            "L1": min(max(l1, 0.15e-6), 10e-6),
            "R_load": min(max(r_load, 100), 100000),
            "Vbias": min(max(vbias, 0.4), 1.2),
        }

    # ======== Diode-Connected Load Amplifier ========

    def _estimate_diode_load_amp(self, specs: dict, config: dict) -> dict:
        """Estimate diode-load amp params.

        gain = gm1/gm2 = sqrt(mu_n * W1/L1 * Id) / sqrt(mu_p * W2/L2 * Id)
             = sqrt(mu_n * W1/L1) / sqrt(mu_p * W2/L2)
        BW = gm2 / (2*pi*CL) (diode load sets BW)
        """
        nmos = self.tech["nmos"]
        pfet = self.tech["pfet"]

        gain_target = 10 ** (specs.get("gain_dB", {}).get("target", 6) / 20)
        bw_target = specs.get("BW_MHz", {}).get("target", 10) * 1e6
        cl = 1e-12

        # gain = sqrt(mu_n * W1/L1) / sqrt(mu_p * W2/L2)
        # For gain: make W1/L1 large relative to W2/L2
        # BW = gm2 / (2*pi*CL). gm2 = sqrt(2 * mu_p * W2/L2 * Id)
        # Choose: L1 short (0.5um), L2 long (2um), W2 small, W1 large

        l1 = 0.5e-6
        l2 = 2e-6
        w2 = 2e-6  # Small PMOS for high gain

        # gain^2 = mu_n * W1/L1 / (mu_p * W2/L2)
        wl1_needed = gain_target ** 2 * pfet["mu_cox"] * w2 / l2 / nmos["mu_cox"]
        w1 = wl1_needed * l1
        w1 = max(2e-6, min(w1, 80e-6))

        # Vbias: need to be in saturation. Vgs > Vth + Vov
        # Higher Vbias = more current = more BW but less gain
        vbias = nmos["vth"] + 0.1  # Just above threshold for low current

        return {
            "W1": w1,
            "L1": l1,
            "W2": w2,
            "L2": l2,
            "Vbias": min(max(vbias, 0.5), 1.0),
        }

    def _predict_common_source_amp(self, params: dict) -> dict:
        """Predict CS amp performance."""
        nmos = self.tech["nmos"]
        w1, l1 = params["W1"], params["L1"]
        r_load = params["R_load"]
        vbias = params["Vbias"]
        cl = 1e-12
        vdd = 1.8

        vov = max(vbias - nmos["vth"], 0.01)
        id_val = 0.5 * nmos["mu_cox"] * (w1/l1) * vov**2
        gm = 2 * id_val / vov

        gain = gm * r_load
        gain_db = 20 * math.log10(max(gain, 1e-10))
        bw_hz = 1 / (2 * math.pi * r_load * cl)

        return {
            "gain_dB": gain_db,
            "BW_MHz": bw_hz / 1e6,
            "power_uW": id_val * vdd * 1e6,
        }

    # ======== Two-Stage Miller OTA ========

    def _estimate_two_stage_miller_ota(self, specs: dict, config: dict) -> dict:
        """Estimate two-stage Miller OTA parameters.

        Key equations:
        - A1 = gm1 * (ro2 || ro4), A2 = gm6 * (ro6 || ro7)
        - Total gain = A1 * A2
        - GBW = gm1 / (2*pi*Cc)
        - PM depends on non-dominant pole p2 = gm6 / CL and zero z = gm6 / Cc
        """
        nmos = self.tech["nmos"]
        pfet = self.tech["pfet"]

        gain_target = 10 ** (specs.get("gain_dB", {}).get("target", 60) / 20)
        gbw_target = specs.get("GBW_MHz", {}).get("target", 10) * 1e6
        power_max = specs.get("power_uW", {}).get("target", 500) * 1e-6
        vdd = config.get("vdd", 1.8)
        cl = 5e-12

        # Start with Ibias from power budget
        # Total current ~ 3*Ibias (1st stage + 2nd stage + bias)
        ibias = power_max / (3 * vdd)
        ibias = min(ibias, 100e-6)
        id1 = ibias / 2  # per diff pair branch

        # GBW = gm1 / (2*pi*Cc). Use small Cc for high GBW, compensate PM with Rz
        cc = 2e-12  # smaller Cc for higher GBW; PM ensured by nulling resistor Rz
        gm1_target = 2 * math.pi * gbw_target * cc

        # For two-stage: small Cc is critical for GBW.
        # GBW = gm1/(2π·Cc). With Cc=2pF and GBW=8MHz → gm1 = 100μS.
        # Use moderate Vov to balance gm and W size.
        cc = 2e-12  # small Cc for high GBW
        gm1_target = 2 * math.pi * gbw_target * cc
        vov1 = 2 * id1 / gm1_target if gm1_target > 0 else 0.15
        vov1 = max(0.08, min(vov1, 0.20))

        # Input pair: short L for gain (SKY130 gm/gds peaks at short L)
        l1 = 0.5e-6  # short L gives best gain in SKY130 for two-stage
        wl1 = 2 * id1 / (nmos["mu_cox"] * vov1 ** 2)
        w1 = max(wl1 * l1, 30e-6)  # wide W for high gm

        # PMOS load (1st stage) — also short L for gain in SKY130
        vov3 = 0.2
        wl3 = 2 * id1 / (pfet["mu_cox"] * vov3 ** 2)
        l3 = 0.5e-6  # short L for best gm/gds ratio
        w3 = max(wl3 * l3, 20e-6)

        # Tail
        vov5 = 0.2
        wl5 = 2 * ibias / (nmos["mu_cox"] * vov5 ** 2)
        l5 = 2e-6
        w5 = wl5 * l5

        # 2nd stage PMOS (M6): needs high gm for p2
        # p2 = gm6 / CL, for PM > 60°: p2 > 2.2 * GBW
        gm6_target = 2.2 * 2 * math.pi * gbw_target * cl
        vov6 = 0.15
        id6 = gm6_target * vov6 / 2
        wl6 = 2 * id6 / (pfet["mu_cox"] * vov6 ** 2)
        l6 = 0.5e-6  # short for speed
        w6 = wl6 * l6

        # 2nd stage NMOS current source (M7)
        vov7 = 0.2
        wl7 = 2 * id6 / (nmos["mu_cox"] * vov7 ** 2)
        l7 = 2e-6
        w7 = wl7 * l7

        # Nulling resistor
        rz = 1 / gm6_target  # Rz ≈ 1/gm6 to cancel RHP zero

        return {
            "W1": _clamp(w1, 0.42e-6, 100e-6),
            "L1": _clamp(l1, 0.15e-6, 10e-6),
            "W3": _clamp(w3, 0.42e-6, 100e-6),
            "L3": _clamp(l3, 0.15e-6, 10e-6),
            "W5": _clamp(w5, 0.42e-6, 100e-6),
            "L5": _clamp(l5, 0.15e-6, 10e-6),
            "W6": _clamp(w6, 0.42e-6, 200e-6),
            "L6": _clamp(l6, 0.15e-6, 10e-6),
            "W7": _clamp(w7, 0.42e-6, 100e-6),
            "L7": _clamp(l7, 0.15e-6, 10e-6),
            "Ibias": _clamp(ibias, 1e-6, 500e-6),
            "Cc": _clamp(cc, 0.1e-12, 20e-12),
            "Rz": _clamp(rz, 0, 50000),
        }

    # ======== Current Mirror ========

    def _estimate_current_mirror(self, specs: dict, config: dict) -> dict:
        """Estimate current mirror parameters.

        Key equations:
        - Mirror error ∝ (1 + λ*Vds2) / (1 + λ*Vds1) - 1 (channel length modulation)
        - Vout_min = Vov (for saturation)
        - Rout = ro = 1 / (λ*Id)
        """
        nmos = self.tech["nmos"]

        error_target = specs.get("mirror_error_pct", {}).get("target", 5)
        rout_target = specs.get("Rout_kOhm", {}).get("target", 50) * 1e3
        vmin_target = specs.get("Vout_min", {}).get("target", 0.3)
        iref = 50e-6  # default reference current

        # Rout = 1/(λ*Id), need Rout > target
        # λ scales inversely with L: λ_eff = λ_0 / L
        # Rout = L / (λ_0 * Id)
        l_needed = rout_target * nmos["lambda"] * iref
        l = max(l_needed, 0.5e-6)
        l = min(l, 10e-6)

        # Vout_min = Vov → smaller Vov = lower compliance
        # Vov = sqrt(2*Id*L / (mu_cox*W)) → bigger W = smaller Vov
        vov_target = vmin_target
        wl = 2 * iref / (nmos["mu_cox"] * vov_target ** 2)
        w = wl * l
        w = max(w, 0.42e-6)

        return {
            "W1": _clamp(w, 0.42e-6, 100e-6),
            "L1": _clamp(l, 0.15e-6, 10e-6),
            "W2": _clamp(w, 0.42e-6, 100e-6),
            "L2": _clamp(l, 0.15e-6, 10e-6),
            "Iref": _clamp(iref, 1e-6, 500e-6),
        }

    # ======== Telescopic OTA ========

    def _estimate_telescopic_ota(self, specs: dict, config: dict) -> dict:
        """Estimate telescopic cascode OTA parameters."""
        nmos = self.tech["nmos"]
        pfet = self.tech["pfet"]

        gbw_target = specs.get("GBW_MHz", {}).get("target", 30) * 1e6
        power_max = specs.get("power_uW", {}).get("target", 500) * 1e-6
        vdd = config.get("vdd", 1.8)
        cl = 5e-12

        ibias = power_max / (5 * vdd)  # 5x multiplier for telescopic
        ibias = min(ibias, 100e-6)
        id1 = ibias / 2

        # GBW = gm1 / (2*pi*CL), gm1 = 2*Id/Vov
        # With fixed Id (power-constrained), solve for Vov:
        # Vov = 2*Id / gm1_target
        gm1_target = 2 * math.pi * gbw_target * cl
        vov1 = 2 * id1 / gm1_target
        vov1 = max(0.05, min(vov1, 0.25))  # clamp to reasonable range

        # Only increase Ibias if Vov is at minimum and still not enough
        if vov1 <= 0.05:
            id1_needed = gm1_target * 0.05 / 2
            ibias = min(2 * id1_needed, power_max / (3 * vdd))  # use 3x as compromise
            id1 = ibias / 2
            vov1 = 2 * id1 / gm1_target
            vov1 = max(0.05, vov1)

        # Input pair: large W/L for low Vov
        wl1 = 2 * id1 / (nmos["mu_cox"] * vov1 ** 2)
        l1 = 0.5e-6  # shorter L for speed in telescopic
        w1 = wl1 * l1

        # Cascode (short L for speed)
        l3 = 0.5e-6
        w3 = wl1 * l3  # same current

        # PMOS load and cascode
        vov_p = 0.2
        wl_p = 2 * id1 / (pfet["mu_cox"] * vov_p ** 2)
        l5 = 1e-6
        w5 = wl_p * l5
        l7 = 0.5e-6
        w7 = wl_p * l7

        # Tail
        vov9 = 0.2
        wl9 = 2 * ibias / (nmos["mu_cox"] * vov9 ** 2)
        l9 = 2e-6
        w9 = wl9 * l9

        return {
            "W1": _clamp(w1, 0.42e-6, 100e-6),
            "L1": _clamp(l1, 0.15e-6, 10e-6),
            "W3": _clamp(w3, 0.42e-6, 100e-6),
            "L3": _clamp(l3, 0.15e-6, 10e-6),
            "W5": _clamp(w5, 0.42e-6, 100e-6),
            "L5": _clamp(l5, 0.15e-6, 10e-6),
            "W7": _clamp(w7, 0.42e-6, 100e-6),
            "L7": _clamp(l7, 0.15e-6, 10e-6),
            "W9": _clamp(w9, 0.42e-6, 100e-6),
            "L9": _clamp(l9, 0.15e-6, 10e-6),
            "Ibias": _clamp(ibias, 1e-6, 500e-6),
        }


    # ======== PMOS-Input OTA (mirror of 5T OTA) ========

    def _estimate_pmos_ota(self, specs: dict, config: dict) -> dict:
        """Estimate PMOS-input OTA params. Same equations as 5T but swap NMOS/PMOS."""
        nmos = self.tech["nmos"]
        pfet = self.tech["pfet"]

        gbw_target = specs.get("GBW_MHz", {}).get("target", 25) * 1e6
        power_max = specs.get("power_uW", {}).get("target", 500) * 1e-6
        vdd = config.get("vdd", 1.8)
        cl = 5e-12

        ibias = power_max / (2 * vdd)
        id_branch = ibias / 2

        # PMOS input pair: gm1 = 2*Id/Vov
        vov1 = 0.15
        gm1_target = 2 * math.pi * gbw_target * cl
        id_needed = gm1_target * vov1 / 2
        if id_needed > id_branch:
            ibias = 2 * id_needed
            id_branch = ibias / 2

        # PMOS input pair sizing
        wl1 = 2 * id_branch / (pfet["mu_cox"] * vov1 ** 2)
        l1 = 0.5e-6
        w1 = wl1 * l1

        # NMOS load (current mirror)
        vov3 = 0.2
        wl3 = 2 * id_branch / (nmos["mu_cox"] * vov3 ** 2)
        l3 = 1e-6
        w3 = wl3 * l3

        # PMOS tail
        vov5 = 0.2
        wl5 = 2 * ibias / (pfet["mu_cox"] * vov5 ** 2)
        l5 = 1e-6
        w5 = wl5 * l5

        return {
            "W1": _clamp(w1, 0.42e-6, 100e-6),
            "L1": _clamp(l1, 0.15e-6, 10e-6),
            "W3": _clamp(w3, 0.42e-6, 100e-6),
            "L3": _clamp(l3, 0.15e-6, 10e-6),
            "W5": _clamp(w5, 0.42e-6, 100e-6),
            "L5": _clamp(l5, 0.15e-6, 10e-6),
            "Ibias": _clamp(ibias, 1e-6, 500e-6),
        }

    # ======== Differential Pair ========

    def _estimate_differential_pair(self, specs: dict, config: dict) -> dict:
        """Estimate diff pair params. gain = gm*R_load, BW = 1/(2pi*R*CL)."""
        nmos = self.tech["nmos"]

        gain_target = 10 ** (specs.get("gain_dB", {}).get("target", 14) / 20)
        bw_target = specs.get("BW_MHz", {}).get("target", 50) * 1e6
        power_max = specs.get("power_uW", {}).get("target", 500) * 1e-6
        vdd = config.get("vdd", 1.8)
        cl = 2e-12

        # BW = 1/(2pi*R*CL) → R_max
        r_load = 1 / (2 * math.pi * bw_target * cl)
        r_load = min(r_load, 50000)

        # gain = gm * R_load → gm needed
        gm_target = gain_target / r_load

        # For BW-critical design, use strong inversion (gm/Id ~ 8)
        # to get reliable gm with minimum L
        ibias = gm_target / 8  # strong inversion for speed
        ibias = max(ibias, 200e-6)  # ensure enough current for gain

        # Power constraint
        if ibias * vdd > power_max:
            ibias = power_max / vdd

        # Size input pair: minimum L for maximum speed
        id_half = ibias / 2
        l1 = 0.15e-6
        w1, l1 = self._size_device("nmos", gm_target / 2, id_half, l1)
        w1 = max(w1, 80e-6)  # ensure wide enough for gain

        return {
            "W1": _clamp(w1, 0.42e-6, 100e-6),
            "L1": _clamp(l1, 0.15e-6, 10e-6),
            "R_load": _clamp(r_load, 100, 100000),
            "Ibias": _clamp(ibias, 1e-6, 500e-6),
        }


    # ======== Folded-Cascode OTA ========

    def _estimate_folded_cascode_ota(self, specs: dict, config: dict) -> dict:
        """Estimate folded-cascode OTA parameters.

        Topology: NMOS diff pair + ideal fold currents + NMOS cascode + PMOS mirror load
        gain ≈ gm1 × Rout_cascode (high gain from cascode)
        GBW = gm1 / (2π·CL)
        Power = 5 × Ibias × VDD (template uses ideal current sources)
        """
        nmos = self.tech["nmos"]
        pfet = self.tech["pfet"]

        gain_target = 10 ** (specs.get("gain_dB", {}).get("target", 50) / 20)
        gbw_target = specs.get("GBW_MHz", {}).get("target", 15) * 1e6
        power_max = specs.get("power_uW", {}).get("target", 500) * 1e-6
        vdd = config.get("vdd", 1.8)
        cl = 5e-12

        # Power → Ibias (4 signal branches for folded cascode)
        ibias = power_max / (4 * vdd)
        ibias = min(ibias, 100e-6)

        # GBW → gm1
        gm1_target = 2 * math.pi * gbw_target * cl

        # Adjust Ibias for GBW
        id1 = gm1_target / 15  # moderate inversion gm/Id ≈ 15
        if id1 > ibias:
            ibias = min(id1, power_max / (4 * vdd))

        # Input pair: short L for GBW (cascode provides gain)
        l1 = 0.5e-6
        w1, l1 = self._size_device("nmos", gm1_target, ibias / 2, l1)
        w1 = max(w1, 20e-6)  # ensure wide enough for gm

        # NMOS cascode: moderate L for output resistance
        l5 = 1e-6
        gm5 = 2 * (ibias / 2) / 0.2
        w5, l5 = self._size_device("nmos", gm5, ibias / 2, l5)

        # PMOS load: moderate L
        l7 = 1e-6
        gm7 = 2 * (ibias / 2) / 0.2
        w7, l7 = self._size_device("pfet", gm7, ibias / 2, l7)

        # Tail: 2×Ibias
        l9 = 2e-6
        gm9 = 2 * ibias / 0.2
        w9, l9 = self._size_device("nmos", gm9, ibias, l9)

        return {
            "W1": _clamp(w1, 0.42e-6, 100e-6),
            "L1": _clamp(l1, 0.15e-6, 10e-6),
            "W5": _clamp(w5, 0.42e-6, 100e-6),
            "L5": _clamp(l5, 0.15e-6, 10e-6),
            "W7": _clamp(w7, 0.42e-6, 100e-6),
            "L7": _clamp(l7, 0.15e-6, 10e-6),
            "W9": _clamp(w9, 0.42e-6, 100e-6),
            "L9": _clamp(l9, 0.15e-6, 10e-6),
            "Ibias": _clamp(ibias, 1e-6, 500e-6),
        }


def _clamp(val, lo, hi):
    return max(lo, min(hi, val))
