#!/usr/bin/env bash
# Installs and runs the SYNTHETIC demo of the Atlas Core (Python 3.11+). Not the Mac app: the model is a scripted stand-in.
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
venv="${ATLAS_DEMO_VENV:-$here/.demo-venv}"
python3 -m venv "$venv"
"$venv/bin/pip" install --quiet --upgrade pip
"$venv/bin/pip" install --quiet "$here/kit[secure]" "$here/core" pytest pyyaml jsonschema openapi-spec-validator
"$venv/bin/python" "$here/core/tools/demo_ask.py"
