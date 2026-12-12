import json
import random
import unittest

from sandcastle import POLICIES, Recipe, SimConfig, simulate
from sandcastle import core

EXPECTED_KEYS = {
    "policy",
    "ticks",
    "served",
    "offered",
    "availability",
    "downtime_ticks",
    "tides",
    "rebuilds",
    "crashes",
    "mean_recovery_ticks",
    "state_lost_items",
    "final_corruption",
    "peak_corruption",
    "total_cost",
    "cost_breakdown",
}

CLEAN = SimConfig(corruption_rate=0.0, failure_rate=0.0)


def mean_availability(policy, config, seeds=range(5)):
    return sum(
        simulate(policy, SimConfig(**{**config.__dict__, "seed": s}))[
            "availability"
        ]
        for s in seeds
    ) / len(list(seeds))


class ApiTest(unittest.TestCase):
    def test_policies_and_reexports(self):
        self.assertEqual(
            POLICIES, ("persistent", "sandcastle", "sandcastle_no_carry")
        )
        self.assertIs(core.Recipe, Recipe)
        self.assertIs(core.SimConfig, SimConfig)
        self.assertIs(core.simulate, simulate)

    def test_defaults(self):
        self.assertEqual(Recipe("castle").build_ticks, 8)
        self.assertEqual(
            Recipe("castle").components, ("api", "worker", "cache")
        )
        cfg = SimConfig()
        self.assertEqual((cfg.ticks, cfg.tide_period, cfg.seed), (2000, 200, 42))

    def test_result_exact_keys_and_json_serialisable(self):
        for policy in POLICIES:
            result = simulate(policy)
            self.assertEqual(set(result), EXPECTED_KEYS)
            self.assertEqual(
                set(result["cost_breakdown"]),
                {"rebuild", "carry", "persistence", "repair"},
            )
            json.dumps(result)  # must not raise
            self.assertEqual(result["policy"], policy)
            self.assertEqual(result["offered"], 2000 * 10)
            self.assertAlmostEqual(
                result["availability"],
                result["served"] / result["offered"],
            )
            self.assertAlmostEqual(
                result["total_cost"], sum(result["cost_breakdown"].values())
            )
            self.assertGreaterEqual(result["availability"], 0.0)
            self.assertLessEqual(result["availability"], 1.0)


class DeterminismAndTraceTest(unittest.TestCase):
    def test_same_inputs_identical_result(self):
        for policy in POLICIES:
            self.assertEqual(simulate(policy), simulate(policy))

    def test_seed_changes_stochastic_outcome(self):
        results = {
            simulate("persistent", SimConfig(seed=s))["served"]
            for s in range(10)
        }
        self.assertGreater(len(results), 1)

    def test_identical_trace_fairness_sanity(self):
        # No tide in horizon, no corruption, no state, and sandcastle
        # rebuild time equal to persistent base recovery (4): the two
        # policies then differ only in labels/costs, so facing the
        # identical failure trace they must crash/serve identically.
        cfg = SimConfig(
            ticks=2000,
            tide_period=100000,
            carry_window=20,
            state_items=0,
            corruption_rate=0.0,
            failure_rate=0.05,
            seed=7,
        )
        recipe = Recipe("castle", build_ticks=4)
        persistent = simulate("persistent", cfg, recipe)
        sandcastle = simulate("sandcastle", cfg, recipe)
        self.assertGreater(persistent["crashes"], 0)
        for key in ("crashes", "downtime_ticks", "served", "availability"):
            self.assertEqual(persistent[key], sandcastle[key], key)
        self.assertEqual(persistent["mean_recovery_ticks"], 4.0)
        self.assertEqual(sandcastle["mean_recovery_ticks"], 4.0)

    def test_extreme_rates_are_exact(self):
        # failure every tick: crash on tick 0, down that tick.
        cfg = SimConfig(ticks=1, corruption_rate=0.0, failure_rate=1.0)
        for policy in POLICIES:
            result = simulate(policy, cfg)
            self.assertEqual(result["crashes"], 1)
            self.assertEqual(result["served"], 0.0)
            self.assertEqual(result["downtime_ticks"], 1)


