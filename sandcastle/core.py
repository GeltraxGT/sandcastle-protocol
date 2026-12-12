"""Sandcastle Protocol simulation core.

A deterministic, stdlib-only, no-I/O tick simulation comparing a
persistent service against services that periodically dissolve (the
tide) and are rebuilt from a recipe, carrying a bounded amount of
state out before each tide.

This is a simulation with chosen constants, not a measurement of any
real system.  See CONTRACT.md / SPEC.md for the model rules and the
honest limits.

Model details refined beyond the contract (documented here):

* The exogenous trace (one corruption Bernoulli draw and one failure
  Bernoulli draw per tick, in that order) is generated up front from
  ``random.Random(seed)`` and is identical for every policy facing the
  same config, so policies differ only in how they respond.
* Tides land at tick indices ``tide_period, 2*tide_period, ...``
  (tick 0 is the start of the world, never a tide).  A tide or crash
  makes that tick the first downtime tick.  A tide takes precedence
  over a crash scheduled on the same tick.
* Corruption and failure events only land while the service is up;
  events falling in downtime are ignored (the trace is still the
  same, the castle is simply not there to be hit).  A corruption unit
  landing on a tick affects that tick's error fraction.
* Persistent repairs happen at tick indices that are multiples of
  ``repair_interval`` while the service is up (a repair tick falling
  in crash downtime is skipped), cost ``repair_cost``, halve
  corruption (floor), and cause no downtime.  That is generous to
  the persistent baseline.
* Lost state: the missing-state fraction becomes
  ``max(current_missing, lost / state_items)`` and then decays
  linearly to zero over ``state_regen_ticks`` up-ticks
  (``state_regen_ticks == 0`` means instant regeneration).  The
  served fraction is ``max(0, 1 - error_fraction - missing)``.
* ``mean_recovery_ticks`` averages the scheduled recovery downtime
  per crash (not clipped by the end of the horizon), while
  ``downtime_ticks`` counts only downtime ticks inside the horizon.
* The initial build is not charged; ``rebuild_cost`` is charged per
  tide/crash rebuild.  Persistence cost is charged every tick,
  including downtime ticks.
"""

from __future__ import annotations

import random
from dataclasses import dataclass

__all__ = ["Recipe", "SimConfig", "POLICIES", "simulate"]

POLICIES = ("persistent", "sandcastle", "sandcastle_no_carry")


@dataclass(frozen=True)
class Recipe:
    name: str
    components: tuple[str, ...] = ("api", "worker", "cache")
    build_ticks: int = 8  # rebuild downtime in ticks, >= 1


@dataclass(frozen=True)
class SimConfig:
    ticks: int = 2000
    demand_per_tick: int = 10  # requests offered per tick
    tide_period: int = 200  # ticks between tides (sandcastle only)
    carry_window: int = 20  # ticks before tide when carry-out runs
    carry_capacity: int = 120  # max state items carried per tide
    state_items: int = 100  # state items that want to survive
    state_regen_ticks: int = 50  # ticks to regenerate lost state
    corruption_rate: float = 0.02  # prob/tick of a corruption unit landing
    failure_rate: float = 0.002  # prob/tick of a crash
    repair_interval: int = 500  # persistent: ticks between repairs (0=never)
    seed: int = 42
    # cost model (credits)
    rebuild_cost: float = 50.0
    carry_cost_per_item: float = 0.1
    persistence_cost_per_tick: float = 0.05
    repair_cost: float = 80.0


