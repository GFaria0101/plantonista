# Verification evidence

Measured on 2026-12-30 with `python lab.py verify`, on a new installation (empty volumes). Linux, Docker 29.10.2, n8n 3.7.8, ansible-core 2.16, Prometheus 3.17.0, PostgreSQL 17.

| Incident | Result | Time after the incident was caused | E-mails |
|---|---|---|---|
| `site-down` | Fixed with one restart | Site back after 21 s | 1 |
| `disk-full` | Fixed with one cleanup; a file that is not a rotated log was kept | Closed after 29 s | 1 |
| `port-taken` | Two failed restarts, then a person was called once | Called after 79 s | 2 |
| `config-drift` | Diff shown, n8n restarted, approved, fixed | Asked after 14 s | 2 |
| `stale-approval` | Old approval refused, new one accepted | not measured | 4 |
| `automation-down` | Called without n8n; the pending incident was fixed when n8n returned | Called after 23 s | 3 |

Times come from a single run. Most of each one is detection: checks run every 5 seconds, alerts need 10 to 15 seconds of evidence, and the audit runs every 30 seconds.

After this run, only the layout of the approval form changed. `config-drift` and `stale-approval` were run again with it and passed.

In that second run `config-drift` took 55 s to ask: the same diff had been fixed less than a minute before, and the audit ignores a repeat for one minute so that a late report does not reopen a fixed incident.

## Also checked

- 18 tests: the runner refuses unknown tokens, actions and servers; eight simultaneous deliveries of one alert cause one action; a service that keeps dying is escalated instead of restarted forever.
- The approval form was answered in a real browser (Chromium).
- An alert without a name breaks workflow 1 on purpose: workflow 4 sent `[ACT NOW] The automation itself failed`.
- Running `up` again with both servers recreated raised no alert and sent no e-mail.
- `ansible-lint` passes with the `production` profile, and `promtool` accepts the rules and their tests.

## Continuous integration

GitHub Actions runs the tests and each incident on a new Linux installation. [This run](https://github.com/GFaria0101/plantonista/actions/runs/52988388293) passed all six.

An earlier run failed in four of them. Both servers built the same image tag in parallel, so Compose could replace a server after Ansible had configured it. The image is now built once.

## Not verified

- Windows and macOS have not been tested.
