#!/bin/sh
# medbot: on the robot's motion computer, only this computer and the Jetson reach the vendor's
# controller (UDP 43893), the camera (TCP 8554) and the watchdog (UDP 43990).
#
# The same rules were typed by hand on Cerber on 2026-11-29 and are gone after a reboot
# (onboard/README.md, "Close port 43893"). This script adds them again;
# medbot-robot-fw.service runs it at boot.
#
#   sudo sh medbot-robot-fw.sh start     add the rules (its own old ones go first)
#   sudo sh medbot-robot-fw.sh stop      remove them: the three ports are open again
#   sudo sh medbot-robot-fw.sh status    print them with their packet counts; exit 3 if they are not all there
#
# Settings, in /etc/default/medbot-robot-fw (read if it is there) or in the environment:
#   JETSON=192.168.5.100   the Jetson's inner address: the vendor's software, and medbot over Tailscale
#   ALLOW=""               more IPv4 senders, with spaces between: e.g. the laptop's address on the robot's wifi
#   IPV6=lo                lo: over IPv6 only loopback reaches the three ports. off: no IPv6 rules.
#
# The rules are in a chain of their own, MEDBOT_ROBOT, with one jump per port at the top of INPUT.
# So stop removes what start added, whatever the settings were then, and nothing else. Rules typed
# by hand stay where they are; remove those once this runs (the same lines with -D).
#
# A wrong setting adds nothing: the script checks every address first. A rule that fails while the
# chain is built takes the whole chain away again, so a half set never drops the Jetson.
#
# IPv6: it is not recorded whether ip6tables rules were typed on Cerber, nor whether the three
# ports listen on [::] (`ss -ulnp | grep 43893`, `ss -tlnp | grep 8554`). If they do and there is
# no IPv6 rule, a sender on the robot's wifi reaches them at the robot's link-local address, around
# the IPv4 rules. IPV6=lo closes that. The service runs before the network is up, so the script
# does not ask whether IPv6 is on: it adds the rules, and only if that fails does it look.
#
# Install, on the motion computer, a person at the pad and the robot on the stand:
#   sudo install -m 755 medbot-robot-fw.sh /usr/local/sbin/
#   sudo sh /usr/local/sbin/medbot-robot-fw.sh start
#   check: the pad drives and stops the robot; medbot through the watchdog drives and stops it and
#   shows the camera; `sudo sh /usr/local/sbin/medbot-robot-fw.sh status` shows packets counted.
#   Only then, for every boot:
#   sudo install -m 644 medbot-robot-fw.service /etc/systemd/system/
#   sudo systemctl daemon-reload && sudo systemctl enable medbot-robot-fw
# Remove:
#   sudo systemctl disable --now medbot-robot-fw
#   sudo rm /etc/systemd/system/medbot-robot-fw.service /usr/local/sbin/medbot-robot-fw.sh
#
# NOT tried on the robot. Tried in Linux containers (scripts/test-robot-fw.sh).

set -u

# shellcheck source=/dev/null
[ -r /etc/default/medbot-robot-fw ] && . /etc/default/medbot-robot-fw
JETSON=${JETSON:-192.168.5.100}
ALLOW=${ALLOW:-}
IPV6=${IPV6:-lo}

CHAIN=MEDBOT_ROBOT
PORTS="udp:43893 tcp:8554 udp:43990"

say() { echo "medbot-robot-fw: $*" >&2; }

# An IPv4 address, or a network as A.B.C.D/NN. Nothing else goes to iptables.
ipv4() {
  case "$1" in
    *[!0-9./]* | "" | .* | *. | *..* | */*/* | /*) return 1 ;;
  esac
  addr=${1%%/*}
  case "$1" in
    */*) bits=${1##*/}; case "$bits" in "" | *[!0-9]*) return 1 ;; esac; [ "$bits" -le 32 ] || return 1 ;;
  esac
  old=$IFS; IFS=.
  # shellcheck disable=SC2086  # split on the dots
  set -- $addr
  IFS=$old
  [ $# -eq 4 ] || return 1
  for part in "$@"; do
    case "$part" in "" | ????*) return 1 ;; esac
    [ "$part" -le 255 ] || return 1
  done
}

