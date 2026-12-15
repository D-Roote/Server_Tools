import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import watcher


class IntervalTests(unittest.TestCase):
    def test_precedence_and_validation(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(watcher, "HERE", Path(directory)), patch.dict(os.environ, clear=True):
            self.assertEqual(watcher.poll_interval({}), 60)
            self.assertEqual(watcher.poll_interval({"poll_interval_seconds": 2}), 2)
            env = Path(directory) / ".env"
            env.write_text("POLL_INTERVAL_SECONDS=0.25\n")
            self.assertEqual(watcher.poll_interval({"poll_interval_seconds": 2}), 0.25)
            os.environ["POLL_INTERVAL_SECONDS"] = "0.125"
            self.assertEqual(watcher.poll_interval({}), 0.125)
            for value in ("", "0", "-1", "nan", "inf", "abc"):
                with self.subTest(value=value), self.assertRaises(ValueError):
                    os.environ["POLL_INTERVAL_SECONDS"] = value
                    watcher.poll_interval({})

    def test_loop_delays(self):
        for interval, elapsed, error, expected in [(0.5, 0.125, None, 0.375), (2, 0.25, None, 1.75), (0.25, 1, None, 0), (0.5, 0, ValueError(), 30)]:
            settings = {"targets": [{"gallery_id": "sff", "head_id": 50}], "max_pages_per_check": 1, "poll_interval_seconds": interval}
            with self.subTest(expected=expected), patch.object(sys, "argv", ["watcher.py"]), patch.object(watcher, "load_settings", return_value=(settings, {})), patch.object(watcher, "load_state", return_value={}), patch.object(watcher, "poll_one", side_effect=error), patch.object(watcher.time, "monotonic", side_effect=[0, elapsed]), patch.object(watcher.time, "sleep", side_effect=KeyboardInterrupt) as sleep:
                self.assertEqual(watcher.main(), 0)
                sleep.assert_called_once_with(expected)
