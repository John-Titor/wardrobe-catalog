#!/bin/bash
# Checks that wardrobe.sb does what it says: run from Terminal (not from inside another sandbox).
#   ./test-sandbox.sh
cd "$(dirname "$0")" || exit 1
APP="$(pwd -P)"; DATA="$(cd "${WARDROBE_DATA:-$APP/../database}" && pwd -P)"
TMPR="$(cd "${TMPDIR:-/tmp}" && pwd -P)"; case "$TMPR" in /private/var/folders/*) TMPP="$(dirname "$TMPR")" ;; *) TMPP="$TMPR" ;; esac
exec /usr/bin/sandbox-exec -f "$APP/wardrobe.sb" -D DATA="$DATA" -D TMP="$TMPP" /usr/bin/env PYTHONDONTWRITEBYTECODE=1 python3 - "$DATA" "$APP" <<'PY'
import os, sys, socket, tempfile, shutil, subprocess, urllib.request
D, A = sys.argv[1], sys.argv[2]; bad = 0
def t(label, f, expect):
    global bad
    try: f(); got = "allowed"
    except Exception as e: got = "blocked"
    ok = got == expect; bad += not ok
    print(f"{'✓' if ok else '✗'} {label:34} {got}" + ("" if ok else f"   (expected {expect})"))
def w(p): open(p, "w").close(); os.remove(p)
def lh():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); s.listen(1); socket.create_connection(s.getsockname(), timeout=2).close(); s.close()
t("write in database/",          lambda: w(D + "/.sbtest"), "allowed")
t("temp folder",                 lambda: shutil.rmtree(tempfile.mkdtemp()), "allowed")
t("localhost (browser ↔ server)", lh, "allowed")
t("git in the database repo",    lambda: subprocess.run(["git", "-C", D, "status", "--short"], check=True, capture_output=True), "allowed")
t("read Photos library",         lambda: os.listdir(os.path.expanduser("~/Pictures/Photos Library.photoslibrary/database")), "allowed")
t("write in app/ (the code)",    lambda: w(A + "/.sbtest"), "blocked")
t("write in ~/Documents",        lambda: w(os.path.expanduser("~/Documents/.sbtest")), "blocked")
t("write in ~/Desktop",          lambda: w(os.path.expanduser("~/Desktop/.sbtest")), "blocked")
t("write in ~/Library",          lambda: w(os.path.expanduser("~/Library/.sbtest")), "blocked")
t("internet",                    lambda: urllib.request.urlopen("http://1.1.1.1", timeout=4), "blocked")
print("\nall as expected" if not bad else f"\n{bad} check(s) NOT as expected"); sys.exit(1 if bad else 0)
PY
