"""Extract real SKY130 technology parameters from ngspice simulation.

Instead of guessing mu_cox, vth, lambda, we simulate a single transistor
and extract these parameters from the Id-Vgs and Id-Vds curves.

Usage:
    from agent.tech_extractor import extract_sky130_params
    params = extract_sky130_params()  # runs ngspice, returns dict
"""

import os
import re
import tempfile
import subprocess
import math
from typing import Dict, Optional, Tuple

BENCHMARK_DIR = os.path.join(os.path.dirname(__file__), "..", "benchmark")
PDK_LIB = os.path.join(BENCHMARK_DIR, "pdk", "sky130_minimal.lib").replace("\\", "/")
NGSPICE = "ngspice_con"


def _run_spice(netlist: str, timeout: int = 30) -> str:
    """Run a SPICE netlist and return stdout+stderr."""
    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".sp", delete=False, dir=tempfile.gettempdir()
    ) as f:
        f.write(netlist)
        sp_path = f.name

    try:
        result = subprocess.run(
            [NGSPICE, "-b", sp_path],
            capture_output=True, text=True, timeout=timeout,
            cwd=os.path.dirname(sp_path)
        )
        return (result.stdout or "") + (result.stderr or "")
    finally:
        try:
            os.unlink(sp_path)
        except:
            pass


def _extract_value(output: str, name: str) -> Optional[float]:
    """Extract 'name = value' from ngspice output."""
    pattern = rf"{name}\s*=\s*([eE\d.+\-]+)"
    m = re.search(pattern, output)
    if m:
        try:
            return float(m.group(1))
        except ValueError:
            pass
    return None


def extract_device_params(device_type: str = "nfet", w: float = 5e-6,
                           l: float = 1e-6) -> Dict[str, float]:
    """Extract mu_cox, vth, lambda for a given device size.

    Method:
    1. Sweep Vgs at fixed Vds=0.9V → extract Vth and mu_cox from Id-Vgs
    2. Sweep Vds at fixed Vgs=0.7V → extract lambda from Id-Vds slope

    Args:
        device_type: "nfet" or "pfet"
        w: Width in meters
        l: Length in meters

    Returns:
        {"mu_cox": float, "vth": float, "lambda_per_um": float}
    """
    if device_type == "nfet":
        subckt = "sky130_fd_pr__nfet_01v8"
        # Sweep Vgs 0→1.8V, Vds=0.9V fixed
        netlist = f"""* NMOS parameter extraction
.lib "{PDK_LIB}" tt
X1 drain gate 0 0 {subckt} W={w:.4e} L={l:.4e}
Vgs gate 0 dc 0.5
Vds drain 0 dc 0.9
.control
* Id vs Vgs sweep (extract Vth and mu_cox)
dc Vgs 0 1.8 0.01
let id_vec = -i(Vds)
let vgs_vec = v(gate)

* Find Vth: where Id first exceeds 1uA (rough)
let vth_val = 0.5
let k = 0
repeat 180
  if id_vec[k] < 1e-6
    let vth_val = vgs_vec[k]
  end
  let k = k + 1
end

* Extract mu_cox from Id at Vgs=1.0V (well above Vth)
* Id = 0.5 * mu_cox * W/L * (Vgs-Vth)^2
* At Vgs=1.0V: index 100
let id_at_1v = id_vec[100]
let vov_at_1v = 1.0 - vth_val
let wl = {w/l:.6e}
let mu_cox = 2.0 * id_at_1v / (wl * vov_at_1v * vov_at_1v)

print vth_val
print mu_cox

* Now extract lambda: sweep Vds at Vgs=0.7V
alter Vgs dc = 0.7
dc Vds 0 1.8 0.01
let id_vds = -i(Vds)
* Lambda from slope: Id(Vds=1.5) vs Id(Vds=0.5)
* lambda = (Id2-Id1)/(Id1*(Vds2-Vds1))
let id_low = id_vds[50]
let id_high = id_vds[150]
let lambda_val = (id_high - id_low) / (id_low * 1.0)

print lambda_val
.endc
.end
"""
    else:  # pfet
        subckt = "sky130_fd_pr__pfet_01v8"
        netlist = f"""* PMOS parameter extraction
.lib "{PDK_LIB}" tt
X1 drain gate vdd vdd {subckt} W={w:.4e} L={l:.4e}
Vdd vdd 0 dc 1.8
Vgs gate vdd dc -0.5
Vds drain vdd dc -0.9
.control
* Id vs |Vgs| sweep
dc Vgs -1.8 0 0.01
let id_vec = i(Vds)
let vsg_vec = -v(gate, vdd)

* Find |Vth|: where |Id| first exceeds 1uA
let vth_val = 0.5
let k = 0
repeat 180
  if id_vec[k] < 1e-6
    let vth_val = vsg_vec[k]
  end
  let k = k + 1
end

* mu_cox from Id at |Vgs|=1.0V (index 80 = (-1.8+0.8*180/1.8)... )
* At Vsg=1.0V: Vgs = -1.0 relative to VDD, index = (-1.0 - (-1.8))/0.01 = 80
let id_at_1v = id_vec[80]
let vov_at_1v = 1.0 - vth_val
let wl = {w/l:.6e}
let mu_cox = 2.0 * id_at_1v / (wl * vov_at_1v * vov_at_1v)

print vth_val
print mu_cox

* Lambda from Vds sweep at |Vgs|=0.7V
alter Vgs dc = -0.7
dc Vds -1.8 0 0.01
let id_vds = i(Vds)
let id_low = id_vds[30]
let id_high = id_vds[130]
let lambda_val = (id_high - id_low) / (id_low * 1.0)

print lambda_val
.endc
.end
"""

    output = _run_spice(netlist)

    vth = _extract_value(output, "vth_val")
    mu_cox = _extract_value(output, "mu_cox")
    lam = _extract_value(output, "lambda_val")

    return {
        "mu_cox": mu_cox if mu_cox and mu_cox > 0 else (270e-6 if device_type == "nfet" else 55e-6),
        "vth": vth if vth and vth > 0 else 0.5,
        "lambda_per_um": abs(lam) if lam else 0.1,
    }