def _require_int(name: str, value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an int, got {value!r}")
    return value


def _require_number(name: str, value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number, got {value!r}")
    result = float(value)
    if result != result or result in (float("inf"), float("-inf")):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return result


def _validate(policy: str, config: SimConfig, recipe: Recipe) -> None:
    if policy not in POLICIES:
        raise ValueError(
            f"unknown policy {policy!r}; expected one of {POLICIES}"
        )
    if not isinstance(config, SimConfig):
        raise ValueError(f"config must be a SimConfig, got {config!r}")
    if not isinstance(recipe, Recipe):
        raise ValueError(f"recipe must be a Recipe, got {recipe!r}")

    if not isinstance(recipe.name, str) or not recipe.name:
        raise ValueError("recipe name must be a non-empty string")
    if (
        not isinstance(recipe.components, tuple)
        or not recipe.components
        or any(not isinstance(c, str) or not c for c in recipe.components)
    ):
        raise ValueError(
            "recipe components must be a non-empty tuple of non-empty strings"
        )
    if _require_int("build_ticks", recipe.build_ticks) < 1:
        raise ValueError("build_ticks must be >= 1")

    int_fields = (
        "ticks",
        "demand_per_tick",
        "tide_period",
        "carry_window",
        "carry_capacity",
        "state_items",
        "state_regen_ticks",
        "repair_interval",
        "seed",
    )
    for field in int_fields:
        _require_int(field, getattr(config, field))

    if config.ticks < 1:
        raise ValueError("ticks must be >= 1")
    if config.demand_per_tick < 0:
        raise ValueError("demand_per_tick must be >= 0")
    if config.tide_period < 1:
        raise ValueError("tide_period must be >= 1")
    if config.carry_window < 0:
        raise ValueError("carry_window must be >= 0")
    if config.carry_window > config.tide_period:
        raise ValueError("carry_window must be <= tide_period")
    if config.carry_capacity < 0:
        raise ValueError("carry_capacity must be >= 0")
    if config.state_items < 0:
        raise ValueError("state_items must be >= 0")
    if config.state_regen_ticks < 0:
        raise ValueError("state_regen_ticks must be >= 0")
    if config.repair_interval < 0:
        raise ValueError("repair_interval must be >= 0")

    for field in ("corruption_rate", "failure_rate"):
        rate = _require_number(field, getattr(config, field))
        if not 0.0 <= rate <= 1.0:
            raise ValueError(f"{field} must be in [0, 1], got {rate!r}")
    for field in (
        "rebuild_cost",
        "carry_cost_per_item",
        "persistence_cost_per_tick",
        "repair_cost",
    ):
        if _require_number(field, getattr(config, field)) < 0:
            raise ValueError(f"{field} must be >= 0")


def _trace(config: SimConfig) -> tuple[list[bool], list[bool]]:
    """The exogenous trace: identical for every policy at this seed."""
    rng = random.Random(config.seed)
    corruption_events = []
    failure_events = []
    for _ in range(config.ticks):
        corruption_events.append(rng.random() < config.corruption_rate)
        failure_events.append(rng.random() < config.failure_rate)
    return corruption_events, failure_events


def simulate(
    policy: str,
    config: SimConfig = SimConfig(),
    recipe: Recipe = Recipe("castle"),
) -> dict:
    """Run one policy against the seeded trace; return the result dict."""
    _validate(policy, config, recipe)
    corruption_events, failure_events = _trace(config)

    is_sandcastle = policy != "persistent"
    carries = policy == "sandcastle"

    corruption = 0
    peak_corruption = 0
    downtime_remaining = 0
    missing_fraction = 0.0
    missing_decay = 0.0  # per up-tick linear decay of missing_fraction

    served = 0.0
    downtime_ticks = 0
    tides = 0
    rebuilds = 0
    crashes = 0
    recovery_total = 0
    state_lost_items = 0
    cost = {"rebuild": 0.0, "carry": 0.0, "persistence": 0.0, "repair": 0.0}

    def lose_state(carried: int) -> None:
        """Account for state not carried across a dissolve."""
        nonlocal state_lost_items, missing_fraction, missing_decay
        lost = config.state_items - carried
        state_lost_items += lost
        if lost <= 0 or config.state_items == 0:
            return
        if config.state_regen_ticks == 0:
            return  # regenerated instantly; no missing-state window
        missing_fraction = max(
            missing_fraction, lost / config.state_items
        )
        missing_decay = missing_fraction / config.state_regen_ticks

    def dissolve(carried: int) -> None:
        """Sandcastle rebuild: reset corruption (minus poisoned carry)."""
        nonlocal corruption, downtime_remaining, rebuilds
        carried_fraction = (
            carried / config.state_items if config.state_items else 0.0
        )
        corruption = round(corruption * carried_fraction * 0.25)
        lose_state(carried)
        cost["carry"] += carried * config.carry_cost_per_item
        cost["rebuild"] += config.rebuild_cost
        rebuilds += 1
        downtime_remaining = recipe.build_ticks

    def carried_amount() -> int:
        return min(config.carry_capacity, config.state_items) if carries else 0

    for tick in range(config.ticks):
        if not is_sandcastle:
            cost["persistence"] += config.persistence_cost_per_tick

        if downtime_remaining > 0:
            downtime_remaining -= 1
            downtime_ticks += 1
            continue

        # Up at the start of this tick.
        if is_sandcastle and tick > 0 and tick % config.tide_period == 0:
            tides += 1
            dissolve(carried_amount())
            downtime_remaining -= 1
            downtime_ticks += 1
            continue

        if failure_events[tick]:
            crashes += 1
            if is_sandcastle:
                # Carry only if the crash lands inside a carry window:
                # the next tide is within carry_window ticks.
                ticks_to_tide = config.tide_period - (tick % config.tide_period)
                in_window = ticks_to_tide <= config.carry_window
                recovery = recipe.build_ticks
                dissolve(carried_amount() if in_window else 0)
            else:
                recovery = 4 + corruption // 2
                downtime_remaining = recovery
            recovery_total += recovery
            downtime_remaining -= 1
            downtime_ticks += 1
            continue

        if (
            not is_sandcastle
            and config.repair_interval > 0
            and tick > 0
            and tick % config.repair_interval == 0
        ):
            corruption //= 2
            cost["repair"] += config.repair_cost

        if corruption_events[tick]:
            corruption += 1
            peak_corruption = max(peak_corruption, corruption)

        error_fraction = min(0.5, corruption * 0.01)
        served_fraction = max(0.0, 1.0 - error_fraction - missing_fraction)
        served += config.demand_per_tick * served_fraction

        if missing_fraction > 0.0:
            missing_fraction = max(0.0, missing_fraction - missing_decay)

    offered = config.ticks * config.demand_per_tick
    return {
        "policy": policy,
        "ticks": config.ticks,
        "served": served,
        "offered": offered,
        "availability": served / offered if offered else 0.0,
        "downtime_ticks": downtime_ticks,
        "tides": tides,
        "rebuilds": rebuilds,
        "crashes": crashes,
        "mean_recovery_ticks": (
            recovery_total / crashes if crashes else 0.0
        ),
        "state_lost_items": state_lost_items,
        "final_corruption": corruption,
        "peak_corruption": peak_corruption,
        "total_cost": sum(cost.values()),
        "cost_breakdown": cost,
    }
