import tempfile
import unittest
from pathlib import Path

from alwaysbot.hosts import Pool


class PoolTests(unittest.TestCase):
    def test_picks_the_machine_that_has_what_is_needed(self):
        with tempfile.TemporaryDirectory() as tmp:
            pool = Pool(Path(tmp) / "hosts.json")
            pool.add("pc", ["page", "light"])
            pool.add("spark", ["gpu"])
            pool.add("ugreen", ["disk"])
            self.assertEqual(pool.choose("gpu")["name"], "spark")
            self.assertEqual(pool.choose("disk")["name"], "ugreen")

    def test_waits_when_the_right_machine_is_off(self):
        with tempfile.TemporaryDirectory() as tmp:
            pool = Pool(Path(tmp) / "hosts.json")
            pool.add("pc", ["light"])
            pool.add("spark", ["gpu"])
            pool.set_online("spark", False)
            self.assertIsNone(pool.choose("gpu"))
            self.assertEqual(pool.choose("light")["name"], "pc")
