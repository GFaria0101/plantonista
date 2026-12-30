# Runbook

What to do when an e-mail starts with `[ACT NOW]` or `[approve?]`. Messages that start with `[fixed]` or `[closed]` need no action.

`python lab.py status` shows the last incidents, what was tried and what is firing now.

## The site does not answer

The automation restarted nginx twice and stopped. The e-mail holds the reason for each failure.

1. Read the line `Port 80:`. If it names a program other than nginx, find out where it came from before stopping it:
   ```bash
   docker compose exec web2 ss -ltnp
   docker compose exec web2 ps -fp PID
   ```
2. If the failed step is `Check the configuration`, run `docker compose exec web2 nginx -t`. It names the file and line.
3. Fix the cause, then run `docker compose exec web2 service nginx start`.
4. The incident closes by itself when the site answers.

## The log disk is still full

Rotated logs were already deleted, so something else is using the space:

```bash
docker compose exec web1 sh -c 'ls -lhS /var/log/nginx'
```

If the active log is the largest file, find out what is filling it before emptying it. Anything else belongs to someone: ask first.

## The configuration was changed by hand

1. Read the diff in the e-mail. Lines with `-` are on the server, lines with `+` are in the repository.
2. If the change was an emergency fix, reject the request, put the change into `ansible/roles/web`, and run `python lab.py up`. After that there is no difference left.
3. If it was a mistake, approve. Only the diff you read is covered: if the server changes in the meantime, the approval is refused and a new request arrives.

A rejected diff is not asked about again. A different diff is.

## The automation is down

No incident is being handled. This e-mail comes straight from Alertmanager.

```bash
docker compose ps -a n8n runner db
docker compose logs --tail 50 n8n runner
docker compose start n8n
```

Alertmanager repeats alerts, so those that fired in the meantime are handled when n8n returns. Check with `python lab.py status`.

## A server stopped sending metrics

No automatic action exists for this alert. Check `docker compose ps web1 web2`. If the site still answers, only the exporter stopped: run `docker compose exec web1 service prometheus-node-exporter start`.
