"""Utility functions for working with circuits."""
import os
import sys
import json

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from benchmark.sim_wrapper import _find_circuit_dir


def list_circuits():
    """Return list of all available circuit names."""
    circuits_base = os.path.join(os.path.dirname(__file__), '..', 'benchmark', 'circuits')
    result = []
    for difficulty in ['easy', 'medium', 'hard']:
        diff_dir = os.path.join(circuits_base, difficulty)
        if os.path.isdir(diff_dir):
            for name in sorted(os.listdir(diff_dir)):
                config_path = os.path.join(diff_dir, name, 'config.json')
                if os.path.isfile(config_path):
                    result.append(name)
    return result


def get_circuit_info(circuit_name):
    """Return circuit config as a dict with computed fields."""
    cdir = _find_circuit_dir(circuit_name)
    with open(os.path.join(cdir, 'config.json')) as f:
        config = json.load(f)

    config['n_params'] = len(config.get('parameters', []))
    config['n_specs'] = len(config.get('specs', []))
    config['param_names'] = [p['name'] for p in config.get('parameters', [])]
    config['spec_names'] = [s['name'] for s in config.get('specs', [])]

    return config


def get_all_circuits_info():
    """Return info for all circuits."""
    return {name: get_circuit_info(name) for name in list_circuits()}


if __name__ == '__main__':
    circuits = list_circuits()
    print(f"Available circuits ({len(circuits)}):")
    for c in circuits:
        info = get_circuit_info(c)
        print(f"  {c:<25} {info['difficulty']:>6} {info['n_params']:>2} params {info['n_specs']:>2} specs")
