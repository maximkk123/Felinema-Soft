#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
if [[ ! -x .venv/bin/python ]]; then
  printf '%s\n' 'Сначала выполните uv sync --frozen --extra desktop и сборку frontend (README_DESKTOP.md).' >&2
  exit 1
fi
export QT_API=pyside6
exec .venv/bin/python -m desktop.app "$@"
