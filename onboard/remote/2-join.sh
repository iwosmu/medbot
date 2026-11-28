#!/bin/sh
# Join the tailnet and offer the robot's inner network (192.168.5.0/24: the motion computer's
# controller on UDP 43893 and its camera on TCP 8554) to the laptop. Needs internet on the Jetson.
# It prints a link: open it on the laptop and log in. Then approve the route 192.168.5.0/24 for
# this machine in the Tailscale admin page (Machines, this machine, Edit route settings).
set -eu
sudo tailscale up --advertise-routes=192.168.5.0/24 --accept-dns=false --accept-routes=false --hostname=cerber-jetson
tailscale status | head -5
