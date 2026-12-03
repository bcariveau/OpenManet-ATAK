#!/usr/bin/env bash
# Installs the HaLow PTT node on Raspberry Pi OS (Bookworm or later). Run with sudo.
set -euo pipefail
cd "$(dirname "$0")"
apt-get install -y python3 libopus0 python3-alsaaudio python3-evdev python3-gpiozero alsa-utils
id halowptt >/dev/null 2>&1 || useradd --system --home /opt/halowptt --shell /usr/sbin/nologin halowptt
install -d -o halowptt /opt/halowptt /etc/halowptt
cp -r halowptt_node /opt/halowptt/
[ -f /etc/halowptt/node.toml ] || install -m 640 -g halowptt node.example.toml /etc/halowptt/node.toml
install -m 644 halowptt-node.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now halowptt-node
echo "Installed. Edit /etc/halowptt/node.toml, then: sudo systemctl restart halowptt-node"
echo "Logs: journalctl -u halowptt-node -f"
