# Plantonista

**English** · [Português (Brasil)](README.pt-BR.md)

[![Incident drills](https://github.com/GFaria0101/plantonista/actions/workflows/ci.yml/badge.svg)](https://github.com/GFaria0101/plantonista/actions/workflows/ci.yml)

*Plantonista* is Portuguese for "the person on call".

**The site goes down at 3 a.m. Who gets up to restart it? And if a restart does not help, who stops the robot from trying all night?**

A small on-call automation that runs on your machine. Prometheus notices the incident, n8n decides what to do and Ansible does it over SSH. When the action is risky, a person approves it first. When it does not work, the automation stops and calls someone. Everything runs locally with Docker. No company code, customer data or paid services.

| Incident | What breaks | What the automation does |
|---|---|---|
| `site-down` | nginx stops | Restarts it. One e-mail, after the fact |
| `disk-full` | Logs fill the disk | Deletes rotated logs and nothing else |
| `port-taken` | Another program takes port 80, so no restart can work | Tries twice, stops, and calls a person with the name of the program |
| `config-drift` | Someone edits a server by hand. The site still answers, so no alert fires | Finds the difference, shows the diff and asks before putting it back |
| `stale-approval` | The server changes again before the approval arrives | Refuses the old approval and asks again |
| `automation-down` | n8n itself stops | Alertmanager calls a person without going through n8n. Pending alerts are handled when it returns |

```mermaid
flowchart LR
  P[Prometheus] --> M[Alertmanager]
  M -- webhook --> N[n8n]
  M -- only if the automation is down --> E[E-mail]
  N -- may I act? --> D[(PostgreSQL)]
  N -- playbook name --> R[Ansible runner]
  R -- SSH --> S[web1 and web2]
  P -- checks --> S
  N -- report, call or approval --> E
```

## Run it

**Requirements:** Docker with Compose, Python 3 and about 2 GB of free memory. The first run downloads the images.

```bash
python lab.py up
python lab.py verify
python lab.py down --volumes
```

`up` creates random passwords in `.env`, starts two bare Ubuntu servers, configures them with Ansible and loads the workflows into n8n. `verify` causes each incident and fails if the reaction is not exactly the expected one: too many attempts, a missing or extra e-mail, or a change without approval.

### Step by step

1. Open the mailbox at <http://127.0.0.1:8025> and n8n at <http://127.0.0.1:5678>. Sign in as `admin@plantonista.lab` with the `N8N_OWNER_PASSWORD` from `.env`.
2. Run `python lab.py break config-drift`. The site keeps answering at <http://127.0.0.1:8091>.
3. Within about 30 seconds, an e-mail shows the diff. Open the link and approve or reject.
4. Run `python lab.py break port-taken` and wait for the call. Solve it with the [runbook](docs/runbook.md), or with `python lab.py fix port-taken`.
5. `python lab.py status` shows each incident and what was tried.

![The n8n workflow that responds to alerts](docs/workflow-alerts.png)

![The approval form with the diff](docs/approval-form.png)

[Runbook](docs/runbook.md) · [Verification evidence](docs/verification.md)

## Design decisions

- **Knowing when to stop.** Each alert has a limit of attempts per server in 10 minutes, counted across incidents. A service that comes back and dies again does not restart forever.
- **The limit lives in the database.** Alertmanager repeats alerts and may deliver the same one twice. The decision is one PostgreSQL function with a row lock, so two deliveries cannot both act. n8n shows the flow, and the rule can be tested without it.
- **n8n cannot run commands.** It holds no SSH key. It sends the name of an action and of a server to a small runner that accepts four actions and two servers.
- **An approval covers one diff.** The runner compares the server again before applying. If anything changed since the e-mail, it refuses.
- **The link opens a form.** Mail scanners open links, so a link that approves directly could be "clicked" by nobody.
- **A wait that survives.** The approval is stored in PostgreSQL. `verify` restarts n8n between the question and the answer.
- **Drift is not an alert.** The audit runs the same playbook that configures the servers with `--check --diff`. A stopped service is left out of it, because monitoring already covers that.
- **Someone watches the watchman.** The alert about n8n and the runner goes from Alertmanager straight to e-mail.

## Changing a workflow

Edit it in n8n, export it as JSON (**⋯ → Download**), replace the file in `n8n/workflows` and keep the `id`. `python lab.py up` loads the version in this repository and replaces the one in n8n.

**Limits of the lab:** the servers are containers without systemd, n8n uses the database administrator account, and everything is plain HTTP on `127.0.0.1`. Checks run every 5 seconds to keep the drills short; in production they would normally be slower. If the whole machine stops, nothing calls anyone: that needs a check from outside.

n8n is free to self-host under its [Sustainable Use License](https://docs.n8n.io/sustainable-use-license/). The code in this repository is under the [MIT license](LICENSE).
