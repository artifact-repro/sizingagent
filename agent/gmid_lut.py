"""gm/Id Lookup Table for SKY130.

The gm/Id methodology avoids guessing Vov. Instead, it builds lookup tables
from simulation that map:
    gm/Id → Vov, ft, gm/gds, Id/(W/L), etc.

The designer chooses a target gm/Id (which encodes the speed-vs-power tradeoff),
then reads off all other parameters from the table.

Typical gm/Id ranges:
    5-8:  Strong inversion (fast, power-hungry)
    10-15: Moderate inversion (balanced)
    18-25: Weak inversion (low power, slow)

Usage:
    from agent.gmid_lut import GmIdLUT
    lut = GmIdLUT()  # builds tables from ngspice (cached)
    lut.build()
    # Given target gm and power budget, find optimal W/L:
    w, l = lut.size_transistor("nmos", gm_target=1e-3, id_budget=50e-6)
"""

import os
import json
import math
import tempfile
import subprocess
from typing import Dict, List, Optional, Tuple

BENCHMARK_DIR = os.path.join(os.path.dirname(__file__), "..", "benchmark")
PDK_LIB = os.path.join(BENCHMARK_DIR, "pdk", "sky130_minimal.lib").replace("\\", "/")
NGSPICE = "ngspice_con"
CACHE_FILE = os.path.join(os.path.dirname(__file__), ".gmid_cache.json")


