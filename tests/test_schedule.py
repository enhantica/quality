"""An hourly run makes up for a daily refresh that failed or never started."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import releases

NOW = datetime(2026, 12, 24, 0, 0, tzinfo=timezone.utc)


class MissedDay(unittest.TestCase):
    def test_hourly_run_makes_up_for_a_missed_day(self):
        def samples(hours):
            return [{"date": (NOW - timedelta(hours=hours)).isoformat()}]
        self.assertFalse(releases.overdue(samples(25), NOW))
        self.assertTrue(releases.overdue(samples(37), NOW))
        self.assertTrue(releases.overdue([], NOW))


if __name__ == "__main__":
    unittest.main()
