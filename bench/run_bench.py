#!/usr/bin/env python3
"""Benchmark runner for the Sandcastle Protocol simulation.

Writes bench/results.json with every named scenario (each policy averaged
over at least five seeds) plus a tide-period sweep, and prints a human
table. Deterministic given the core.

If the Slice A core is absent this exits 1 with a clear message and does
not create results.json: published numbers must come from running this
script against the merged core, never from invention.

Simulation only; see SPEC.md for the model and its honest limits.
"""

from __future__ import annotations

import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sandcastle import sim  # noqa: E402

RESULTS_PATH = pathlib.Path(__file__).resolve().parent / "results.json"


def build_results(seeds=sim.DEFAULT_SEEDS, periods=sim.TIDE_SWEEP_PERIODS):
    """Build the results dict. Raises RuntimeError if the core is absent."""
    sim.require_core()
    return {
        "generated_by": "bench/run_bench.py against sandcastle/core.py "
        f"(simulation; scenarios averaged over seeds {list(seeds)})",
        "scenarios": sim.run_all_scenarios(seeds=seeds),
        "tide_sweep": sim.run_tide_sweep(periods=periods, seeds=seeds),
    }


def _row(label, result):
    return (
        f"{label:<24} {result['availability']:>12.4f} "
        f"{result['downtime_ticks']:>10.1f} {result['state_lost_items']:>12.1f} "
        f"{result['final_corruption']:>10.1f} {result['total_cost']:>10.2f}"
    )


def format_table(results):
    lines = [
        "Sandcastle Protocol benchmark (simulation only)",
        f"{'scenario / policy':<24} {'availability':>12} {'downtime':>10} "
        f"{'state lost':>12} {'final corr':>10} {'cost':>10}",
    ]
    for name, policies in results["scenarios"].items():
        lines.append(name)
        for policy in sim.POLICIES:
            lines.append(_row(f"  {policy}", policies[policy]))
    lines.append("tide sweep (default config, varying tide_period)")
    for entry in results["tide_sweep"]:
        lines.append(f"tide_period={entry['tide_period']}")
        for policy in sim.POLICIES:
            lines.append(_row(f"  {policy}", entry["policies"][policy]))
    return "\n".join(lines)


def main(argv=None):
    if argv:
        print("usage: run_bench.py  (no arguments)", file=sys.stderr)
        return 2
    if not sim.CORE_AVAILABLE:
        print(
            "error: sandcastle core (sandcastle/core.py, Slice A) is not "
            "present, so no benchmark can run. bench/results.json was NOT "
            "created; numbers are only ever produced against the merged core.",
            file=sys.stderr,
        )
        return 1
    results = build_results()
    RESULTS_PATH.write_text(json.dumps(results, indent=2) + "\n")
    print(format_table(results))
    print(f"\nwrote {RESULTS_PATH}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