# Take out this script's jumps and its chain, for one of iptables and ip6tables. Quiet when there is nothing.
remove() {
  for pp in $PORTS; do
    while "$1" -w -C INPUT -p "${pp%%:*}" --dport "${pp##*:}" -j "$CHAIN" 2>/dev/null; do
      "$1" -w -D INPUT -p "${pp%%:*}" --dport "${pp##*:}" -j "$CHAIN" || break
    done
  done
  "$1" -w -F "$CHAIN" 2>/dev/null || true
  "$1" -w -X "$CHAIN" 2>/dev/null || true
}

# Build the whole chain first, the DROP last, and only then send the three ports through it.
# $1: iptables or ip6tables. The rest: the senders to let in besides loopback.
add() {
  ipt=$1; shift
  "$ipt" -w -N "$CHAIN" || return 1
  "$ipt" -w -A "$CHAIN" -i lo -j RETURN || return 1
  for sender in "$@"; do
    "$ipt" -w -A "$CHAIN" -s "$sender" -j RETURN || return 1
  done
  "$ipt" -w -A "$CHAIN" -j DROP || return 1
  for pp in $PORTS; do
    "$ipt" -w -I INPUT 1 -p "${pp%%:*}" --dport "${pp##*:}" -j "$CHAIN" || return 1
  done
}

# Is every jump of this script in INPUT? $1: iptables or ip6tables.
there() {
  for pp in $PORTS; do
    "$1" -w -C INPUT -p "${pp%%:*}" --dport "${pp##*:}" -j "$CHAIN" 2>/dev/null || return 1
  done
}

ipv6_on() { [ -e /proc/net/if_inet6 ]; }

case "${1:-}" in
  start)
    case "$IPV6" in lo | off) ;; *) say "IPV6 is '$IPV6': it must be lo or off. Nothing changed."; exit 1 ;; esac
    for sender in $JETSON $ALLOW; do
      if ! ipv4 "$sender"; then
        say "'$sender' is not an IPv4 address or network. Nothing changed."
        exit 1
      fi
    done
    remove iptables
    # shellcheck disable=SC2086  # one word per sender
    if ! add iptables $JETSON $ALLOW; then
      remove iptables
      say "a rule failed: all of this script's IPv4 rules are out again. The three ports are OPEN."
      exit 1
    fi
    remove ip6tables 2>/dev/null
    if [ "$IPV6" = lo ] && ! why=$(add ip6tables 2>&1); then
      remove ip6tables 2>/dev/null
      if ipv6_on; then
        say "an IPv6 rule failed: the IPv4 rules are in, the IPv6 ones are not. Over IPv6 the three ports are OPEN."
        say "$why"
        exit 1
      fi
      say "no IPv6 rules: ip6tables failed and IPv6 is off in the kernel now. If IPv6 comes up later, start again."
    fi
    ;;
  stop)
    remove iptables
    remove ip6tables 2>/dev/null
    exit 0
    ;;
  status)
    code=0
    if there iptables; then
      iptables -w -L "$CHAIN" -n -v
    else
      echo "IPv4: the rules are NOT all there. The three ports may be open."; code=3
    fi
    if [ "$IPV6" = lo ]; then
      if there ip6tables; then
        ip6tables -w -L "$CHAIN" -n -v
      elif ipv6_on; then
        echo "IPv6: the rules are NOT all there. Over IPv6 the three ports may be open."; code=3
      else
        echo "IPv6: no rules, and IPv6 is off in the kernel."
      fi
    fi
    exit $code
    ;;
  *)
    sed -n '2,11p' "$0" | sed 's/^# \{0,1\}//'
    exit 1
    ;;
esac