class TideCarryAndCorruptionTest(unittest.TestCase):
    def test_tide_schedule_downtime_and_costs_clean(self):
        result = simulate("sandcastle", CLEAN)
        self.assertEqual(result["tides"], 9)  # ticks 200..1800
        self.assertEqual(result["rebuilds"], 9)
        self.assertEqual(result["downtime_ticks"], 9 * 8)
        self.assertEqual(result["state_lost_items"], 0)  # capacity 120 >= 100
        self.assertEqual(result["cost_breakdown"]["rebuild"], 9 * 50.0)
        self.assertAlmostEqual(result["cost_breakdown"]["carry"], 9 * 100 * 0.1)
        self.assertEqual(result["cost_breakdown"]["persistence"], 0.0)
        self.assertEqual(result["cost_breakdown"]["repair"], 0.0)
        self.assertAlmostEqual(result["availability"], 1 - 72 / 2000)

    def test_tide_resets_corruption_except_poisoned_carry(self):
        # Corruption lands every up-tick: 200 units by the tide at 200.
        # Full carry reintroduces round(200 * 1.0 * 0.25) = 50; down
        # 200..207; one more unit lands on tick 208.
        cfg = SimConfig(ticks=209, corruption_rate=1.0, failure_rate=0.0)
        carried = simulate("sandcastle", cfg)
        self.assertEqual(carried["peak_corruption"], 200)
        self.assertEqual(carried["final_corruption"], 51)
        self.assertEqual(carried["state_lost_items"], 0)

        # No carry: no poison, all state lost, corruption restarts at 0.
        bare = simulate("sandcastle_no_carry", cfg)
        self.assertEqual(bare["peak_corruption"], 200)
        self.assertEqual(bare["final_corruption"], 1)
        self.assertEqual(bare["state_lost_items"], 100)
        self.assertEqual(bare["cost_breakdown"]["carry"], 0.0)

    def test_poison_scales_with_carried_fraction(self):
        cfg = SimConfig(
            ticks=209,
            corruption_rate=1.0,
            failure_rate=0.0,
            carry_capacity=50,
        )
        result = simulate("sandcastle", cfg)
        # round(200 * 0.5 * 0.25) = 25 poisoned units, +1 on tick 208.
        self.assertEqual(result["final_corruption"], 26)
        self.assertEqual(result["state_lost_items"], 50)

    def test_carry_capacity_limits_state_survival(self):
        cfg = SimConfig(
            ticks=401,
            corruption_rate=0.0,
            failure_rate=0.0,
            carry_capacity=30,
            state_items=100,
        )
        result = simulate("sandcastle", cfg)
        self.assertEqual(result["tides"], 2)
        self.assertEqual(result["state_lost_items"], 2 * 70)
        self.assertAlmostEqual(result["cost_breakdown"]["carry"], 2 * 30 * 0.1)
        full = simulate(
            "sandcastle",
            SimConfig(
                ticks=401, corruption_rate=0.0, failure_rate=0.0,
                carry_capacity=100, state_items=100,
            ),
        )
        self.assertLess(result["served"], full["served"])

    def test_no_carry_ablation(self):
        carried = simulate("sandcastle", CLEAN)
        bare = simulate("sandcastle_no_carry", CLEAN)
        self.assertEqual(bare["state_lost_items"], 9 * 100)
        self.assertLess(bare["availability"], carried["availability"])
        self.assertEqual(bare["downtime_ticks"], carried["downtime_ticks"])

        corrupting = SimConfig(corruption_rate=0.1, failure_rate=0.0)
        self.assertLessEqual(
            simulate("sandcastle_no_carry", corrupting)["peak_corruption"],
            simulate("sandcastle", corrupting)["peak_corruption"],
        )

    def test_missing_state_decays_linearly(self):
        # 10 clean ticks serve 100; tide at 10, build 1 tick; then
        # missing fraction 1.0, 0.9, ..., 0.2 over ticks 11..19, so
        # served fractions 0, 0.1, ..., 0.8 at demand 10 sum to 36.
        cfg = SimConfig(
            ticks=20,
            tide_period=10,
            carry_window=5,
            state_items=100,
            state_regen_ticks=10,
            corruption_rate=0.0,
            failure_rate=0.0,
        )
        result = simulate(
            "sandcastle_no_carry", cfg, Recipe("castle", build_ticks=1)
        )
        self.assertAlmostEqual(result["served"], 136.0)
        self.assertEqual(result["downtime_ticks"], 1)
        self.assertEqual(result["state_lost_items"], 100)

    def test_instant_regen_removes_missing_state_penalty(self):
        cfg = SimConfig(
            corruption_rate=0.0, failure_rate=0.0, state_regen_ticks=0
        )
        bare = simulate("sandcastle_no_carry", cfg)
        self.assertEqual(bare["state_lost_items"], 900)
        self.assertAlmostEqual(bare["availability"], 1 - 72 / 2000)

    def test_downtime_clipped_by_horizon_but_rebuild_counted(self):
        cfg = SimConfig(ticks=201, corruption_rate=0.0, failure_rate=0.0)
        result = simulate("sandcastle", cfg)
        self.assertEqual(result["tides"], 1)
        self.assertEqual(result["rebuilds"], 1)
        self.assertEqual(result["downtime_ticks"], 1)


