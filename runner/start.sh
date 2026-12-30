#!/bin/sh
set -e
[ -f /keys/id_ed25519 ] || ssh-keygen -q -t ed25519 -N '' -C plantonista -f /keys/id_ed25519
cp /keys/id_ed25519.pub /public/authorized_keys
exec python3 /runner/server.py
