#!/usr/bin/env bash
# Packages the add-on into dist/language-skill-up-sync.ankiaddon (a plain ZIP
# with __init__.py at its root — Anki's .ankiaddon format). No toolchain.
# CI (`.github/workflows/ci.yml`) builds this on every PR/push and publishes
# the package as a GitHub Release tagged anki-addon-v<human_version> on pushes
# to main. The app repository serves its own copy from public/downloads/ —
# refresh that from the release asset when bumping manifest.json.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p dist
out="dist/language-skill-up-sync.ankiaddon"
rm -f "$out"
zip -q -r "$out" __init__.py sync.py dialog.py config.json manifest.json README.md \
  -x "__pycache__/*" "tests/*" "tools/*" "dist/*" "*.pyc"
echo "built $out"
unzip -l "$out"
