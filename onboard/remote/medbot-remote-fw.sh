#!/bin/sh
# medbot: let the laptop reach the robot's motion computer through this Jetson, over Tailscale only.
# Tailscale runs here with --netfilter-mode=off (the NetBird VPN on this machine uses the same
# 100.64.0.0/10 range, and Tailscale's own rules would drop it). So the rules are here.
# start: add the rules. stop: remove them. Nothing arrives from the wifi side: only -i tailscale0.
MC=192.168.5.1
ETH=enP8p1s0
op=-A; [ "$1" = stop ] && op=-D
r() { if [ "$op" = -D ]; then iptables "$@" 2>/dev/null || true; else iptables "$@"; fi; }
[ "$op" = -A ] && sh "$0" stop
r -t nat $op PREROUTING -i tailscale0 -p udp --dport 43893 -j DNAT --to-destination $MC:43893
r -t nat $op PREROUTING -i tailscale0 -p tcp --dport 8554 -j DNAT --to-destination $MC:8554
# the watchdog on the motion computer (onboard/medbot_watchdog.py), when it runs
r -t nat $op PREROUTING -i tailscale0 -p udp --dport 43990 -j DNAT --to-destination $MC:43990
r -t nat $op POSTROUTING -o $ETH -s 100.64.0.0/10 -d $MC -j MASQUERADE
if [ "$op" = -A ]; then
  iptables -I FORWARD 1 -i tailscale0 -o $ETH -d $MC -j ACCEPT
  iptables -I FORWARD 2 -i $ETH -o tailscale0 -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT
else
  r -D FORWARD -i tailscale0 -o $ETH -d $MC -j ACCEPT
  r -D FORWARD -i $ETH -o tailscale0 -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT
fi
