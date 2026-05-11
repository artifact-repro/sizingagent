"""Unified simulation wrapper for AMS-SizingBench.

Provides: netlist generation from template + params -> ngspice execution -> result parsing.
All baselines share this interface.

Usage:
    from benchmark.sim_wrapper import simulate
    result = simulate("five_transistor_ota", {"W1": 2e-6, "L1": 1e-6, ...})
    # result = {"gain_dB": 45.2, "GBW_MHz": 12.3, "phase_margin_deg": 62.1, ...}
"""
import os
import re
import subprocess
import tempfile
import json

# Paths
BENCHMARK_DIR = os.path.dirname(os.path.abspath(__file__))
PDK_LIB = os.path.join(BENCHMARK_DIR, "pdk", "sky130_minimal.lib").replace("\\", "/")
CIRCUITS_DIR = os.path.join(BENCHMARK_DIR, "circuits")
import shutil as _shutil
NGSPICE = next((p for p in [r"C:\Spice64\bin\ngspice_con.exe"] if os.path.exists(p)), _shutil.which("ngspice_con") or "ngspice_con")


def simulate(circuit_name: str, params: dict, timeout: int = 30) -> dict:
    """Run ngspice simulation for a circuit with given parameters.

    Args:
        circuit_name: Name matching a folder in benchmark/circuits/
        params: Dict of parameter names -> values (e.g., {"W1": 2e-6, "L1": 1e-6})
        timeout: Max seconds for ngspice to run

    Returns:
        Dict with performance metrics (circuit-dependent keys).
        Returns {"error": "message"} on failure.
    """
    # Load circuit config
    circuit_dir = _find_circuit_dir(circuit_name)
    if circuit_dir is None:
        return {"error": f"Circuit '{circuit_name}' not found"}

    config_path = os.path.join(circuit_dir, "config.json")
    template_path = os.path.join(circuit_dir, "template.sp")

    if not os.path.exists(config_path) or not os.path.exists(template_path):
        return {"error": f"Missing config.json or template.sp in {circuit_dir}"}

    with open(config_path, "r", encoding="utf-8") as f:
        config = json.load(f)
    with open(template_path, "r", encoding="utf-8") as f:
        template = f.read()

    # Validate params
    params = clamp_params(params, config)

    # Generate netlist from template
    netlist = _fill_template(template, params)

    # Run ngspice
    raw_output = _run_ngspice(netlist, timeout)
    if raw_output is None:
        return {"error": "ngspice execution failed or timed out"}

    # Parse results
    results = _parse_results(raw_output, config)

    # Post-processing: compute derived metrics if not available from ngspice
    # Power estimation from bias current (for OTA-type circuits)
    if "power_uW" not in results or results.get("power_uW") is None:
        if "Ibias" in params:
            vdd = config.get("vdd", 1.8)
            multiplier = config.get("power_branches", 2.0)
            results["power_uW"] = params["Ibias"] * multiplier * vdd * 1e6

    # Mirror error from Iout measurement and Iref parameter (for current mirror)
    if "mirror_error_pct" not in results or results.get("mirror_error_pct") is None:
        raw = results.get("_raw", {})
        iout_meas = raw.get("iout_at_0p9")
        if iout_meas is not None and "Iref" in params:
            iref = params["Iref"]
            results["mirror_error_pct"] = abs(iout_meas - iref) / iref * 100

    # Power estimation from Vout_dc and R_load (for resistive-load circuits)
    if "power_uW" not in results or results.get("power_uW") is None:
        raw = results.get("_raw", {})
        vout_dc = raw.get("v(vout)") or raw.get("vout")
        if vout_dc is not None and "R_load" in params:
            vdd = config.get("vdd", 1.8)
            i_drain = (vdd - vout_dc) / params["R_load"]
            results["power_uW"] = abs(i_drain) * vdd * 1e6

    return results


def get_circuit_info(circuit_name: str) -> dict:
    """Get circuit configuration (parameters, specs, etc.)."""
    circuit_dir = _find_circuit_dir(circuit_name)
    if circuit_dir is None:
        return None
    config_path = os.path.join(circuit_dir, "config.json")
    with open(config_path, "r", encoding="utf-8") as f:
        return json.load(f)


def get_specs(circuit_name: str) -> dict:
    """Get target specs for a circuit."""
    info = get_circuit_info(circuit_name)
    if info is None:
        return None
    return {s["name"]: s for s in info["specs"]}


def check_specs(circuit_name: str, results: dict) -> dict:
    """Check if simulation results meet all specs.

    Returns:
        {"met": bool, "details": {spec_name: {"target": ..., "actual": ..., "met": bool}}}
    """
    specs = get_specs(circuit_name)
    if specs is None or "error" in results:
        return {"met": False, "details": {}}

    details = {}
    all_met = True
    for name, spec in specs.items():
        actual = results.get(name)
        if actual is None:
            details[name] = {"target": spec["target"], "actual": None, "met": False}
            all_met = False
            continue

        if spec["direction"] == "maximize":
            met = actual >= spec["target"]
        else:  # minimize
            met = actual <= spec["target"]

        details[name] = {
            "target": spec["target"],
            "actual": actual,
            "direction": spec["direction"],
            "met": met
        }
        if not met:
            all_met = False

    return {"met": all_met, "details": details}


