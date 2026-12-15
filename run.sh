#!/usr/bin/env bash
# One command to run the assistant locally.
set -euo pipefail
cd "$(dirname "$0")"
exec python3 -m app.server --port "${PORT:-8000}"
