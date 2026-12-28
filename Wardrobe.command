#!/bin/bash
# Double-click to open the wardrobe browser. Close this Terminal window (or Ctrl-C) to stop it.
# serve.py reuses an already-running wardrobe server, and skips ports other apps are using.
cd "$(dirname "$0")"
exec /usr/bin/env python3 serve.py
