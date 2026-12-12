import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent


class ScaffoldTest(unittest.TestCase):
    def test_contract_exists(self):
        self.assertTrue((ROOT / "CONTRACT.md").is_file())

    def test_licence_exists(self):
        self.assertIn("MIT", (ROOT / "LICENSE").read_text())


if __name__ == "__main__":
    unittest.main()
