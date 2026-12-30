#!/usr/bin/env python3
"""Runs the lab. Needs only Python 3 and Docker Compose.

  python lab.py up                     start and configure everything
  python lab.py status                 incidents and what was done about them
  python lab.py break INCIDENT         cause an incident
  python lab.py fix INCIDENT           do what the person on call would do
  python lab.py verify [INCIDENT ...]  prove how each incident is handled
  python lab.py down [--volumes]       stop (and optionally erase) the lab

Incidents: site-down, disk-full, port-taken, config-drift, stale-approval, automation-down
"""
import json
import re
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SITE = "/etc/nginx/sites-available/site.conf"
LOGS = "/var/log/nginx"
IMPOSTOR = "http.server 80"

BREAK = {
    "site-down": [["web1", "service nginx stop"]],
    "disk-full": [["web1", f"for n in 1 2 3; do head -c 20M /dev/zero > {LOGS}/access.log.$n; done; "
                           f"echo keep > {LOGS}/audit-evidence.txt"]],
    # Another program takes port 80, so no restart can ever work.
    "port-taken": [["web2", f"service nginx stop; cd /tmp && setsid python3 -m {IMPOSTOR} >/dev/null 2>&1 &"]],
    "config-drift": [["web1", f"sed -i '/X-Frame-Options/d' {SITE} && service nginx reload"]],
    "stale-approval": [["web1", f"sed -i '/X-Frame-Options/d' {SITE} && service nginx reload"]],
    "automation-down": [["stop", "n8n"]],
}
FIX = {
    "site-down": [["web1", "service nginx start"]],
    "disk-full": [["web1", f"rm -f {LOGS}/access.log.[0-9]* {LOGS}/audit-evidence.txt"]],
    "port-taken": [["web2", f"pkill -f '[h]ttp.server 80'; sleep 1; service nginx start"]],
    "config-drift": [["apply", "web1"]],
    "stale-approval": [["apply", "web1"]],
    "automation-down": [["start", "n8n"]],
}


def load_env():
    path = ROOT / ".env"
    if not path.exists():
        lines = (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
        # The prefix satisfies n8n's rule: a capital letter and a number.
        lines = [x + "Lab1" + secrets.token_hex(12) if x.endswith("=") else x for x in lines]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    pairs = (x.split("=", 1) for x in path.read_text(encoding="utf-8").splitlines() if "=" in x and x[0] != "#")
    return dict(pairs)


def compose(*args, quiet=False):
    run = subprocess.run(["docker", "compose", *args], cwd=ROOT, capture_output=quiet, text=True, encoding="utf-8")
    if run.returncode:
        raise SystemExit(f"FAILED: docker compose {' '.join(args)}\n{run.stderr or ''}")
    return run.stdout


def carry_out(steps):
    for target, *rest in steps:
        if target.startswith("web"):
            compose("exec", "-T", target, "sh", "-c", rest[0], quiet=True)
        elif target == "apply":
            compose("exec", "-T", "runner", "ansible-playbook", "site.yml", "--tags", "config", "--limit", rest[0],
                    quiet=True)
        else:
            compose(target, *rest, quiet=True)


def http(url, body=None, headers=None):
    data = json.dumps(body).encode() if isinstance(body, dict) else body
    headers = {"Content-Type": "application/json", **(headers or {})}
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data, headers), timeout=10) as response:
            return response.status, response.read().decode(), dict(response.headers)
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode(), dict(error.headers)


def wait_until(what, check, timeout=150):
    started = time.monotonic()
    while True:
        try:
            result = check()
            if result:
                return result
        except OSError:
            pass
        if time.monotonic() - started > timeout:
            raise SystemExit(f"FAILED: timed out after {timeout}s waiting for {what}")
        time.sleep(1)


def check(ok, message):
    if not ok:
        raise SystemExit(f"FAILED: {message}")
    print(f"ok: {message}")


def sql(query):
    """Rows of a query, as dictionaries."""
    text = compose("exec", "-T", "db", "psql", "-U", "postgres", "-d", "plantonista", "-qtAc",
                   f"SELECT coalesce(json_agg(t), '[]') FROM ({query}) t", quiet=True)
    return json.loads(text)


