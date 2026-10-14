#!/usr/bin/env bash
# Use the existing isolated checkout; no additional Git worktree is needed.
set -euo pipefail
cd /workspace/Felinema-Soft
export UV_CACHE_DIR=/workspace/.cache/uv
export XDG_CACHE_HOME=/workspace/.cache
export npm_config_cache=/workspace/.cache/npm
export PATH="/workspace/.system/bin:$PATH"
if ! command -v ffmpeg >/dev/null || ! command -v ffprobe >/dev/null; then
  printf '%s\n' 'Install system FFmpeg and ffprobe before setup.' >&2
  exit 1
fi
if ! command -v espeak-ng >/dev/null || [[ ! -x /workspace/.system/root/usr/bin/Xvfb ]]; then
  mkdir -p /workspace/.system/apt/lists/partial /workspace/.system/apt/cache/archives/partial /workspace/.system/packages /workspace/.system/root /workspace/.system/bin
  cat > /workspace/.system/apt/sources.list <<'EOF'
deb [signed-by=/usr/share/keyrings/debian-archive-keyring.gpg] https://deb.debian.org/debian trixie main
EOF
  apt_options=(-o Dir::Etc::main=/dev/null -o Dir::Etc::parts=- -o Dir::Etc::sourcelist=/workspace/.system/apt/sources.list -o Dir::Etc::sourceparts=- -o Dir::State::lists=/workspace/.system/apt/lists -o Dir::Cache=/workspace/.system/apt/cache)
  /usr/bin/apt-get "${apt_options[@]}" update
  (
    cd /workspace/.system/packages
    /usr/bin/apt-get "${apt_options[@]}" download espeak-ng libespeak-ng1 espeak-ng-data libpcaudio0 libsonic0 xvfb xserver-common/trixie
    for package in ./*.deb; do dpkg-deb -x "$package" /workspace/.system/root; done
  )
  cat > /workspace/.system/bin/espeak-ng <<'EOF'
#!/bin/sh
export LD_LIBRARY_PATH="/workspace/.system/root/usr/lib/x86_64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export ESPEAK_DATA_PATH=/workspace/.system/root/usr/lib/x86_64-linux-gnu
exec /workspace/.system/root/usr/bin/espeak-ng "$@"
EOF
  chmod +x /workspace/.system/bin/espeak-ng
fi
uv sync --frozen --extra desktop --extra dev --extra vision --extra asr
(
  cd frontend
  npm ci
  npm run build
)
.venv/bin/python -m pytest -q
