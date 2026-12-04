#!/usr/bin/env bash
# Downloads and installs the required ripping & media tools for DiscPortal on Debian/Ubuntu Linux
# (FFmpeg, Redumper, and MakeMKV CLI). Does NOT include any firmware flashing tools.
set -euo pipefail

echo "=== DiscPortal Linux Tool Setup ==="

# 1. System packages & FFmpeg
sudo apt-get update -qq
sudo apt-get install -y -qq \
  git python3 python3-venv python3-pip ffmpeg curl unzip jq util-linux \
  build-essential pkg-config libc6-dev libssl-dev libexpat1-dev libavcodec-dev zlib1g-dev

# 2. Redumper (latest Linux x64 release from superg/redumper)
if ! command -v redumper >/dev/null 2>&1; then
  RED_URL=$(curl -sL https://api.github.com/repos/superg/redumper/releases/latest \
    | jq -r '.assets[] | select(.name | test("linux.*(x64|x86_64|amd64)")) | .browser_download_url' \
    | head -n1)
  echo "[*] Downloading Redumper: $RED_URL"
  mkdir -p /tmp/redumper_dl
  curl -sL "$RED_URL" -o /tmp/redumper_dl/redumper.zip
  unzip -q /tmp/redumper_dl/redumper.zip -d /tmp/redumper_dl
  BIN=$(find /tmp/redumper_dl -name redumper -type f | head -n1)
  sudo install -m 755 "$BIN" /usr/local/bin/redumper
  rm -rf /tmp/redumper_dl
  echo "[OK] Installed Redumper to /usr/local/bin/redumper"
else
  echo "[OK] Redumper is already installed."
fi

# 3. MakeMKV CLI (makemkvcon)
if ! command -v makemkvcon >/dev/null 2>&1; then
  DL_HTML=$(curl -sL https://www.makemkv.com/download/)
  OSS_TAR=$(echo "$DL_HTML" | grep -oE 'makemkv-oss-[0-9.]+\.tar\.gz' | head -n1 || echo "makemkv-oss-2.0.0.tar.gz")
  BIN_TAR=$(echo "$DL_HTML" | grep -oE 'makemkv-bin-[0-9.]+\.tar\.gz' | head -n1 || echo "makemkv-bin-2.0.0.tar.gz")
  echo "[*] Building MakeMKV ($OSS_TAR / $BIN_TAR)..."
  mkdir -p /tmp/makemkv_dl && cd /tmp/makemkv_dl
  curl -sLO "https://www.makemkv.com/download/$OSS_TAR"
  curl -sLO "https://www.makemkv.com/download/$BIN_TAR"
  tar xzf "$OSS_TAR"
  tar xzf "$BIN_TAR"
  (cd makemkv-oss-* && ./configure --disable-gui && make -j"$(nproc)" && sudo make install)
  (cd makemkv-bin-* && mkdir -p tmp && echo "yes" > tmp/eula_accepted && make && sudo make install)
  sudo ldconfig
  rm -rf /tmp/makemkv_dl
  echo "[OK] Installed MakeMKV CLI to /usr/bin/makemkvcon"
else
  echo "[OK] MakeMKV CLI is already installed."
fi

echo "Setup complete! Run ./start_portal.sh to launch DiscPortal."
