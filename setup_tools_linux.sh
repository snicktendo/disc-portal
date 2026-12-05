#!/usr/bin/env bash
# Interactive Setup Wizard (uses whiptail TUI when available, or --unattended for CLI)
# Installs FFmpeg, Redumper, MakeMKV CLI, Python venv, and optional systemd service.
# Does NOT include any firmware flashing tools.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")" && pwd)"
UNATTENDED=0
if [[ "${1:-}" == "--unattended" ]]; then
  UNATTENDED=1
fi

NAS_PATH="/srv/drobo/media"
DRIVE_PATH="/dev/sr0"
INSTALL_FFMPEG=1
INSTALL_REDUMPER=1
INSTALL_MAKEMKV=1
INSTALL_KEYDB=1
INSTALL_SERVICE=0

if [[ $UNATTENDED -eq 0 && -t 0 ]] && command -v whiptail >/dev/null 2>&1; then
  CHOICES=$(whiptail --title "DiscPortal Linux Setup" --checklist \
    "Select components to install (Space to toggle, Enter to confirm):" 17 72 6 \
    "FFMPEG" "FFmpeg (Music CDs -> 320kbps MP3)" ON \
    "REDUMPER" "Redumper (Video Games + Sector Validation)" ON \
    "MAKEMKV" "MakeMKV CLI (4K UHD / Blu-ray / DVD -> MKV)" ON \
    "KEYDB" "Download AACS KeyDB (4K UHD volume keys)" ON \
    "SYSTEMD" "Install & enable systemd background service" OFF \
    3>&1 1>&2 2>&3) || exit 0

  INSTALL_FFMPEG=$([[ "$CHOICES" == *"FFMPEG"* ]] && echo 1 || echo 0)
  INSTALL_REDUMPER=$([[ "$CHOICES" == *"REDUMPER"* ]] && echo 1 || echo 0)
  INSTALL_MAKEMKV=$([[ "$CHOICES" == *"MAKEMKV"* ]] && echo 1 || echo 0)
  INSTALL_KEYDB=$([[ "$CHOICES" == *"KEYDB"* ]] && echo 1 || echo 0)
  INSTALL_SERVICE=$([[ "$CHOICES" == *"SYSTEMD"* ]] && echo 1 || echo 0)

  NAS_PATH=$(whiptail --title "NAS Destination" --inputbox \
    "Enter your NAS/Media mount path:" 9 64 "$NAS_PATH" 3>&1 1>&2 2>&3) || exit 0
  DRIVE_PATH=$(whiptail --title "Optical Drive" --inputbox \
    "Enter your primary optical drive device:" 9 64 "$DRIVE_PATH" 3>&1 1>&2 2>&3) || exit 0
fi

echo "=== DiscPortal Linux Tool Setup ==="
sudo apt-get update -qq
sudo apt-get install -y -qq git python3 python3-venv python3-pip curl unzip jq util-linux

if [[ $INSTALL_FFMPEG -eq 1 ]]; then
  sudo apt-get install -y -qq ffmpeg
  echo "[OK] FFmpeg ready."
fi

if [[ $INSTALL_REDUMPER -eq 1 ]] && ! command -v redumper >/dev/null 2>&1; then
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
fi

if [[ $INSTALL_MAKEMKV -eq 1 ]] && ! command -v makemkvcon >/dev/null 2>&1; then
  sudo apt-get install -y -qq build-essential pkg-config libc6-dev libssl-dev libexpat1-dev libavcodec-dev zlib1g-dev
  DL_HTML=$(curl -sL https://www.makemkv.com/download/)
  OSS_TAR=$(echo "$DL_HTML" | grep -oE 'makemkv-oss-[0-9.]+\.tar\.gz' | head -n1 || echo "makemkv-oss-2.0.0.tar.gz")
  BIN_TAR=$(echo "$DL_HTML" | grep -oE 'makemkv-bin-[0-9.]+\.tar\.gz' | head -n1 || echo "makemkv-bin-2.0.0.tar.gz")
  echo "[*] Building MakeMKV ($OSS_TAR / $BIN_TAR)..."
  mkdir -p /tmp/makemkv_dl && cd /tmp/makemkv_dl
  curl -sLO "https://www.makemkv.com/download/$OSS_TAR"
  curl -sLO "https://www.makemkv.com/download/$BIN_TAR"
  tar xzf "$OSS_TAR" && tar xzf "$BIN_TAR"
  (cd makemkv-oss-* && ./configure --disable-gui && make -j"$(nproc)" && sudo make install)
  (cd makemkv-bin-* && mkdir -p tmp && echo "yes" > tmp/eula_accepted && make && sudo make install)
  sudo ldconfig
  rm -rf /tmp/makemkv_dl
  echo "[OK] Installed MakeMKV CLI to /usr/bin/makemkvcon"
fi

if [[ $INSTALL_KEYDB -eq 1 ]]; then
  echo "[*] Downloading AACS KeyDB (4K UHD volume keys)..."
  mkdir -p "$HOME/.MakeMKV" /tmp/kdb_dl
  curl -sL "http://fvonline-db.bplaced.net/fv_download.php?lang=eng" -o /tmp/kdb_dl/keydb.zip
  unzip -o -q /tmp/kdb_dl/keydb.zip -d /tmp/kdb_dl
  KFILE=$(find /tmp/kdb_dl -iname "keydb.cfg" | head -n1 || true)
  if [[ -n "$KFILE" ]]; then
    install -m 644 "$KFILE" "$HOME/.MakeMKV/KEYDB.cfg"
    install -m 644 "$KFILE" "$HOME/.MakeMKV/keydb.cfg"
    echo "[OK] Installed KEYDB.cfg to $HOME/.MakeMKV/"
  fi
  rm -rf /tmp/kdb_dl
fi

cd "$REPO_ROOT"
python3 -m venv .venv
./.venv/bin/pip install -q -r requirements.txt

cat <<EOF > "$REPO_ROOT/config.json"
{
  "drive_letter": "$DRIVE_PATH",
  "nas_base_path": "$NAS_PATH",
  "staging_dir": "$NAS_PATH/.disc-portal-staging",
  "english_only": true
}
EOF

if [[ $INSTALL_SERVICE -eq 1 ]]; then
  sudo tee /etc/systemd/system/disc-portal.service >/dev/null <<EOF
[Unit]
Description=DiscPortal Optical Media Preservation & Ripping Portal
After=network.target

[Service]
Type=simple
Environment=HOME=$HOME
WorkingDirectory=$REPO_ROOT
ExecStart=$REPO_ROOT/.venv/bin/uvicorn disc_portal.app:app --host 0.0.0.0 --port 8765
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF
  sudo systemctl daemon-reload
  sudo systemctl enable --now disc-portal
  echo "[OK] systemd service enabled and started on port 8765."
fi

echo "Setup complete! Run ./start_portal.sh to launch DiscPortal."