class PersistentTest(unittest.TestCase):
    def test_clean_persistent_pays_persistence_and_repairs(self):
        result = simulate("persistent", CLEAN)
        self.assertEqual(result["availability"], 1.0)
        self.assertEqual(result["tides"], 0)
        self.assertEqual(result["rebuilds"], 0)
        self.assertEqual(result["state_lost_items"], 0)
        self.assertAlmostEqual(
            result["cost_breakdown"]["persistence"], 2000 * 0.05
        )
        # Repairs at ticks 500, 1000, 1500, no downtime (generous).
        self.assertEqual(result["cost_breakdown"]["repair"], 3 * 80.0)
        self.assertEqual(result["downtime_ticks"], 0)
        self.assertEqual(result["mean_recovery_ticks"], 0.0)

    def test_repair_halves_corruption_no_downtime(self):
        cfg = SimConfig(ticks=501, corruption_rate=1.0, failure_rate=0.0)
        result = simulate("persistent", cfg)
        # 500 units by tick 500; repair halves to 250, +1 that tick.
        self.assertEqual(result["peak_corruption"], 500)
        self.assertEqual(result["final_corruption"], 251)
        self.assertEqual(result["cost_breakdown"]["repair"], 80.0)
        self.assertEqual(result["downtime_ticks"], 0)

    def test_repair_interval_zero_never_repairs(self):
        cfg = SimConfig(
            ticks=600, corruption_rate=1.0, failure_rate=0.0,
            repair_interval=0,
        )
        result = simulate("persistent", cfg)
        self.assertEqual(result["final_corruption"], 600)
        self.assertEqual(result["cost_breakdown"]["repair"], 0.0)

    def test_error_fraction_capped_at_half(self):
        cfg = SimConfig(ticks=100, corruption_rate=1.0, failure_rate=0.0)
        result = simulate("persistent", cfg)
        expected = sum(
            10 * (1 - min(0.5, (tick + 1) * 0.01)) for tick in range(100)
        )
        self.assertAlmostEqual(result["served"], expected)

    def test_crash_recovery_grows_with_corruption(self):
        # Replicate the trace to find the first crash and the
        # corruption accumulated before it, then check the formula.
        cfg = SimConfig(
            ticks=2000, corruption_rate=0.5, failure_rate=0.01, seed=3,
            repair_interval=0,
        )
        rng = random.Random(cfg.seed)
        corruption = 0
        expected_recovery = None
        for _ in range(cfg.ticks):
            corruption_event = rng.random() < cfg.corruption_rate
            failure_event = rng.random() < cfg.failure_rate
            if failure_event:
                expected_recovery = 4 + corruption // 2
                break
            if corruption_event:
                corruption += 1
        self.assertIsNotNone(expected_recovery)
        self.assertGreater(corruption, 0)
        # Truncate the horizon just after that first crash.
        short = SimConfig(
            **{**cfg.__dict__, "ticks": _ + 1}
        )
        result = simulate("persistent", short)
        self.assertEqual(result["crashes"], 1)
        self.assertEqual(result["mean_recovery_ticks"], float(expected_recovery))
        self.assertEqual(result["state_lost_items"], 0)


class CrashSandcastleTest(unittest.TestCase):
    def test_crash_outside_carry_window_loses_all_state(self):
        cfg = SimConfig(ticks=1, corruption_rate=0.0, failure_rate=1.0)
        result = simulate("sandcastle", cfg)
        self.assertEqual(result["crashes"], 1)
        self.assertEqual(result["rebuilds"], 1)
        self.assertEqual(result["tides"], 0)
        self.assertEqual(result["state_lost_items"], 100)
        self.assertEqual(result["cost_breakdown"]["carry"], 0.0)
        self.assertEqual(result["mean_recovery_ticks"], 8.0)

    def test_crash_inside_carry_window_carries_state(self):
        # carry_window == tide_period: every crash is in the window.
        cfg = SimConfig(
            ticks=1, tide_period=20, carry_window=20,
            corruption_rate=0.0, failure_rate=1.0,
        )
        result = simulate("sandcastle", cfg)
        self.assertEqual(result["state_lost_items"], 0)
        self.assertAlmostEqual(result["cost_breakdown"]["carry"], 100 * 0.1)

    def test_no_carry_crash_loses_state_even_in_window(self):
        cfg = SimConfig(
            ticks=1, tide_period=20, carry_window=20,
            corruption_rate=0.0, failure_rate=1.0,
        )
        result = simulate("sandcastle_no_carry", cfg)
        self.assertEqual(result["state_lost_items"], 100)


