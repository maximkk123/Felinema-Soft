#!/usr/bin/env bash
# Native cloud GUI; this cannot open a window on the user's physical computer.
set -euo pipefail
cd /workspace/Felinema-Soft
export PATH="/workspace/.system/bin:$PATH"
export XDG_CACHE_HOME=/workspace/.cache
export XDG_CONFIG_HOME=/workspace/.config
export FELINEMA_DATA="${FELINEMA_DATA:-/workspace/.felinema-data}"
export QT_API=pyside6
mkdir -p "$XDG_CACHE_HOME" "$XDG_CONFIG_HOME" "$FELINEMA_DATA"
if [[ -z "${DISPLAY:-}" ]]; then
  export DISPLAY=:99
  if ! xdpyinfo -display "$DISPLAY" >/dev/null 2>&1; then
    /workspace/.system/root/usr/bin/Xvfb "$DISPLAY" -screen 0 1440x1000x24 -nolisten tcp > /tmp/felinema-xvfb.log 2>&1 &
    for attempt in {1..50}; do
      if xdpyinfo -display "$DISPLAY" >/dev/null 2>&1; then break; fi
      sleep 0.1
    done
    xdpyinfo -display "$DISPLAY" >/dev/null
  fi
fi
exec .venv/bin/python -m desktop.app "$@"
