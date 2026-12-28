#!/bin/bash
# Double-click to open the wardrobe browser. Close this Terminal window (or Ctrl-C) to stop it.
# serve.py reuses an already-running wardrobe server, and skips ports other apps are using.
#
# The server runs inside the wardrobe.sb sandbox: it can change files only in the database folder
# (and the user's temp area), and can only talk to localhost. Set WARDROBE_NO_SANDBOX=1 to run without it.
cd "$(dirname "$0")" || exit 1
APP="$(pwd -P)"
DATA="$(cd "${WARDROBE_DATA:-$APP/../database}" 2>/dev/null && pwd -P)" || { echo "database folder not found"; exit 1; }
TMPR="$(cd "${TMPDIR:-/tmp}" && pwd -P)"
case "$TMPR" in /private/var/folders/*) TMPP="$(dirname "$TMPR")" ;; *) TMPP="$TMPR" ;; esac   # covers this user's T/ and C/
export WARDROBE_DATA="$DATA" PYTHONDONTWRITEBYTECODE=1
if [ -z "$WARDROBE_NO_SANDBOX" ] && [ -x /usr/bin/sandbox-exec ]; then
  exec /usr/bin/sandbox-exec -f "$APP/wardrobe.sb" -D DATA="$DATA" -D TMP="$TMPP" /usr/bin/env python3 serve.py "$@"
fi
echo "⚠ running WITHOUT the sandbox"
exec /usr/bin/env python3 serve.py "$@"
