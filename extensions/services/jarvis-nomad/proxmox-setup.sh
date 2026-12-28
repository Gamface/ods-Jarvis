#!/usr/bin/env bash
# Connect Jarvis to Proxmox with his own limited user: he can look, and start, shut down or restart machines.
#
# First, in Proxmox (click your server's name, then Shell), run these four lines:
#   pveum role add JarvisPower --privs "VM.Audit VM.PowerMgmt Datastore.Audit Sys.Audit"
#   pveum user add jarvis@pve --comment "Jarvis, limited"
#   pveum acl modify / --users jarvis@pve --roles JarvisPower
#   pveum user token add jarvis@pve jarvis --privsep 0
# The last one shows a "value" once. Paste that here. To cut Jarvis off: pveum user delete jarvis@pve
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
read -rsp "Paste the token value from Proxmox, then press Enter (hidden): " TEXT || true
while IFS= read -rs -t 0.3 MORE; do TEXT+=" $MORE"; done     # the whole table may be pasted
echo
TEXT="${TEXT//$'\e[200~'/}"
KEY=$(grep -oiE '\b[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}\b' <<<"$TEXT" | head -1 || true)
if [ -z "${TEXT//[[:space:]]/}" ]; then
  echo "Nothing was pasted. In this terminal, paste with Ctrl+Shift+V or right-click."; exit 1
elif [ -z "$KEY" ]; then
  echo "No token value in that (${#TEXT} characters). It's 36 characters, like 1a2b3c4d-1a2b-1a2b-1a2b-1a2b3c4d5e6f,"
  echo "in the \"value\" row that the 'pveum user token add' line prints."; exit 1
fi
printf '%s' "$KEY" | "$HOME/ods/data/jarvis-nomad/venv/bin/python" -c '
import sys, proxmox
try:
    proxmox.setup(sys.stdin.read())
except Exception as e:
    sys.exit(f"Not connected: {e}")
print("Done. Ask Jarvis: what is running on Proxmox?")'
