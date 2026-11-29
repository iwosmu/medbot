#!/bin/sh
# medbot: let the laptop reach the robot's motion computer through this Jetson, over Tailscale only.
# Tailscale runs here with --netfilter-mode=off (the NetBird VPN on this machine uses the same
# 100.64.0.0/10 range, and Tailscale's own rules would drop it). So the rules are here.
# start: add the rules. stop: remove them, and the older, wider rules of earlier versions too.
# Nothing arrives from the wifi side: only -i tailscale0, and only from LAPTOP.
#
# Forwarded: the camera (TCP 8554) and the watchdog (UDP 43990), from LAPTOP only.
# Not forwarded: the controller's own port, UDP 43893. Commands go through the watchdog, which
# checks the relay key (onboard/README.md, "Who may send"); the vendor's frames carry no key.
#
# Set LAPTOP to the laptop's Tailscale address (`tailscale ip -4` on the laptop), here or in the
# environment (the .service: Environment=LAPTOP=...). The default is the laptop of 2026-11-29.
LAPTOP=${LAPTOP:-100.125.1.83}
MC=192.168.5.1
ETH=enP8p1s0

add() { iptables "$@"; }
# Remove every copy of a rule; a rule that is not there is no error.
del() { while iptables "$@" 2>/dev/null; do :; done; }

rules() {  # $1: -A to add (FORWARD: -I), -D to remove
  a=$1
  if [ "$a" = -A ]; then do=add; else do=del; fi
  $do -t nat "$a" PREROUTING -i tailscale0 -s "$LAPTOP" -p tcp --dport 8554 -j DNAT --to-destination $MC:8554
  # the watchdog on the motion computer (onboard/medbot_watchdog.py)
  $do -t nat "$a" PREROUTING -i tailscale0 -s "$LAPTOP" -p udp --dport 43990 -j DNAT --to-destination $MC:43990
  $do -t nat "$a" POSTROUTING -o $ETH -s "$LAPTOP" -d $MC -j MASQUERADE
  if [ "$a" = -A ]; then
    add -I FORWARD 1 -i tailscale0 -o $ETH -s "$LAPTOP" -d $MC -j ACCEPT
    add -I FORWARD 2 -i $ETH -o tailscale0 -d "$LAPTOP" -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT
  else
    del -D FORWARD -i tailscale0 -o $ETH -s "$LAPTOP" -d $MC -j ACCEPT
    del -D FORWARD -i $ETH -o tailscale0 -d "$LAPTOP" -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT
  fi
}

old_rules_away() {  # the versions before 2026-11-29: every tailnet host, and the controller's port
  del -t nat -D PREROUTING -i tailscale0 -p udp --dport 43893 -j DNAT --to-destination $MC:43893
  del -t nat -D PREROUTING -i tailscale0 -p tcp --dport 8554 -j DNAT --to-destination $MC:8554
  del -t nat -D PREROUTING -i tailscale0 -p udp --dport 43990 -j DNAT --to-destination $MC:43990
  del -t nat -D POSTROUTING -o $ETH -s 100.64.0.0/10 -d $MC -j MASQUERADE
  del -D FORWARD -i tailscale0 -o $ETH -d $MC -j ACCEPT
  del -D FORWARD -i $ETH -o tailscale0 -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT
}

case "$1" in
  stop) rules -D; old_rules_away ;;
  start|"") rules -D; old_rules_away; rules -A ;;
  *) echo "usage: $0 [start|stop]   (LAPTOP=$LAPTOP)" >&2; exit 2 ;;
esac
