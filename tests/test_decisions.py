"""The decision functions, in a throwaway PostgreSQL. Needs Docker, but not the lab."""
import subprocess
import time
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

DB = Path(__file__).resolve().parent.parent / "db"
NAME = "plantonista-test-" + uuid.uuid4().hex[:8]


def psql(query):
    run = subprocess.run(["docker", "exec", NAME, "psql", "-h", "127.0.0.1", "-U", "postgres", "-d", "plantonista",
                          "-qtA", "-v", "ON_ERROR_STOP=1", "-c", query], capture_output=True, text=True)
    if run.returncode:
        raise RuntimeError(run.stderr)
    return run.stdout.strip()


def alert(status="firing", name="SiteDown"):
    return psql(f"SELECT decision FROM on_alert('{name}', 'web1', '{status}', 'summary')")


def finish(ok):
    psql(f"SELECT on_action_finished((SELECT max(id) FROM actions), {ok}, 'detail')")


def wait(interval):
    """Moves the past further away instead of sleeping."""
    psql(f"UPDATE actions SET started_at = started_at - interval '{interval}', "
         f"finished_at = finished_at - interval '{interval}'")


def audit(fingerprint, ok=True):
    return psql(f"SELECT decision FROM on_audit('web1', {ok}, '{fingerprint}', 'diff')")


def answer(text):
    return psql(f"SELECT decision FROM on_answer((SELECT max(id) FROM incidents), {text})")


def setUpModule():
    subprocess.run(["docker", "run", "-d", "--rm", "--name", NAME, "-e", "POSTGRES_PASSWORD=test",
                    "-v", f"{DB}:/docker-entrypoint-initdb.d:ro", "postgres:17-alpine"], check=True, capture_output=True)
    for _ in range(60):
        try:
            return psql("SELECT 1 FROM policy LIMIT 1")
        except RuntimeError:
            time.sleep(1)
    raise RuntimeError("PostgreSQL did not start")


def tearDownModule():
    subprocess.run(["docker", "rm", "-f", NAME], capture_output=True)


class Decisions(unittest.TestCase):
    def setUp(self):
        psql("TRUNCATE incidents, actions")

    def test_simultaneous_deliveries_act_once(self):
        with ThreadPoolExecutor(8) as pool:
            decisions = list(pool.map(lambda _: alert(), range(8)))
        self.assertEqual(sorted(decisions), ["act"] + ["ignore"] * 7)

    def test_a_service_that_keeps_dying_is_not_restarted_forever(self):
        for _ in range(2):
            self.assertEqual(alert(), "act")
            finish(ok=True)
            self.assertEqual(alert("resolved"), "closed")
            wait("1 minute")
        self.assertEqual(alert(), "escalate")
        self.assertEqual(alert(), "ignore")

    def test_old_attempts_stop_counting(self):
        for _ in range(3):
            self.assertEqual(alert(), "act")
            finish(ok=True)
            alert("resolved")
            wait("6 minutes")

    def test_monitoring_gets_time_to_notice_the_fix(self):
        alert()
        finish(ok=True)
        self.assertEqual(alert(), "ignore")
        wait("21 seconds")
        self.assertEqual(alert(), "act")

    def test_a_lost_action_does_not_block_the_incident(self):
        alert()
        wait("4 minutes")
        self.assertEqual(alert(), "ignore")
        wait("2 minutes")
        self.assertEqual(alert(), "act")

    def test_an_alert_without_a_policy_goes_to_a_person(self):
        self.assertEqual(alert(name="SomethingNew"), "escalate")

    def test_a_resolved_alert_nobody_opened_is_ignored(self):
        self.assertEqual(alert("resolved"), "ignore")

    def test_a_diff_is_asked_about_once_even_after_a_rejection(self):
        self.assertEqual([audit("a"), audit("a")], ["ask", "ignore"])
        self.assertEqual(answer("'Reject'"), "rejected")
        self.assertEqual([audit("a"), audit("b")], ["ignore", "ask"])

    def test_an_unreachable_server_is_not_drift_nor_a_fix(self):
        self.assertEqual(audit("", ok=False), "ignore")
        audit("a")
        self.assertEqual(audit("", ok=False), "ignore")

    def test_silence_is_not_approval(self):
        audit("a")
        self.assertEqual(answer("NULL"), "expired")
        self.assertEqual(answer("'Approve'"), "late")

    def test_two_approvals_apply_once(self):
        audit("a")
        self.assertEqual([answer("'Approve'"), answer("'Approve'")], ["apply", "late"])


if __name__ == "__main__":
    unittest.main()
