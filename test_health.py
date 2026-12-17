import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
AT = "2026-12-15T10:00:00Z"


class HealthCLI(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.inventory = {"services": [
            {"service": "db", "tier": "critical", "max_age_seconds": 60},
            {"service": "worker", "tier": "supporting", "max_age_seconds": 180},
        ]}
        self.rows = [self.row("db"), self.row("worker")]

    @staticmethod
    def row(name, state="healthy", time=AT):
        return {"service": name, "status": state, "observed_at": time}

    def run_report(self, at=AT, fmt="json", raw_snapshot=None):
        inv, obs = self.root / "inventory.json", self.root / "snapshot.json"
        inv.write_text(json.dumps(self.inventory), encoding="utf-8")
        obs.write_text(json.dumps({"observations": self.rows}) if raw_snapshot is None else raw_snapshot,
                       encoding="utf-8")
        return subprocess.run(
            [sys.executable, "-B", str(HERE / "health.py"), str(inv), str(obs),
             "--at", at, "--format", fmt], capture_output=True, text=True, timeout=5,
        )

    def test_all_fresh_including_exact_boundary_across_offsets(self):
        self.rows[0]["observed_at"] = "2026-12-15T13:59:00+04:00"
        result = self.run_report()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["services"][0]["age_seconds"], 60)

    def test_blocked_when_critical_signal_is_stale_despite_last_healthy(self):
        self.rows[0]["observed_at"] = "2026-12-15T09:58:59Z"
        result = self.run_report()
        self.assertEqual(result.returncode, 3, result.stderr)
        db = json.loads(result.stdout)["services"][0]
        self.assertEqual((db["status"], db["observed_status"], db["age_seconds"]),
                         ("stale", "healthy", 61))

    def test_critical_unknown_down_and_missing_block(self):
        for state in ("unknown", "down", "missing"):
            with self.subTest(state=state):
                self.rows = [self.row("worker")]
                if state != "missing":
                    self.rows.append(self.row("db", state))
                result = self.run_report()
                self.assertEqual(result.returncode, 3, result.stderr)
                self.assertEqual(json.loads(result.stdout)["services"][0]["status"], state)

    def test_degraded_critical_and_down_supporting_get_attention(self):
        self.rows = [self.row("worker", "down"), self.row("db", "degraded")]
        result = self.run_report(fmt="text")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("ATTENTION", result.stdout)
        self.assertIn("db [critical]: degraded", result.stdout)
        self.assertIn("worker [supporting]: down", result.stdout)

    def test_blocked_takes_precedence_over_later_supporting_issue(self):
        self.rows = [self.row("worker", "down"), self.row("db", "down")]
        result = self.run_report()
        self.assertEqual(result.returncode, 3, result.stderr)

    def test_future_skipped_and_latest_past_wins_in_unsorted_snapshot(self):
        self.rows += [self.row("db", "down", "2026-12-15T10:00:01Z"),
                      self.row("db", "down", "2026-12-15T09:59:59Z")]
        result = self.run_report()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["ignored_future_observations"], 1)
        self.assertEqual(self.run_report("2026-12-15T10:00:01Z").returncode, 3)

    def test_duplicate_same_instant_in_different_offsets_rejected(self):
        self.rows.append(self.row("db", "down", "2026-12-15T14:00:00+04:00"))
        result = self.run_report()
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("duplicate observation", result.stderr)

    def test_rejects_naive_and_invalid_offset(self):
        for at in ("2026-12-15T10:00:00", "2026-12-15T10:00:00+00:60",
                   "2026-12-15T10:00:00-00:00"):
            with self.subTest(at=at):
                result = self.run_report(at)
                self.assertEqual(result.returncode, 2)
                self.assertFalse(result.stdout)

    def test_unknown_service_and_unknown_status_are_input_errors(self):
        self.rows.append(self.row("ghost"))
        result = self.run_report()
        self.assertEqual(result.returncode, 2)
        self.assertIn("must exist", result.stderr)
        self.rows[-1] = self.row("worker", "yellow")
        result = self.run_report()
        self.assertEqual(result.returncode, 2)
        self.assertIn("invalid observed status", result.stderr)

    def test_rejects_bool_as_max_age(self):
        self.inventory["services"][0]["max_age_seconds"] = True
        result = self.run_report()
        self.assertEqual(result.returncode, 2)
        self.assertIn("positive integer", result.stderr)

    def test_duplicate_json_key_is_invalid(self):
        result = self.run_report(raw_snapshot='{"observations":[],"observations":[]}')
        self.assertEqual(result.returncode, 2)
        self.assertIn("duplicate JSON key", result.stderr)


if __name__ == "__main__":
    unittest.main()
