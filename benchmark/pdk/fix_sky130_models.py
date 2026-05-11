"""Fix SKY130 model files for ngspice compatibility.
Issues:
1. .subckt has parameters on separate line (pm3 files)
2. Spectre-only {slope/sqrt(l*w*mult)} expressions in model cards
3. Duplicate subckt definitions between corner and pm3 files
"""
import re
import os

PDK_DIR = os.path.join(os.path.dirname(__file__), "sky130_fd_pr")

def fix_file(filepath, out_suffix=".fixed.spice"):
    with open(filepath, "r") as f:
        content = f.read()

    original = content

    # Fix 1: merge .subckt line with detached .param line
    # .subckt name d g s b\n+\n.param l=1 w=1 ...  ->  .subckt name d g s b l=1 w=1 ...
    pattern = r'(\.subckt\s+\S+\s+\S+\s+\S+\s+\S+\s+\S+)\s*\n\+\s*\n\.param\s+(.*?)(?=\nmsky130)'
    def merge_params(m):
        subckt_line = m.group(1)
        params = m.group(2).strip()
        params = re.sub(r'\n\+\s*', ' ', params)
        return f"{subckt_line} {params}\n"
    content = re.sub(pattern, merge_params, content, flags=re.DOTALL)

    # Fix 2: Generic replacement for ALL {value + ...slope.../sqrt(l*w*mult)...} expressions
    # These are Spectre mismatch/variation expressions, not needed for tt corner simulation
    # Strategy: replace any {...slope...sqrt(l*w*mult)...} with just the base value
    # Pattern: {<number> + <anything with slope and sqrt(l*w*mult)>}
    def simplify_slope_expr(m):
        expr = m.group(1)
        # Extract the leading numeric value before the first '+'
        num_match = re.match(r'([0-9eE.+-]+)\s*\+', expr)
        if num_match:
            return num_match.group(1)
        # If no leading number, return 0
        return '0'

    content = re.sub(
        r'\{([^}]*slope[^}]*sqrt\(l\*w\*mult\)[^}]*)\}',
        lambda m: simplify_slope_expr(m),
        content
    )

    # Fix 3: replace {0+sky130_fd_pr__xxx__yyy_diff} or {value+sky130...diff_N} with the base value
    # These are binning diff parameters from corner files
    # Pattern: {number + param__diff} or {number + param__diff_N}
    def simplify_diff_expr(m):
        expr = m.group(1)
        num_match = re.match(r'([0-9eE.+-]+)\s*\+', expr)
        if num_match:
            return num_match.group(1)
        return '0'

    content = re.sub(
        r'\{([^}]*__\w+_diff\w*)\}',
        lambda m: simplify_diff_expr(m),
        content
    )

    if content != original:
        out_path = filepath.replace('.spice', out_suffix)
        with open(out_path, "w") as f:
            f.write(content)
        print(f"  Fixed: {os.path.basename(out_path)}")
        return out_path
    else:
        print(f"  No fix needed: {os.path.basename(filepath)}")
        return filepath


# Fix nfet and pfet tt pm3 models (these have the subckt + slope issues)
files_to_fix = [
    "cells/nfet_01v8/sky130_fd_pr__nfet_01v8__tt.pm3.spice",
    "cells/pfet_01v8/sky130_fd_pr__pfet_01v8__tt.pm3.spice",
    "cells/nfet_01v8/sky130_fd_pr__nfet_01v8__tt.corner.spice",
    "cells/pfet_01v8/sky130_fd_pr__pfet_01v8__tt.corner.spice",
]

for f in files_to_fix:
    path = os.path.join(PDK_DIR, f)
    if os.path.exists(path):
        fix_file(path)
    else:
        print(f"  Not found: {f}")
