#!/bin/sh
# Remove everything 1-install-on-jetson.sh added.
sudo tailscale down 2>/dev/null || true
sudo tailscale logout 2>/dev/null || true
sudo systemctl disable --now tailscaled 2>/dev/null || true
sudo rm -f /usr/bin/tailscale /usr/sbin/tailscaled /etc/systemd/system/tailscaled.service /etc/default/tailscaled
sudo rm -rf /var/lib/tailscale
sudo systemctl daemon-reload
echo removed
