#!/bin/sh
# Install Tailscale on the robot's Jetson from the tarball beside this script. Needs no internet.
# It adds: /usr/bin/tailscale, /usr/sbin/tailscaled, /etc/systemd/system/tailscaled.service,
# /etc/default/tailscaled, and the state in /var/lib/tailscale. It touches nothing else.
set -eu
T=tailscale_1.104.7_arm64
cd "$(dirname "$0")"
echo "d6bed2720310b328b861f943d7b4016c5358a9bad60575eb51e8143b79068484  $T.tgz" | sha256sum -c -
tar -xzf "$T.tgz"
sudo install -m 755 "$T/tailscale" /usr/bin/tailscale
sudo install -m 755 "$T/tailscaled" /usr/sbin/tailscaled
sudo install -m 644 "$T/systemd/tailscaled.service" /etc/systemd/system/tailscaled.service
[ -f /etc/default/tailscaled ] || sudo install -m 644 "$T/systemd/tailscaled.defaults" /etc/default/tailscaled
sudo systemctl daemon-reload
sudo systemctl enable --now tailscaled
tailscale version | head -1
echo "installed. Next, with internet on the Jetson: sh 2-join.sh"
