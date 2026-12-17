#!/bin/bash
set -eu
cd "$(dirname "$0")/.."
export TZ=Asia/Tokyo
case "${1:-}" in
 collect) .venv/bin/python -m src.weekly run --personal-pilot ;;
 send) echo "v1.1.3 pilot: automatic LINE push disabled until live validation and approval." ;;
 *) exit 2 ;;
esac
