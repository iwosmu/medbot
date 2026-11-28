#!/bin/sh
# Join the tailnet. Needs internet on the Jetson. It prints a link: open it on the laptop and log in.
# --netfilter-mode=off: see README.md ("Why the rules are our own"); medbot-remote-fw adds the rules.
set -eu
sudo tailscale up --netfilter-mode=off --accept-dns=false --accept-routes=false --hostname=cerber-jetson
tailscale status | head -5
