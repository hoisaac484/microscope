"""Local regression checks for results, data permissions, and request parsing."""

import tempfile
import unittest
from pathlib import Path

from benchmarks.legacy import Broker, demo, plan, seed


class TestCore(unittest.TestCase):
    """Check the complete demo and two rejected requests."""

    def test_demo(self):
        """The two-stage run must be correct and respect the demo data policy."""
        # Arrange: build a small, repeatable source database.
        with tempfile.TemporaryDirectory() as temporary_directory:
            database_path = Path(temporary_directory) / "source.db"
            seed(database_path, 1000)

            # Act: run both stages and collect the report.
            report = demo(database_path, "investigate customer 1024")

            # Assert: check answers, source integrity, and access decisions.
            self.assertTrue(report["baseline_match"])
            self.assertTrue(report["source_unchanged"])
            self.assertGreater(
                report["stages"][1]["records"],
                report["stages"][0]["records"],
            )
            approvals = [event["approved"] for event in report["policy_events"]]
            self.assertEqual(approvals, [True, False, False])
            self.assertFalse(report["stages"][1]["result"]["salary_data_present"])

    def test_invalid_request(self):
        """The planner must reject text outside its supported request format."""
        with self.assertRaises(ValueError):
            plan("select all salaries")

    def test_unauthorised_target(self):
        """The Broker must reject a target without the demo account grant."""
        with tempfile.TemporaryDirectory() as temporary_directory:
            database_path = Path(temporary_directory) / "source.db"
            seed(database_path, 10)

            with self.assertRaises(PermissionError):
                Broker(database_path, 9999)


if __name__ == "__main__":
    unittest.main()
