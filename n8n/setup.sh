#!/bin/sh
# Loads credentials (from .env) and workflows (from this folder), then publishes them.
# Runs inside n8n after its first start, which creates the key that encrypts credentials.
set -e
node > /tmp/credentials.json <<'JS'
const e = process.env;
const credential = (id, name, type, data) => ({ id, name, type, data });
console.log(JSON.stringify([
  credential('plantonistaHook0', 'Alertmanager token', 'httpHeaderAuth',
    { name: 'Authorization', value: `Bearer ${e.WEBHOOK_TOKEN}` }),
  credential('plantonistaRun00', 'Runner token', 'httpHeaderAuth',
    { name: 'Authorization', value: `Bearer ${e.RUNNER_TOKEN}` }),
  credential('plantonistaDb000', 'Incident database', 'postgres',
    { host: 'db', port: 5432, database: 'plantonista', user: 'postgres', password: e.DB_POSTGRESDB_PASSWORD, ssl: 'disable' }),
  credential('plantonistaMail0', 'Mail', 'smtp',
    { host: 'mail', port: 1025, secure: false, disableStartTls: true, user: '', password: '' }),
]));
JS
n8n import:credentials --input=/tmp/credentials.json
rm /tmp/credentials.json
n8n import:workflow --separate --input=/setup/workflows
# A workflow must be published before another one can call it.
for id in plantonistaFail0 plantonistaAsk00 plantonistaAlert plantonistaAudit; do
  n8n publish:workflow --id="$id"
done
