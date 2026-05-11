"""DC Operating Point Extractor.

Extracts structured information from ngspice .op results:
- Per-transistor: Vgs, Vds, Vth, gm, gds, Id
- Operating region (saturation / linear / cutoff)
- Output as JSON for LLM consumption

Usage:
    from agent.dc_extractor import DCExtractor
    extractor = DCExtractor()
    op_data = extractor.extract("five_transistor_ota", params)
"""

import os
import re
import json
from typing import Dict, List, Optional

from benchmark.sim_wrapper import (
    _fill_template, _run_ngspice, NGSPICE, CIRCUITS_DIR, _find_circuit_dir, PDK_LIB, clamp_params
)


class DCExtractor:
    """Extract DC operating point information from ngspice."""

    def extract(self, circuit_name: str, params: dict, timeout: int = 30) -> Optional[dict]:
        """Run .op analysis and extract per-device operating point data.

        Returns:
            {
                "devices": {
                    "X1": {"type": "nmos", "vgs": ..., "vds": ..., "id": ..., "gm": ..., "region": "saturation"},
                    ...
                },
                "nodes": {"vout": 0.9, "nbias": 0.7, ...},
                "supply_current_uA": 180.0
            }
        """
        circuit_dir = _find_circuit_dir(circuit_name)
        if circuit_dir is None:
            return None

        config_path = os.path.join(circuit_dir, "config.json")
        template_path = os.path.join(circuit_dir, "template.sp")

        with open(config_path, "r") as f:
            config = json.load(f)
        with open(template_path, "r", encoding="utf-8") as f:
            template = f.read()

        params = clamp_params(params, config)

        # Build op-only netlist: replace .control block with op + show all
        netlist = _fill_template(template, params)

        # Replace the .control block with op + device parameter extraction
        netlist = self._inject_op_extraction(netlist)

        # Run ngspice (using shared helper)
        raw_output = _run_ngspice(netlist, timeout)
        if raw_output is None:
            return None

        # Parse the output
        return self._parse_op_output(raw_output)

    def _inject_op_extraction(self, netlist: str) -> str:
        """Replace .control block with one that extracts op point data."""
        # Find and replace .control ... .endc block
        ctrl_pattern = re.compile(r'\.control.*?\.endc', re.DOTALL)

        op_script = """.control
op
* Print all node voltages
print all
* Show device operating points
show all
.endc"""

        if ctrl_pattern.search(netlist):
            netlist = ctrl_pattern.sub(op_script, netlist)
        else:
            # Append before .end
            netlist = netlist.replace(".end", op_script + "\n.end")

        return netlist

    def _parse_op_output(self, raw_output: str) -> dict:
        """Parse ngspice op output into structured data."""
        result = {
            "devices": {},
            "nodes": {},
        }

        # Parse node voltages from "print all"
        # Format: v(node) = 1.234e+00 or node = 1.234
        volt_pattern = re.compile(
            r'v\((\w+)\)\s*=\s*([+-]?[0-9]*\.?[0-9]+(?:[eE][+-]?[0-9]+)?)'
        )
        for match in volt_pattern.finditer(raw_output):
            node = match.group(1)
            value = float(match.group(2))
            result["nodes"][node] = value

        # Parse ngspice "show all" tabular output
        # Format: columns of devices, rows of parameters
        # device  m.x4.msky130...  m.x3.msky130...  m.x2.msky130...
        # model   x4:sky130...     x3:sky130...      x2:sky130...
        # gm      1.1e-04          1.1e-04           2.0e-04
        # id      1.88e-05         1.88e-05          1.88e-05
        # vgs     1.32             1.32              0.78

        lines = raw_output.split('\n')
        i = 0
        while i < len(lines):
            line = lines[i].strip()
            # Find "device" header lines
            if line.startswith('device') and 'm.' in line:
                # Parse column headers (device names)
                parts = line.split()
                dev_names = parts[1:]  # skip "device" keyword
                n_devs = len(dev_names)

                # Initialize device info
                dev_infos = []
                for dn in dev_names:
                    # Extract subcircuit instance: m.x1.msky130... → x1
                    inst = dn.split('.')[1] if '.' in dn else dn
                    dev_type = "nmos" if "nfet" in dn or "__n" in dn else "pmos" if "pfet" in dn or "__p" in dn else "unknown"
                    dev_infos.append({"name": dn, "type": dev_type})

                # Parse subsequent parameter rows
                i += 1
                while i < len(lines):
                    pline = lines[i].strip()
                    if not pline or pline.startswith('device') or pline.startswith('BSIM'):
                        break
                    pparts = pline.split()
                    if len(pparts) >= 2:
                        param_name = pparts[0].lower()
                        values = pparts[1:n_devs+1]
                        for j, val_str in enumerate(values):
                            try:
                                val = float(val_str)
                                dev_infos[j][param_name] = val
                            except ValueError:
                                dev_infos[j][param_name] = val_str
                    i += 1

                # Store parsed devices
                for info in dev_infos:
                    # Determine region
                    vgs = info.get("vgs", 0)
                    vds = info.get("vds", 0)
                    vth = info.get("vth", info.get("vth0", 0.45))
                    if isinstance(vgs, (int, float)) and isinstance(vds, (int, float)):
                        if abs(vgs) < abs(vth) * 0.9:
                            info["region"] = "cutoff"
                        elif abs(vds) < abs(vgs) - abs(vth):
                            info["region"] = "linear"
                        else:
                            info["region"] = "saturation"
                    else:
                        info["region"] = "unknown"

                    inst = info["name"].split('.')[1] if '.' in info["name"] else info["name"]
                    result["devices"][inst] = info
            else:
                i += 1

        return result

    def format_for_llm(self, op_data: dict) -> str:
        """Format DC operating point data as a concise text summary for LLM.

        Returns a structured text that can be included in an LLM prompt.
        """
        lines = ["## DC Operating Point Summary\n"]

        # Node voltages
        lines.append("### Node Voltages")
        for node, v in sorted(op_data.get("nodes", {}).items()):
            lines.append(f"  {node}: {v:.4f} V")

        # Device parameters
        lines.append("\n### Device Parameters")
        for dev_name, info in sorted(op_data.get("devices", {}).items()):
            dev_type = info.get("type", "?")
            region = info.get("region", "?")
            vgs = info.get("vgs", "?")
            vds = info.get("vds", "?")
            id_val = info.get("id", "?")
            gm = info.get("gm", "?")

            lines.append(f"  {dev_name} ({dev_type}, {region}):")
            if isinstance(vgs, float):
                lines.append(f"    Vgs={vgs:.4f}V  Vds={vds:.4f}V  Id={id_val:.3e}A  gm={gm:.3e}S")

        return "\n".join(lines)