def compute_fom(circuit_name: str, results: dict) -> float:
    """Compute Figure of Merit (FoM) as in AutoSizer paper.

    FoM = prod(actual/target for maximize specs) / prod(actual/target for minimize specs)
    Returns 0.0 if any spec is missing or error.
    """
    specs = get_specs(circuit_name)
    if specs is None or "error" in results:
        return 0.0

    fom = 1.0
    for name, spec in specs.items():
        actual = results.get(name)
        if actual is None or spec["target"] == 0:
            return 0.0
        ratio = actual / spec["target"]
        if spec["direction"] == "maximize":
            fom *= ratio
        else:
            fom /= ratio
    return fom


def compute_score(circuit_name: str, results: dict) -> float:
    """Compute optimization score that balances all specs.

    Unlike FoM (which can be gamed by extreme values), this score:
    - Clips each ratio to [0, 2] to prevent extreme values dominating
    - Uses geometric mean for balanced optimization
    - Returns value in [0, ~2], where 1.0 = all specs exactly at target
    """
    specs = get_specs(circuit_name)
    if specs is None or "error" in results:
        return 0.0

    ratios = []
    for name, spec in specs.items():
        actual = results.get(name)
        if actual is None or spec["target"] == 0:
            return 0.0
        if spec["direction"] == "maximize":
            ratio = actual / spec["target"]  # >1 is good
        else:
            ratio = spec["target"] / actual  # >1 is good (lower actual = better)
        # Clip to prevent extreme solutions
        ratio = max(0.01, min(ratio, 2.0))
        ratios.append(ratio)

    # Geometric mean
    import math
    return math.exp(sum(math.log(r) for r in ratios) / len(ratios))


def clamp_params(params: dict, config: dict) -> dict:
    """Clamp parameters to valid ranges, fill defaults for missing params."""
    params = dict(params)  # don't mutate original
    for p in config["parameters"]:
        name = p["name"]
        if name not in params:
            params[name] = p.get("default", p["min"])
        params[name] = max(p["min"], min(p["max"], params[name]))
    return params


# --- Internal helpers ---

def _find_circuit_dir(circuit_name: str) -> str:
    """Find circuit directory across difficulty levels."""
    for level in ["easy", "medium", "hard"]:
        path = os.path.join(CIRCUITS_DIR, level, circuit_name)
        if os.path.isdir(path):
            return path
    return None


def _fill_template(template: str, params: dict) -> str:
    """Replace {{PARAM_NAME}} placeholders with values."""
    netlist = template
    for name, value in params.items():
        # Format: use engineering notation for SPICE
        netlist = netlist.replace("{{" + name + "}}", f"{value:.6e}")
    # Always inject PDK path
    netlist = netlist.replace("{{PDK_LIB}}", PDK_LIB)
    return netlist


def _run_ngspice(netlist: str, timeout: int) -> str:
    """Write netlist to temp file, run ngspice, return stdout.

    Uses Popen with explicit process tree kill on timeout to prevent
    hanging ngspice processes on Windows.
    """
    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".sp", delete=False, dir=tempfile.gettempdir()
    ) as f:
        f.write(netlist)
        sp_path = f.name

    try:
        proc = subprocess.Popen(
            [NGSPICE, "-b", sp_path],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            cwd=os.path.dirname(sp_path),
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == 'nt' else 0,
        )
        try:
            stdout, stderr = proc.communicate(timeout=timeout)
            return stdout.decode('utf-8', errors='replace') + stderr.decode('utf-8', errors='replace')
        except subprocess.TimeoutExpired:
            # Kill the entire process tree
            _kill_process_tree(proc.pid)
            proc.kill()
            try:
                proc.communicate(timeout=5)
            except Exception:
                pass
            return None
    except FileNotFoundError:
        return None
    finally:
        try:
            os.unlink(sp_path)
        except OSError:
            pass


def _kill_process_tree(pid):
    """Kill a process and all its children (Windows-compatible)."""
    try:
        if os.name == 'nt':
            subprocess.run(['taskkill', '/F', '/T', '/PID', str(pid)],
                           capture_output=True, timeout=10)
        else:
            import signal
            os.killpg(os.getpgid(pid), signal.SIGKILL)
    except Exception:
        pass


def _parse_results(raw_output: str, config: dict) -> dict:
    """Parse ngspice output to extract performance metrics.

    Looks for lines like: metric_name = value
    """
    results = {}

    # Extract all "name = value" patterns from ngspice output
    # Format from .control print: varname = 1.234e+05
    # Also handles v(node) = value format
    value_pattern = re.compile(r'([\w()]+)\s*=\s*([+-]?[0-9]*\.?[0-9]+(?:[eE][+-]?[0-9]+)?)')

    for match in value_pattern.finditer(raw_output):
        name = match.group(1)
        try:
            value = float(match.group(2))
            results[name] = value
        except ValueError:
            pass

    # Map raw ngspice outputs to spec names using config["measurements"]
    mapped = {}
    for m in config.get("measurements", []):
        raw_name = m["ngspice_var"]
        spec_name = m["spec_name"]
        scale = m.get("scale", 1.0)
        transform = m.get("transform", None)

        if raw_name in results:
            val = results[raw_name] * scale
            if transform == "abs":
                val = abs(val)
            elif transform == "20log10":
                val = 20 * __import__("math").log10(abs(val)) if val != 0 else -999
            mapped[spec_name] = val

    # Include raw results too
    mapped["_raw"] = results
    return mapped
