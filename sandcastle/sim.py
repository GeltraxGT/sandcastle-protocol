"""Named scenarios and sweeps for the Sandcastle Protocol simulation.

This module is Slice B. It depends only on the Slice A core API described in
CONTRACT.md (``SimConfig``, ``Recipe``, ``POLICIES``, ``simulate``). The core
is imported tolerantly: when it is absent (slices merged in any order) this
module still imports, ``CORE_AVAILABLE`` is ``False``, scenario definitions
remain inspectable, and anything that needs to run a simulation raises
``RuntimeError`` with a clear message instead of crashing at import time.

Everything here is a simulation. No number produced by this module describes
a real deployment.
"""

from __future__ import annotations

try:  # Normal case: imported as sandcastle.sim (with or without __init__.py;
    # Python 3 namespace packages make the relative import work either way).
    from .core import POLICIES, Recipe, SimConfig, simulate

    CORE_AVAILABLE = True
    _CORE_IMPORT_ERROR = None
except ImportError as exc:  # Core slice not merged yet.
    CORE_AVAILABLE = False
    _CORE_IMPORT_ERROR = exc
    POLICIES = ("persistent", "sandcastle", "sandcastle_no_carry")
    Recipe = None  # type: ignore[assignment]
    SimConfig = None  # type: ignore[assignment]
    simulate = None  # type: ignore[assignment]

__all__ = [
    "CORE_AVAILABLE",
    "DEFAULT_SEEDS",
    "POLICIES",
    "SCENARIOS",
    "TIDE_SWEEP_PERIODS",
    "average_results",
    "require_core",
    "run_all_scenarios",
    "run_scenario",
    "run_tide_sweep",
]

#: Seeds averaged over by default. At least five, per CONTRACT.md.
DEFAULT_SEEDS = (42, 43, 44, 45, 46)

#: Tide periods swept by the benchmark.
TIDE_SWEEP_PERIODS = (25, 50, 100, 200, 400, 800)

# name -> (description, SimConfig overrides). Overrides are plain dicts so
# they can be defined and inspected without the core present; they are applied
# as SimConfig(**overrides, seed=seed) at run time.
SCENARIOS = {
    "clean": (
        "Low corruption and rare failures: dissolving should mostly be "
        "pure loss, so the persistent baseline is expected to win.",
        {"corruption_rate": 0.002, "failure_rate": 0.0005},
    ),
    "corrupting": (
        "High corruption rate: a service that never dies accumulates "
        "damage between repairs, while each rebuild starts clean "
        "(except for poisoned carry).",
        {"corruption_rate": 0.15, "failure_rate": 0.002},
    ),
    "failure_prone": (
        "Frequent crashes: persistent recovery slows as corruption "
        "grows, while a sandcastle just rebuilds early.",
        {"corruption_rate": 0.02, "failure_rate": 0.02},
    ),
    "state_heavy": (
        "Far more state wants to survive than the carry budget allows "
        "(600 items, capacity 120): most state is lost at every tide.",
        {"state_items": 600, "carry_capacity": 120},
    ),
    "frequent_tide": (
        "Short tide period (50 ticks): rebuild downtime is paid very "
        "often, which can outweigh the corruption it clears.",
        {"tide_period": 50},
    ),
}


def require_core():
    """Raise a clear RuntimeError if the Slice A core is not present."""
    if not CORE_AVAILABLE:
        raise RuntimeError(
            "sandcastle core (sandcastle/core.py, Slice A) is not available; "
            f"cannot run simulations yet (import error: {_CORE_IMPORT_ERROR})"
        )


def average_results(results):
    """Mean of numeric fields across result dicts from the same policy.

    ``policy`` and ``ticks`` are carried through unchanged; every other
    numeric field (including each ``cost_breakdown`` entry) is averaged.
    """
    if not results:
        raise ValueError("average_results needs at least one result")
    averaged = {"policy": results[0]["policy"], "ticks": results[0]["ticks"]}
    for key, value in results[0].items():
        if key in averaged:
            continue
        if key == "cost_breakdown":
            averaged[key] = {
                part: sum(r[key][part] for r in results) / len(results)
                for part in value
            }
        elif isinstance(value, (int, float)):
            averaged[key] = sum(r[key] for r in results) / len(results)
        else:
            averaged[key] = value
    return averaged


def _run_policies(overrides, seeds):
    require_core()
    seeds = tuple(seeds)
    if not seeds:
        raise ValueError("at least one seed is required")
    outcome = {}
    for policy in POLICIES:
        results = [
            simulate(policy, SimConfig(**overrides, seed=seed), Recipe("castle"))
            for seed in seeds
        ]
        outcome[policy] = average_results(results)
    return outcome


def run_scenario(name, seeds=DEFAULT_SEEDS):
    """Run one named scenario for every policy, averaged over ``seeds``.

    Returns ``{policy: averaged_result}``. Raises ``ValueError`` for an
    unknown scenario name and ``RuntimeError`` if the core is absent.
    """
    if name not in SCENARIOS:
        raise ValueError(
            f"unknown scenario {name!r}; known: {', '.join(sorted(SCENARIOS))}"
        )
    _description, overrides = SCENARIOS[name]
    return _run_policies(overrides, seeds)


def run_all_scenarios(seeds=DEFAULT_SEEDS):
    """Run every scenario. Returns ``{name: {policy: averaged_result}}``."""
    return {name: run_scenario(name, seeds=seeds) for name in SCENARIOS}


def run_tide_sweep(periods=TIDE_SWEEP_PERIODS, seeds=DEFAULT_SEEDS):
    """Sweep tide_period under otherwise-default config.

    Returns a list of ``{"tide_period": p, "policies": {policy: result}}``
    with each result averaged over ``seeds``.
    """
    return [
        {"tide_period": period, "policies": _run_policies({"tide_period": period}, seeds)}
        for period in periods
    ]