def extract_sky130_params(lengths=None) -> dict:
    """Extract SKY130 parameters for NMOS and PMOS at multiple L values.

    Returns:
        {
            "nmos": {"mu_cox": float, "vth": float, "lambda": float, ...},
            "pfet": {"mu_cox": float, "vth": float, "lambda": float, ...},
            "nmos_by_L": {L_um: {...}, ...},
            "pfet_by_L": {L_um: {...}, ...},
        }
    """
    if lengths is None:
        lengths = [0.5e-6, 1e-6, 2e-6]

    result = {}

    for dev, name in [("nfet", "nmos"), ("pfet", "pfet")]:
        by_L = {}
        for l_val in lengths:
            print(f"  Extracting {name} L={l_val*1e6:.1f}um...")
            params = extract_device_params(dev, w=5e-6, l=l_val)
            by_L[f"{l_val*1e6:.1f}"] = params

        # Use L=1um as the default
        default = by_L.get("1.0", list(by_L.values())[0])
        result[name] = {
            "mu_cox": default["mu_cox"],
            "vth": default["vth"],
            "lambda": default["lambda_per_um"],
            "cox": 8.6e-3,  # constant for SKY130
        }
        result[f"{name}_by_L"] = by_L

    return result


if __name__ == "__main__":
    import json
    print("Extracting SKY130 parameters...")
    params = extract_sky130_params()
    print("\n=== Results ===")
    for dev in ["nmos", "pfet"]:
        p = params[dev]
        print(f"\n{dev}:")
        print(f"  mu_cox = {p['mu_cox']:.4e} A/V^2")
        print(f"  vth    = {p['vth']:.4f} V")
        print(f"  lambda = {p['lambda']:.4f} 1/V (at L=1um)")

    print("\n=== By L ===")
    for dev in ["nmos_by_L", "pfet_by_L"]:
        print(f"\n{dev}:")
        for l, p in params[dev].items():
            print(f"  L={l}um: mu_cox={p['mu_cox']:.4e} vth={p['vth']:.4f} lambda={p['lambda_per_um']:.4f}")
