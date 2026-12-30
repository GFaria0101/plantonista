#!/bin/sh
# The host key lives in a volume: a recreated container is still the same server.
set -e
key=/etc/ssh/identity/ssh_host_ed25519_key
[ -f "$key" ] || ssh-keygen -q -t ed25519 -N '' -f "$key"
exec /usr/sbin/sshd -D -e