class DirectionalFindingsTest(unittest.TestCase):
    """Expected honest findings, checked not assumed (see CONTRACT)."""

    def test_persistent_wins_clean(self):
        persistent = simulate("persistent", CLEAN)
        sandcastle = simulate("sandcastle", CLEAN)
        self.assertGreater(
            persistent["availability"], sandcastle["availability"]
        )
        self.assertLess(persistent["total_cost"], sandcastle["total_cost"])

    def test_sandcastle_wins_availability_under_corruption(self):
        cfg = SimConfig(corruption_rate=0.1, failure_rate=0.0)
        self.assertGreater(
            mean_availability("sandcastle", cfg),
            mean_availability("persistent", cfg),
        )
        # ...but not on cost at these constants: rebuilds are dearer
        # than persistence + generous repairs.
        self.assertGreater(
            simulate("sandcastle", cfg)["total_cost"],
            simulate("persistent", cfg)["total_cost"],
        )

    def test_sandcastle_wins_availability_when_failure_prone(self):
        cfg = SimConfig(corruption_rate=0.1, failure_rate=0.02)
        self.assertGreater(
            mean_availability("sandcastle", cfg),
            mean_availability("persistent", cfg),
        )

    def test_state_heavy_and_frequent_tides_lose(self):
        state_heavy = SimConfig(
            corruption_rate=0.0, failure_rate=0.0,
            state_items=1000, carry_capacity=120,
        )
        self.assertLess(
            simulate("sandcastle", state_heavy)["availability"],
            simulate("persistent", state_heavy)["availability"],
        )
        frequent = SimConfig(
            corruption_rate=0.0, failure_rate=0.0,
            tide_period=25, carry_window=5,
        )
        self.assertLess(
            simulate("sandcastle", frequent)["availability"], 0.75
        )

    def test_extreme_corruption_poison_saturates(self):
        # Honest limit of the model: at corruption_rate=1.0 the error
        # fraction is capped at 0.5 for both policies and poisoned
        # carry keeps the rebuilt castle above the cap, so rebuild
        # downtime makes sandcastle availability *worse*.  The
        # sandcastle advantage lives in the moderate-corruption
        # regime, not at saturation.
        cfg = SimConfig(corruption_rate=1.0, failure_rate=0.0)
        self.assertLess(
            simulate("sandcastle", cfg)["availability"],
            simulate("persistent", cfg)["availability"],
        )


class ValidationTest(unittest.TestCase):
    def test_invalid_policy(self):
        with self.assertRaises(ValueError):
            simulate("immortal")
        with self.assertRaises(ValueError):
            simulate("")

    def test_invalid_config_values(self):
        bad = [
            SimConfig(ticks=0),
            SimConfig(ticks=-5),
            SimConfig(ticks=True),
            SimConfig(demand_per_tick=-1),
            SimConfig(tide_period=0),
            SimConfig(carry_window=-1),
            SimConfig(carry_window=201),  # > tide_period
            SimConfig(carry_capacity=-1),
            SimConfig(state_items=-1),
            SimConfig(state_regen_ticks=-1),
            SimConfig(corruption_rate=-0.1),
            SimConfig(corruption_rate=1.1),
            SimConfig(failure_rate=2.0),
            SimConfig(repair_interval=-1),
            SimConfig(rebuild_cost=-1.0),
            SimConfig(carry_cost_per_item=-0.1),
            SimConfig(persistence_cost_per_tick=-0.05),
            SimConfig(repair_cost=-80.0),
        ]
        for cfg in bad:
            with self.subTest(cfg=cfg):
                with self.assertRaises(ValueError):
                    simulate("persistent", cfg)

    def test_invalid_recipe(self):
        for recipe in (
            Recipe(""),
            Recipe("castle", components=()),
            Recipe("castle", components=("api", "")),
            Recipe("castle", build_ticks=0),
            Recipe("castle", build_ticks=-1),
        ):
            with self.subTest(recipe=recipe):
                with self.assertRaises(ValueError):
                    simulate("sandcastle", SimConfig(), recipe)


if __name__ == "__main__":
    unittest.main()
