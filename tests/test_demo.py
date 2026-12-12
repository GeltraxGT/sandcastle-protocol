"""Slice C demo checks: files, no external resources, honest label,
controls present, reduced-motion handling. Skips cleanly if the demo
slice is absent (per CONTRACT.md)."""

import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
INDEX = WEB / "index.html"
SCRIPT = WEB / "sandcastle.js"
STYLE = WEB / "style.css"


class DemoTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not INDEX.is_file():
            raise unittest.SkipTest("demo slice absent: web/index.html missing")
        cls.html = INDEX.read_text(encoding="utf-8")
        cls.js = SCRIPT.read_text(encoding="utf-8") if SCRIPT.is_file() else ""
        cls.css = STYLE.read_text(encoding="utf-8") if STYLE.is_file() else ""

    def test_demo_files_exist(self):
        for path in (INDEX, SCRIPT, STYLE):
            self.assertTrue(path.is_file(), f"missing {path}")
            self.assertGreater(path.stat().st_size, 0, f"empty {path}")

    def test_no_external_resources(self):
        for name, text in (("index.html", self.html),
                           ("sandcastle.js", self.js),
                           ("style.css", self.css)):
            self.assertNotIn("http://", text, name)
            self.assertNotIn("https://", text, name)
            # No protocol-relative or remote src=/href=/url() targets.
            self.assertIsNone(
                re.search(r"""(?:src|href)\s*=\s*["'](?://|https?:)""", text),
                f"remote src/href in {name}")
            self.assertIsNone(
                re.search(r"""url\(\s*["']?(?://|https?:)""", text),
                f"remote url() in {name}")
        # Local assets are referenced relatively.
        self.assertIn('href="style.css"', self.html)
        self.assertIn('src="sandcastle.js"', self.html)

    def test_simulation_label_present(self):
        self.assertIn("Simulation", self.html)
        self.assertRegex(self.html, r"(?i)simulation")
        # Honest limits, not just the word.
        self.assertIn("not a real deployment", self.html)

    def test_controls_and_ids_present(self):
        for element_id in (
            "scene", "loading", "status-line", "tick-count",
            "tide-period", "corruption-rate", "carry-capacity",
            "tide-period-value", "corruption-rate-value",
            "carry-capacity-value",
            "pause-play", "step", "reset",
        ):
            self.assertIn(f'id="{element_id}"', self.html, element_id)
        # Sliders are native, keyboard-operable range inputs with labels.
        self.assertEqual(self.html.count('type="range"'), 3)
        for element_id in ("tide-period", "corruption-rate", "carry-capacity"):
            self.assertIn(f'for="{element_id}"', self.html)
        self.assertIn("<button", self.html)
        # Canvas has a text alternative; status is announced in words.
        self.assertIn('role="img"', self.html)
        self.assertIn("aria-label", self.html)
        self.assertIn('aria-live="polite"', self.html)

    def test_policy_counters_present(self):
        for policy in ("persistent", "sandcastle", "sandcastle-no-carry"):
            for kind in ("status", "availability", "served", "state-lost",
                         "cost", "corruption", "downtime"):
                self.assertIn(f'id="{kind}-{policy}"', self.html,
                              f"{kind}-{policy}")
        # Counters are computed live, not hard-coded results.
        self.assertIn("availability", self.js)
        self.assertIn("stateLostItems", self.js)

    def test_reduced_motion_handling_present(self):
        self.assertIn("prefers-reduced-motion", self.js)
        self.assertIn("prefers-reduced-motion", self.css)
        self.assertIn("matchMedia", self.js)

    def test_loading_state_present(self):
        self.assertIn('id="loading"', self.html)
        self.assertIn("Loading simulation", self.html)
        # JS dismisses it once initialised.
        self.assertIn('getElementById("loading")', self.js)

    def test_model_rules_mirrored_in_js(self):
        # Contract constants / rules the demo claims to mirror.
        for token in ("carryWindow", "buildTicks", "poison",
                      "persistenceCostPerTick", "repairInterval"):
            self.assertIn(token, self.js, token)


if __name__ == "__main__":
    unittest.main()
