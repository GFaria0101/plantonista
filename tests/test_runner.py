"""What the runner accepts, without SSH or servers: ansible-playbook is replaced."""
import json
import sys
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "runner"))
import server


def drift(diff):
    changes = [{"host": "web1", "task": "Site configuration", "diff": diff}] if diff else []
    return {"ok": True, "changes": changes, "failures": [], "detail": ""}


class Api(unittest.TestCase):
    def setUp(self):
        server.Handler.token = "secret"
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)
        patcher = patch.object(server, "execute", return_value=drift("- old\n+ new"))
        self.execute = patcher.start()
        self.addCleanup(patcher.stop)

    def post(self, body, token="secret"):
        request = urllib.request.Request(f"http://127.0.0.1:{self.http.server_port}/run", json.dumps(body).encode(),
                                         {"Authorization": f"Bearer {token}"})
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as error:
            return error.code, json.load(error)

    def test_needs_the_token(self):
        self.assertEqual(self.post({"action": "restart_nginx", "host": "web1"}, token="wrong")[0], 401)
        self.execute.assert_not_called()

    def test_an_unset_token_locks_the_door(self):
        server.Handler.token = ""
        self.assertEqual(self.post({"action": "restart_nginx", "host": "web1"}, token="")[0], 401)

    def test_runs_only_listed_actions_on_listed_hosts(self):
        for body in ({"action": "../site.yml", "host": "web1"}, {"action": "restart_nginx", "host": "web1:db"},
                     {"action": "restart_nginx", "host": "all"}, {"action": "restart_nginx"}, {}):
            self.assertEqual(self.post(body)[0], 400, body)
        self.assertEqual(self.post([])[0], 400)
        self.execute.assert_not_called()

    def test_audit_covers_every_server(self):
        status, body = self.post({"action": "audit", "host": "all"})
        self.assertEqual((status, [h["host"] for h in body["hosts"]]), (200, ["web1", "web2"]))

    def test_applies_only_the_approved_diff(self):
        approved = server.audit("web1")["fingerprint"]
        self.execute.return_value = drift("- old\n- older\n+ new")
        body = self.post({"action": "apply_config", "host": "web1", "fingerprint": approved})[1]
        self.assertFalse(body["ok"])
        self.assertIn("refused", body["detail"])
        self.assertNotIn("apply_config", [c.args[0] for c in self.execute.call_args_list])

    def test_refuses_to_apply_without_a_fingerprint(self):
        self.assertFalse(self.post({"action": "apply_config", "host": "web1"})[1]["ok"])

    def test_no_difference_has_an_empty_fingerprint(self):
        self.execute.return_value = drift("")
        self.assertEqual(server.audit("web1")["fingerprint"], "")


if __name__ == "__main__":
    unittest.main()