class GmIdLUT:
    """gm/Id lookup table for transistor sizing."""

    def __init__(self):
        self.tables = {}  # {"nmos_L1.0": [{vgs, id, gm, gds, vov, gmid, ft, ...}], ...}

    def build(self, lengths=None, force=False):
        """Build lookup tables from ngspice sweeps.

        Args:
            lengths: List of L values to sweep (in meters)
            force: If True, rebuild even if cache exists
        """
        if not force and os.path.exists(CACHE_FILE):
            with open(CACHE_FILE, "r") as f:
                self.tables = json.load(f)
            return

        if lengths is None:
            lengths = [0.5e-6, 1e-6, 2e-6, 5e-6]

        for dev in ["nmos", "pfet"]:
            for l in lengths:
                key = f"{dev}_L{l*1e6:.1f}"
                print(f"  Building {key}...")
                self.tables[key] = self._sweep_device(dev, l)

        # Save cache
        with open(CACHE_FILE, "w") as f:
            json.dump(self.tables, f)

    def _sweep_device(self, dev: str, l: float, w: float = 5e-6) -> List[dict]:
        """Sweep Vgs and extract gm, Id for one device/length.

        Uses per-point op analysis to get reliable gm values.
        """
        if dev == "nmos":
            subckt = "sky130_fd_pr__nfet_01v8"
            netlist = f"""* gm/Id sweep for {dev} L={l*1e6:.1f}um
.lib "{PDK_LIB}" tt
X1 drain gate 0 0 {subckt} W={w:.4e} L={l:.4e}
Vgs gate 0 dc 0.3
Vds drain 0 dc 0.9

.control
let vgs_start = 0.2
let vgs_step = 0.025
let vgs_stop = 1.6
let n = (vgs_stop - vgs_start) / vgs_step

let idx = 0
repeat 57
  let vg = vgs_start + idx * vgs_step
  alter Vgs dc = $&vg
  op
  let id_val = -i(Vds)
  let gm_est = id_val * 2 / maximum(vg - 0.57, 0.001)
  echo "GMID $&vg $&id_val $&gm_est"
  let idx = idx + 1
end
.endc
.end
"""
        else:
            subckt = "sky130_fd_pr__pfet_01v8"
            netlist = f"""* gm/Id sweep for {dev} L={l*1e6:.1f}um
.lib "{PDK_LIB}" tt
X1 drain gate vdd vdd {subckt} W={w:.4e} L={l:.4e}
Vdd vdd 0 dc 1.8
Vgate gate 0 dc 1.0
Vdrain drain 0 dc 0.9

.control
let vsg_start = 0.2
let vsg_step = 0.025
let vsg_stop = 1.6
let n = (vsg_stop - vsg_start) / vsg_step

let idx = 0
repeat 57
  let vsg = vsg_start + idx * vsg_step
  let vg = 1.8 - vsg
  alter Vgate dc = $&vg
  op
  let id_val = -i(Vdrain)
  let gm_est = id_val * 2 / maximum(vsg - 0.93, 0.001)
  echo "GMID $&vsg $&id_val $&gm_est"
  let idx = idx + 1
end
.endc
.end
"""
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".sp", delete=False, dir=tempfile.gettempdir()
        ) as f:
            f.write(netlist)
            sp_path = f.name

        try:
            result = subprocess.run(
                [NGSPICE, "-b", sp_path],
                capture_output=True, text=True, timeout=120,
                cwd=os.path.dirname(sp_path)
            )
            output = (result.stdout or "") + (result.stderr or "")
        finally:
            try:
                os.unlink(sp_path)
            except:
                pass

        # Parse GMID lines
        import re
        table = []
        for line in output.split("\n"):
            if line.strip().startswith("GMID "):
                parts = line.strip().split()
                if len(parts) >= 4:
                    try:
                        vgs = float(parts[1])
                        id_val = abs(float(parts[2]))
                        gm_val = abs(float(parts[3]))
                        if id_val > 1e-12:
                            gmid = gm_val / id_val if id_val > 0 else 0
                            id_wl = id_val / (w / l)
                            table.append({
                                "vgs": round(vgs, 4),
                                "id": id_val,
                                "gm": gm_val,
                                "gmid": round(gmid, 2),
                                "id_wl": id_wl,
                            })
                    except ValueError:
                        continue

        # Compute gm from finite differences (more accurate than 2Id/Vov)
        for i in range(1, len(table) - 1):
            did = table[i+1]["id"] - table[i-1]["id"]
            dvgs = table[i+1]["vgs"] - table[i-1]["vgs"]
            if dvgs > 0:
                gm_fd = did / dvgs
                table[i]["gm"] = gm_fd
                table[i]["gmid"] = round(gm_fd / table[i]["id"], 2) if table[i]["id"] > 0 else 0

        return table

    def lookup(self, dev: str, l: float, target_gmid: float) -> Optional[dict]:
        """Look up device parameters for a target gm/Id.

        Args:
            dev: "nmos" or "pfet"
            l: Channel length in meters
            target_gmid: Target gm/Id ratio (typically 5-25)

        Returns:
            {"vgs": V, "id": A, "gm": S, "gmid": 1/V, "id_wl": A} or None
        """
        key = f"{dev}_L{l*1e6:.1f}"
        if key not in self.tables:
            return None

        table = self.tables[key]
        if not table:
            return None

        # Find closest entry
        best = min(table, key=lambda e: abs(e["gmid"] - target_gmid))
        return best

    def size_transistor(self, dev: str, gm_target: float, id_budget: float,
                         l: float = 1e-6) -> Tuple[float, float, dict]:
        """Size a transistor given target gm and current budget.

        Uses gm/Id methodology:
        1. Compute target gm/Id = gm_target / id_budget
        2. Look up id/(W/L) from table at that gm/Id
        3. Compute W = id_budget / id_wl * L

        Args:
            dev: "nmos" or "pfet"
            gm_target: Required transconductance (S)
            id_budget: Available drain current (A)
            l: Channel length (m)

        Returns:
            (W, L, lookup_data)
        """
        target_gmid = gm_target / id_budget
        target_gmid = max(3, min(target_gmid, 30))  # clamp to reasonable range

        entry = self.lookup(dev, l, target_gmid)
        if entry is None or entry["id_wl"] <= 0:
            # Fallback
            w = 10e-6
            return w, l, {"gmid": target_gmid, "fallback": True}

        # W/L = id_budget / id_wl
        wl = id_budget / entry["id_wl"]
        w = wl * l
        w = max(0.42e-6, min(w, 100e-6))

        return w, l, entry


if __name__ == "__main__":
    lut = GmIdLUT()
    print("Building gm/Id lookup tables...")
    lut.build(force=True)

    print("\n=== NMOS gm/Id table (L=1um, sample) ===")
    key = "nmos_L1.0"
    if key in lut.tables:
        table = lut.tables[key]
        print(f"{'Vgs':>6} {'Id':>10} {'gm':>10} {'gm/Id':>8} {'Id/WL':>10}")
        for e in table[::10]:
            print(f"{e['vgs']:>6.3f} {e['id']:>10.3e} {e['gm']:>10.3e} {e['gmid']:>8.1f} {e['id_wl']:>10.3e}")

    # Test sizing
    print("\n=== Sizing test ===")
    w, l, data = lut.size_transistor("nmos", gm_target=1e-3, id_budget=50e-6)
    print(f"Target: gm=1mS, Id=50uA")
    print(f"Result: W={w*1e6:.1f}um, L={l*1e6:.1f}um, gm/Id={data.get('gmid', '?')}")
