#!/bin/sh
# Remove everything this folder added to the Jetson.
sudo systemctl disable --now medbot-guest-wifi.timer 2>/dev/null || true
sudo systemctl disable --now medbot-guest-wifi-watch 2>/dev/null || true
sudo systemctl disable --now medbot-remote-fw 2>/dev/null || true
sudo rm -f /usr/local/sbin/medbot-remote-fw.sh /etc/systemd/system/medbot-remote-fw.service
sudo rm -f /usr/local/sbin/medbot-guest-wifi.sh /etc/default/medbot-guest-wifi /etc/systemd/system/medbot-guest-wifi.service /etc/systemd/system/medbot-guest-wifi.timer /etc/systemd/system/medbot-guest-wifi-watch.service
sudo tailscale down 2>/dev/null || true
sudo tailscale logout 2>/dev/null || true
sudo systemctl disable --now tailscaled 2>/dev/null || true
sudo rm -f /usr/bin/tailscale /usr/sbin/tailscaled /etc/systemd/system/tailscaled.service /etc/default/tailscaled
sudo rm -rf /var/lib/tailscale
sudo systemctl daemon-reload
echo "removed. The guest wifi profile stays: sudo nmcli con delete <its name>"