class Lab:
    def __init__(self):
        self.env = load_env()
        self.n8n = f"http://127.0.0.1:{self.env['N8N_PORT']}"
        self.mail = f"http://127.0.0.1:{self.env['MAIL_PORT']}"
        self.prometheus = f"http://127.0.0.1:{self.env['PROMETHEUS_PORT']}"
        self.sites = {h: f"http://127.0.0.1:{self.env[h.upper() + '_PORT']}" for h in ("web1", "web2")}
        self.first_incident = 0
        self.seen_mail = set()

    # --- commands

    def up(self):
        # Maintenance: servers may be rebuilt here, and that is neither an incident nor drift.
        compose("stop", "prometheus", "n8n", quiet=True)
        compose("build")
        compose("up", "-d", "--no-build", "--wait", "web1", "web2", "runner", "db", "mail")
        print("\nAnsible is configuring the servers from scratch...", flush=True)
        compose("exec", "-T", "runner", "ansible-playbook", "site.yml")
        compose("up", "-d", "--no-build", "n8n")
        wait_until("n8n", lambda: http(f"{self.n8n}/healthz/readiness")[0] == 200)
        print("\nLoading the workflows into n8n...", flush=True)
        compose("exec", "-T", "n8n", "sh", "/setup/setup.sh", quiet=True)
        compose("up", "-d", "--no-build")
        wait_until("the workflows", self.n8n_ready)
        status, body, _ = http(f"{self.n8n}/rest/owner/setup", {
            "email": "admin@plantonista.lab", "firstName": "Lab", "lastName": "Admin",
            "password": self.env["N8N_OWNER_PASSWORD"]})
        if status not in (200, 400): # 400: the owner already exists
            raise SystemExit(f"FAILED: n8n owner setup answered HTTP {status}: {body[:300]}")
        wait_until("monitoring", self.monitoring_ready)
        print(f"\nn8n         {self.n8n}  (admin@plantonista.lab, N8N_OWNER_PASSWORD in .env)\n"
              f"E-mails     {self.mail}\nPrometheus  {self.prometheus}/alerts\n"
              f"Sites       {self.sites['web1']}  {self.sites['web2']}")

    def status(self):
        rows = sql("SELECT id, alert, host, status, outcome, history(id) FROM incidents ORDER BY id DESC LIMIT 10")
        for row in rows:
            print(f"#{row['id']} {row['alert']} on {row['host']}: {row['outcome'] or row['status']}")
            for line in row["history"].splitlines():
                print("    " + line)
        print("Firing now:", ", ".join(self.firing()) or "nothing")

    def verify(self, incident):
        print(f"\n== {incident}", flush=True)
        wait_until("a healthy start", lambda: self.n8n_ready() and self.monitoring_ready() and not self.firing()
                   and not sql("SELECT 1 FROM incidents WHERE closed_at IS NULL"))
        # Earlier drills must not use up this one's attempts.
        compose("exec", "-T", "db", "psql", "-U", "postgres", "-d", "plantonista", "-qc",
                "UPDATE actions SET counts = false", quiet=True)
        self.first_incident = sql("SELECT coalesce(max(id), 0) AS id FROM incidents")[0]["id"]
        self.seen_mail = {m["ID"] for m in self.inbox()}
        self.started = time.monotonic()
        try:
            carry_out(BREAK[incident])
            report = getattr(self, "drill_" + incident.replace("-", "_"))()
        except BaseException:
            print(json.dumps(self.incidents(), indent=2))
            carry_out(FIX[incident])
            raise
        return {"incident": incident, **report}

    # --- drills

    def drill_site_down(self):
        wait_until("the site to answer", lambda: self.site("web1") == 200)
        seconds = self.elapsed()
        mail = self.wait_mail("[fixed] SiteDown on web1")
        row = self.only_incident("SiteDown", "web1", "fixed automatically")
        check(len(row["actions"]) == 1, f"one restart was enough, {seconds}s after the site stopped")
        check("restart_nginx" in mail and self.subjects() == ["[fixed] SiteDown on web1: fixed automatically"],
              "one e-mail, after the fact, and nobody was called")
        return {"site_back_s": seconds, "emails": 1}

    def drill_disk_full(self):
        self.wait_mail("[fixed] LogDiskFull on web1")
        row = self.only_incident("LogDiskFull", "web1", "fixed automatically")
        seconds = self.elapsed()
        check(len(row["actions"]) == 1, f"one cleanup was enough, closed after {seconds}s")
        files = compose("exec", "-T", "web1", "ls", LOGS, quiet=True).split()
        check("access.log" in files and "audit-evidence.txt" in files and "access.log.1" not in files,
              "only rotated logs were deleted")
        carry_out([["web1", f"rm {LOGS}/audit-evidence.txt"]])
        return {"closed_s": seconds, "emails": len(self.subjects())}

    def drill_port_taken(self):
        mail = self.wait_mail("[ACT NOW] The site on web2 does not answer")
        seconds = self.elapsed()
        check(mail.count("FAILED") == 2, f"a person was called after 2 failed restarts, {seconds}s after the start")
        check("python3" in mail, "the e-mail names the program that took port 80")
        time.sleep(45) # More than two repeats of the alert.
        row = self.only_incident("SiteDown", "web2")
        check(row["status"] == "escalated" and len(row["actions"]) == 2, "no more attempts while the alert repeats")
        check(len(self.subjects()) == 1, "the person was called only once")
        carry_out(FIX["port-taken"])
        self.wait_mail("[closed] SiteDown on web2: closed after escalation")
        print("ok: the incident closed after the person fixed the cause")
        return {"escalated_s": seconds, "emails": len(self.subjects())}

    def drill_config_drift(self):
        mail = self.wait_mail("[approve?] Configuration of web1")
        seconds = self.elapsed()
        check(self.site("web1") == 200 and not self.firing(), "the site answers and no alert is firing")
        check("+    add_header X-Frame-Options DENY always;" in mail, f"the e-mail shows the diff, after {seconds}s")
        form = self.form_url(mail)
        http(form)
        compose("restart", "n8n", quiet=True)
        wait_until("n8n", self.n8n_ready)
        check(not self.has_header("web1"), "opening the link changed nothing")
        self.answer(form, "Approve")
        self.wait_mail("[fixed] Configuration of web1")
        check(self.has_header("web1"), "approved after a restart of n8n, and the header is back")
        self.only_incident("ConfigDrift", "web1", "fixed after approval")
        check(len(self.subjects()) == 2, "one question and one answer by e-mail")
        return {"asked_s": seconds, "emails": 2}

    def drill_stale_approval(self):
        first = self.form_url(self.wait_mail("[approve?] Configuration of web1"))
        # The server changes again, and the approval arrives before the next audit can notice.
        wait_until("an audit to finish", self.audit_just_finished)
        carry_out([["web1", f"sed -i '/X-Content-Type-Options/d' {SITE} && service nginx reload"]])
        self.answer(first, "Approve")
        mail = self.wait_mail("[not applied] Configuration of web1")
        check("changed again" in mail or "server changed after" in mail, "the old approval was refused")
        check(not self.has_header("web1"), "nothing was changed on the server")
        second = self.form_url(wait_until("a new question", lambda: self.find_mail("[approve?]", skip=1)))
        self.answer(second, "Approve")
        self.wait_mail("[fixed] Configuration of web1")
        check(self.has_header("web1") and self.has_header("web1", "X-Content-Type-Options"),
              "the new question covered both changes, and the approval worked")
        return {"emails": len(self.subjects())}

    def drill_automation_down(self):
        carry_out(BREAK["site-down"])
        mail = self.wait_mail("[ACT NOW] n8n is down")
        seconds = self.elapsed()
        check("without n8n" in mail, f"Alertmanager called a person by itself after {seconds}s")
        check(self.site("web1") != 200, "the site is down and waiting")
        carry_out(FIX["automation-down"])
        wait_until("the site to answer", lambda: self.site("web1") == 200)
        self.wait_mail("[fixed] SiteDown on web1")
        self.only_incident("SiteDown", "web1", "fixed automatically")
        self.wait_mail("[closed] n8n is down")
        print("ok: the alert was not lost, n8n handled it after coming back")
        return {"called_s": seconds, "emails": len(self.subjects())}

    # --- observations

    def elapsed(self):
        return round(time.monotonic() - self.started)

    def n8n_ready(self):
        """The alert webhook is listening, and turns away a caller without the token."""
        return http(f"{self.n8n}/webhook/alerts", {})[0] == 403

    def monitoring_ready(self):
        """Every target reports and every check passes."""
        rows = json.loads(http(f"{self.prometheus}/api/v1/query?query=probe_success%20or%20up%7Bjob%3D%22server%22%7D")[1])
        values = [r["value"][1] for r in rows["data"]["result"]]
        return len(values) == 6 and set(values) == {"1"}

    def firing(self):
        alerts = json.loads(http(f"{self.prometheus}/api/v1/alerts")[1])["data"]["alerts"]
        return sorted(f"{a['labels']['alertname']} on {a['labels']['host']}" for a in alerts)

    def site(self, host):
        try:
            return http(self.sites[host] + "/healthz")[0]
        except OSError:
            return 0

    def has_header(self, host, name="X-Frame-Options"):
        return name in http(self.sites[host])[2]

    def incidents(self):
        return sql("SELECT alert, host, status, outcome, (SELECT coalesce(json_agg(a), '[]') FROM actions a "
                   f"WHERE a.incident_id = i.id) AS actions FROM incidents i WHERE id > {self.first_incident} ORDER BY id")

    def only_incident(self, alert, host, outcome=None):
        rows = self.incidents()
        check([(r["alert"], r["host"], r["outcome"]) for r in rows] == [(alert, host, outcome)],
              f"exactly one incident: {alert} on {host}, {outcome or 'still open'}")
        return rows[0]

    def audit_just_finished(self):
        log = compose("logs", "--since", "2s", "--no-log-prefix", "runner", quiet=True)
        return '"POST /run' in log

    def inbox(self):
        return json.loads(http(f"{self.mail}/api/v1/messages?limit=200")[1])["messages"]

    def new_mail(self):
        return [m for m in reversed(self.inbox()) if m["ID"] not in self.seen_mail]

    def subjects(self):
        return [m["Subject"] for m in self.new_mail()]

    def find_mail(self, start, skip=0):
        found = [m for m in self.new_mail() if m["Subject"].startswith(start)][skip:]
        return found and json.loads(http(f"{self.mail}/api/v1/message/{found[0]['ID']}")[1])["Text"]

    def wait_mail(self, start):
        return wait_until(f"the e-mail {start!r}", lambda: self.find_mail(start))

    def form_url(self, mail):
        return re.search(rf"{self.n8n}/form-waiting/\S+", mail).group()

    def answer(self, url, choice):
        """Submits the approval form the way a browser does."""
        boundary = uuid.uuid4().hex
        body = f'--{boundary}\r\nContent-Disposition: form-data; name="field-0"\r\n\r\n{choice}\r\n--{boundary}--\r\n'
        status, text, _ = http(url, body.encode(), {"Content-Type": f"multipart/form-data; boundary={boundary}"})
        if status != 200:
            raise SystemExit(f"FAILED: the form answered HTTP {status}: {text[:300]}")


def main(args):
    command, rest = (args[0], args[1:]) if args else ("help", [])
    if command == "down":
        load_env()
        return compose("down", *rest)
    if command in ("break", "fix", "verify"):
        if any(x not in BREAK for x in rest) or (command != "verify" and len(rest) != 1):
            raise SystemExit(__doc__)
    if command not in ("up", "status", "break", "fix", "verify"):
        raise SystemExit(__doc__)
    lab = Lab()
    if command == "up":
        lab.up()
    elif command == "status":
        lab.status()
    elif command == "verify":
        reports = [lab.verify(name) for name in rest or BREAK]
        (ROOT / "reports").mkdir(exist_ok=True)
        (ROOT / "reports" / "latest.json").write_text(json.dumps(reports, indent=2) + "\n", encoding="utf-8")
        print("\nPASSED:", ", ".join(r["incident"] for r in reports))
    else:
        carry_out((BREAK if command == "break" else FIX)[rest[0]])
        print(f"{command} {rest[0]}: done")


if __name__ == "__main__":
    main(sys.argv[1:])
