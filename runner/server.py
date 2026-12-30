"""Runs approved Ansible playbooks over HTTP, one at a time.

n8n asks for a playbook by name. It cannot send commands, variables or paths,
so a leaked token can do no more than the actions listed below.
"""
import hashlib
import hmac
import json
import os
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ACTIONS = {
    "restart_nginx": ["restart_nginx.yml"],
    "free_disk": ["free_disk.yml"],
    "audit": ["site.yml", "--tags", "config", "--check", "--diff"],
    "apply_config": ["site.yml", "--tags", "config", "--diff"],
}
HOSTS = {"web1", "web2"}
TIMEOUT = 120
lock = threading.Lock()


def execute(action, host):
    """Runs one playbook and returns what the callback plugin reported."""
    with tempfile.NamedTemporaryFile("r", suffix=".json") as report:
        command = ["ansible-playbook", *ACTIONS[action], "--limit", host]
        env = {**os.environ, "PLANTONISTA_REPORT": report.name}
        try:
            run = subprocess.run(command, env=env, capture_output=True, text=True, timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            return {"ok": False, "changes": [], "failures": [], "detail": f"timed out after {TIMEOUT}s"}
        print(run.stdout, run.stderr, flush=True)
        text = report.read()
    result = json.loads(text) if text else {"changes": [], "failures": [run.stderr.strip()[-500:] or "no report"]}
    result["ok"] = run.returncode == 0
    if result["failures"]:
        result["detail"] = "; ".join(result["failures"])
    else:
        result["detail"] = "changed: " + (", ".join(c["task"] for c in result["changes"]) or "nothing")
    return result


def audit(host):
    """Compares the server with the repository. Changes nothing."""
    result = execute("audit", host)
    drift = [c for c in result["changes"] if c["diff"]]
    text = "\n".join(f"# {c['task']}\n{c['diff']}" for c in drift)
    return {
        "host": host,
        "ok": result["ok"],
        "detail": result["detail"],
        "diff": text,
        "fingerprint": hashlib.sha256(text.encode()).hexdigest()[:16] if drift else "",
    }


def apply_config(host, fingerprint):
    """An approval covers the diff that the person read, and nothing else."""
    now = audit(host)
    if not now["ok"]:
        return {"ok": False, "detail": now["detail"]}
    if now["fingerprint"] != fingerprint:
        return {"ok": False, "detail": "refused: the server changed after this approval was requested"}
    return execute("apply_config", host)


def handle(request):
    action, host = request.get("action"), request.get("host")
    if action not in ACTIONS or (host not in HOSTS and not (action == "audit" and host == "all")):
        return 400, {"error": "unknown action or host"}
    with lock:
        if action == "audit":
            hosts = sorted(HOSTS) if host == "all" else [host]
            return 200, {"hosts": [audit(h) for h in hosts]}
        if action == "apply_config":
            return 200, apply_config(host, request.get("fingerprint"))
        return 200, execute(action, host)


class Handler(BaseHTTPRequestHandler):
    token = os.environ.get("RUNNER_TOKEN", "")

    def do_GET(self):
        self.reply(200, {"status": "ok"}) if self.path == "/healthz" else self.reply(404, {})

    def do_POST(self):
        given = self.headers.get("Authorization", "")
        if not self.token or not hmac.compare_digest(given.encode(), f"Bearer {self.token}".encode()):
            return self.reply(401, {"error": "unauthorized"})
        try:
            request = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            assert isinstance(request, dict)
        except (ValueError, AssertionError):
            return self.reply(400, {"error": "expected a JSON object"})
        self.reply(*handle(request))

    def reply(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, form, *args):
        if self.path != "/healthz":
            super().log_message(form, *args)


if __name__ == "__main__":
    ThreadingHTTPServer(("", 8000), Handler).serve_forever()
