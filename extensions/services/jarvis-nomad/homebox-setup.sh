#!/usr/bin/env bash
# Connect Jarvis to your Homebox inventory: saves a Homebox API key (typed hidden, never shown).
# Make the key in Homebox (http://127.0.0.1:8470) on your profile page, under API keys.
set -euo pipefail
URL="${HOMEBOX_URL:-http://127.0.0.1:8470}"
FILE="${HOMEBOX_KEY_FILE:-$HOME/ods/data/jarvis-nomad/homebox.key}"

read -rsp "Paste the Homebox API key (hidden): " KEY; echo
KEY="${KEY//[[:space:]]/}"
[[ "$KEY" =~ ^hb_[A-Za-z0-9_-]{20,}$ ]] || { echo "That doesn't look like a Homebox API key (they start with hb_)."; exit 1; }
# The key goes to curl through stdin, so it never shows in the process list.
CODE=$(printf 'header = "Authorization: Bearer %s"\n' "$KEY" | curl -s -m 10 -o /dev/null -w '%{http_code}' -K - "$URL/api/v1/users/self" || true)
[ "$CODE" = 200 ] || { echo "Homebox didn't accept that key (answer: $CODE). Nothing was saved."; exit 1; }
umask 077
printf '%s\n' "$KEY" > "$FILE.new" && mv "$FILE.new" "$FILE"
echo "Done. Ask Jarvis: what's in my inventory?"
