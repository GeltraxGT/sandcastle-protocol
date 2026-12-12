import importlib.util
import pathlib
import subprocess
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sandcastle import sim  # noqa: E402

CLI = ROOT / "bin" / "sandcastle"


def run_cli(*args):
    return subprocess.run(
        [sys.executable, str(CLI), *args],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )


def load_bench():
    spec = importlib.util.spec_from_file_location(
        "run_bench", ROOT / "bench" / "run_bench.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ScenarioDefinitionTest(unittest.TestCase):
    """These run with or without the core: sim imports tolerantly."""

    def test_scenario_names(self):
        self.assertEqual(
            set(sim.SCENARIOS),
            {"clean", "corrupting", "failure_prone", "state_heavy", "frequent_tide"},
        )

    def test_scenarios_are_description_and_overrides(self):
        for name, (description, overrides) in sim.SCENARIOS.items():
            with self.subTest(name=name):
                self.assertIsInstance(description, str)
                self.assertTrue(description)
                self.assertIsInstance(overrides, dict)
                self.assertTrue(overrides)

    def test_scenario_intent(self):
        self.assertLess(sim.SCENARIOS["clean"][1]["corruption_rate"], 0.02)
        self.assertGreater(sim.SCENARIOS["corrupting"][1]["corruption_rate"], 0.02)
        self.assertGreater(sim.SCENARIOS["failure_prone"][1]["failure_rate"], 0.002)
        heavy = sim.SCENARIOS["state_heavy"][1]
        self.assertGreater(heavy["state_items"], heavy["carry_capacity"] * 2)
        self.assertLess(sim.SCENARIOS["frequent_tide"][1]["tide_period"], 200)

    def test_unknown_scenario_raises(self):
        with self.assertRaises(ValueError):
            sim.run_scenario("nope")

    def test_average_results(self):
        fake = [
            {"policy": "p", "ticks": 10, "served": 8.0,
             "cost_breakdown": {"rebuild": 2.0, "carry": 0.0,
                                "persistence": 1.0, "repair": 0.0}},
            {"policy": "p", "ticks": 10, "served": 10.0,
             "cost_breakdown": {"rebuild": 4.0, "carry": 2.0,
                                "persistence": 1.0, "repair": 0.0}},
        ]
        avg = sim.average_results(fake)
        self.assertEqual(avg["policy"], "p")
        self.assertEqual(avg["ticks"], 10)
        self.assertEqual(avg["served"], 9.0)
        self.assertEqual(avg["cost_breakdown"]["rebuild"], 3.0)


class CliUsageTest(unittest.TestCase):
    """Usage handling must work even when the core slice is absent."""

    def test_help_exits_0(self):
        proc = run_cli("--help")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("demo", proc.stdout)
        self.assertIn("sim", proc.stdout)

    def test_no_args_exits_2(self):
        self.assertEqual(run_cli().returncode, 2)

    def test_unknown_command_exits_2(self):
        self.assertEqual(run_cli("frobnicate").returncode, 2)

    def test_sim_without_scenario_exits_2(self):
        self.assertEqual(run_cli("sim").returncode, 2)

    def test_sim_unknown_scenario_exits_2(self):
        proc = run_cli("sim", "nope")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("clean", proc.stderr)

    def test_extra_args_exit_2(self):
        self.assertEqual(run_cli("demo", "extra").returncode, 2)


@unittest.skipUnless(sim.CORE_AVAILABLE, "core slice (Slice A) not present")
class WithCoreTest(unittest.TestCase):
    def test_demo_exits_0_and_names_policies(self):
        proc = run_cli("demo")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        for policy in sim.POLICIES:
            self.assertIn(policy, proc.stdout)

    def test_sim_clean_exits_0(self):
        proc = run_cli("sim", "clean")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("availability", proc.stdout)

    def test_run_scenario_shape(self):
        outcome = sim.run_scenario("clean", seeds=(1, 2))
        self.assertEqual(set(outcome), set(sim.POLICIES))
        for result in outcome.values():
            self.assertIn("availability", result)
            self.assertIn("cost_breakdown", result)

    def test_bench_structure_tiny(self):
        bench = load_bench()
        results = bench.build_results(seeds=(7,), periods=(50,))
        self.assertIn("generated_by", results)
        self.assertEqual(set(results["scenarios"]), set(sim.SCENARIOS))
        for policies in results["scenarios"].values():
            self.assertEqual(set(policies), set(sim.POLICIES))
        self.assertEqual(len(results["tide_sweep"]), 1)
        entry = results["tide_sweep"][0]
        self.assertEqual(entry["tide_period"], 50)
        self.assertEqual(set(entry["policies"]), set(sim.POLICIES))
        self.assertIn("availability", bench.format_table(results))


@unittest.skipIf(sim.CORE_AVAILABLE, "core present; absent-core path N/A")
class WithoutCoreTest(unittest.TestCase):
    def test_demo_exits_1_clearly(self):
        proc = run_cli("demo")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("core", proc.stderr)

    def test_bench_script_exits_1_and_writes_nothing(self):
        results = ROOT / "bench" / "results.json"
        existed = results.exists()
        proc = subprocess.run(
            [sys.executable, str(ROOT / "bench" / "run_bench.py")],
            capture_output=True, text=True, cwd=ROOT,
        )
        self.assertEqual(proc.returncode, 1)
        self.assertIn("NOT", proc.stderr)
        self.assertEqual(results.exists(), existed)


if __name__ == "__main__":
    unittest.main()
