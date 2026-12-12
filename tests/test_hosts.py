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
            pool.report("spark", ok=False, reason="éteint")
            self.assertIsNone(pool.choose("gpu"))
            self.assertEqual(pool.choose("light")["name"], "pc")

    def test_parallel_sparks_take_one_job_each(self):
        with tempfile.TemporaryDirectory() as tmp:
            pool = Pool(Path(tmp) / "hosts.json")
            pool.add("spark-1", ["gpu"])
            pool.add("spark-2", ["gpu"])
            first = pool.choose("gpu")["name"]
            pool.claim(first)
            second = pool.choose("gpu")["name"]
            self.assertNotEqual(first, second)
            pool.claim(second)
            self.assertIsNone(pool.choose("gpu"))
            pool.release(first)
            self.assertEqual(pool.choose("gpu")["name"], first)

    def test_a_down_pc_does_not_stop_the_service(self):
        with tempfile.TemporaryDirectory() as tmp:
            pool = Pool(Path(tmp) / "hosts.json")
            pool.add("pc", ["light"])
            pool.add("annaraspberry", ["light", "sms", "watch"])
            pool.report("pc", ok=False, reason="ssh refused")
            self.assertEqual(pool.choose("light")["name"], "annaraspberry")
            self.assertEqual(pool.problems(), [{"name": "pc", "reason": "ssh refused"}])
            pool.report("annaraspberry", ok=False, reason="no reply")
            self.assertIsNone(pool.choose("sms"))
            self.assertEqual(
                pool.problems(),
                [
                    {"name": "pc", "reason": "ssh refused"},
                    {"name": "annaraspberry", "reason": "no reply"},
                ],
            )
