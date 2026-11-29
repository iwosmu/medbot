#!/usr/bin/env bash
# Try the robot's two firewall scripts on a real Linux kernel, in containers. Needs Docker.
# Nothing here reaches the robot.
#
#   scripts/test-robot-fw.sh
#
# Containers stand for the machines, with Cerber's own addresses and interface names:
#   mc        192.168.5.1                    the motion computer: something listens on UDP 43893,
#                                            TCP 8554 and UDP 43990; onboard/medbot-robot-fw.sh runs here
#   jetson    192.168.5.100 (enP8p1s0)       onboard/remote/medbot-remote-fw.sh runs here; its
#             100.64.77.2   (tailscale0)     "tailscale0" is a plain network with tailnet addresses
#   stranger  192.168.5.77                   any other sender that reaches the motion computer
#   laptop    100.64.77.10                   medbot's laptop on the tailnet
#   other     100.64.77.20                   another machine of the tailnet
#
# A probe sends one datagram (or opens one connection) and waits 1 s for the listener's answer,
# which names the sender's address as the listener saw it. Each line below is one check.
# The scripts run under Ubuntu 20.04's sh (dash) and its iptables, as on the motion computer.
# It ends with "all N checks passed", or with the failed ones and exit 1.
#
# What this does not show: the vendor's pad, the vendor's own software, systemd at boot.
# The Jetson's script was put on Cerber by hand on 2026-11-29; here it runs unchanged, with LAPTOP set.

set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
IMAGE=medbot-fw-test
P=medbot-fwt
WORK="$(mktemp -d)"
passed=0
failed=()

cleanup() {
  docker rm -f $P-mc $P-jetson $P-stranger $P-laptop $P-other >/dev/null 2>&1 || true
  docker network rm $P-inner $P-ts >/dev/null 2>&1 || true
  rm -rf "$WORK"
}
trap cleanup EXIT
cleanup; mkdir -p "$WORK"

cat > "$WORK/fwprobe.py" <<'EOF'
import socket, sys, threading, time

PORTS = (("udp", 43893), ("tcp", 8554), ("udp", 43990))

def sock(family, kind, port):
    s = socket.socket(family, kind)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    if family == socket.AF_INET6:
        s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
    s.bind(("::" if family == socket.AF_INET6 else "0.0.0.0", port))
    return s

def udp(s):
    while True:
        _, peer = s.recvfrom(100)
        s.sendto(("pong " + peer[0]).encode(), peer)

def tcp(s):
    s.listen(8)
    while True:
        c, peer = s.accept()
        c.sendall(("pong " + peer[0]).encode())
        c.close()

def serve():
    for proto, port in PORTS:
        for family in (socket.AF_INET, socket.AF_INET6):
            kind = socket.SOCK_DGRAM if proto == "udp" else socket.SOCK_STREAM
            threading.Thread(target=udp if proto == "udp" else tcp, args=(sock(family, kind, port),), daemon=True).start()
    while True:
        time.sleep(3600)

def probe(host, proto, port):
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    try:
        if proto == "udp":
            s = socket.socket(family, socket.SOCK_DGRAM)
            s.settimeout(1.0)
            s.sendto(b"ping", (host, port))
            data, _ = s.recvfrom(100)
        else:
            s = socket.socket(family, socket.SOCK_STREAM)
            s.settimeout(1.0)
            s.connect((host, port))
            data = s.recv(100)
        print(data.decode())
    except OSError:
        print("nothing")

if sys.argv[1] == "serve":
    serve()
else:
    probe(sys.argv[2], sys.argv[3], int(sys.argv[4]))
EOF

echo "Building the test image (Ubuntu 20.04, iptables, python3) ..."
docker build -q -t $IMAGE - >/dev/null <<'EOF'
FROM ubuntu:20.04
RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends iptables iproute2 python3-minimal >/dev/null && rm -rf /var/lib/apt/lists/*
EOF

docker network create --subnet 192.168.5.0/24 --gateway 192.168.5.254 --ipv6 --subnet fd00:5::/64 --gateway fd00:5::fe $P-inner >/dev/null
docker network create --subnet 100.64.77.0/24 --gateway 100.64.77.254 $P-ts >/dev/null
box() { # name, network, address, more docker options
  local name=$1 net=$2 ip=$3; shift 3
  docker run -d --name "$P-$name" --hostname "$name" --network "$net" --ip "$ip" --cap-add NET_ADMIN "$@" $IMAGE sleep infinity >/dev/null
  docker exec "$P-$name" mkdir -p /t
  docker cp -q "$WORK/fwprobe.py" "$P-$name:/t/fwprobe.py"
}
box mc $P-inner 192.168.5.1 --ip6 fd00:5::1
box stranger $P-inner 192.168.5.77 --ip6 fd00:5::77
box jetson $P-inner 192.168.5.100 --sysctl net.ipv4.ip_forward=1
box laptop $P-ts 100.64.77.10
box other $P-ts 100.64.77.20
docker network connect --ip 100.64.77.2 $P-ts $P-jetson
docker cp -q "$HERE/onboard/medbot-robot-fw.sh" $P-mc:/t/medbot-robot-fw.sh
docker cp -q "$HERE/onboard/remote/medbot-remote-fw.sh" $P-jetson:/t/medbot-remote-fw.sh
docker exec -d $P-mc python3 /t/fwprobe.py serve
# The Jetson's interfaces get Cerber's names, so the script runs with its own defaults.
docker exec $P-jetson sh -c '
  rename() { dev=$(ip -o -4 addr show | awk -v a="$1" "index(\$4, a\"/\") == 1 {print \$2}"); ip link set "$dev" down; ip link set "$dev" name "$2"; ip link set "$2" up; }
  rename 192.168.5.100 enP8p1s0; rename 100.64.77.2 tailscale0
  iptables -P FORWARD DROP'   # as Docker leaves it on the real Jetson
sleep 1

# robot_fw [NAME=VALUE ...] start|stop|status: the script on the motion computer, with these settings
robot_fw() { local env=(); while [ $# -gt 1 ]; do env+=(-e "$1"); shift; done; docker exec ${env[@]+"${env[@]}"} $P-mc sh /t/medbot-robot-fw.sh "$1"; }
remote_fw() { local env=(); while [ $# -gt 1 ]; do env+=(-e "$1"); shift; done; docker exec ${env[@]+"${env[@]}"} $P-jetson sh /t/medbot-remote-fw.sh "$1"; }
# Every policy, chain and rule of one machine. (Not iptables-save: it lists a table only once something touched it.)
rules() { docker exec "$P-$1" sh -c 'iptables -S; iptables -t nat -S; ip6tables -S'; }

check() { # description, then a command that must succeed
  local what=$1; shift
  if "$@" >"$WORK/out" 2>&1; then passed=$((passed + 1)); echo "  ok    $what"; else failed+=("$what"); echo "  FAIL  $what"; sed 's/^/        /' "$WORK/out"; fi
}
sees() { # from, host, proto, port, the answer's start ("pong 192.168.5.100", "pong", "nothing")
  local got; got=$(docker exec "$P-$1" python3 /t/fwprobe.py probe "$2" "$3" "$4")
  case "$got" in "$5"*) return 0 ;; *) echo "    $1 -> $2 $3 $4: got '$got', wanted '$5'" >&2; return 1 ;; esac
}
all_three() { # from, host, the answer's start
  sees "$1" "$2" udp 43893 "$3" && sees "$1" "$2" tcp 8554 "$3" && sees "$1" "$2" udp 43990 "$3"
}
same() { [ "$1" = "$2" ] || { diff <(echo "$1") <(echo "$2"); return 1; }; }
refuses() { ! "$@"; }

echo
echo "The motion computer: onboard/medbot-robot-fw.sh"
check "before: the Jetson reaches the three ports" all_three jetson 192.168.5.1 "pong 192.168.5.100"
check "before: a stranger reaches the three ports" all_three stranger 192.168.5.1 "pong 192.168.5.77"
check "before: a stranger reaches them over IPv6 too" all_three stranger fd00:5::1 "pong fd00:5::77"
docker exec $P-mc iptables -I INPUT 1 -p udp --dport 43990 -i lo -j ACCEPT   # a rule typed by hand: it must stay
mc_before=$(rules mc)

check "start" robot_fw start
check "started: the Jetson reaches the three ports" all_three jetson 192.168.5.1 "pong 192.168.5.100"
check "started: a stranger reaches none" all_three stranger 192.168.5.1 nothing
check "started: a stranger reaches none over IPv6" all_three stranger fd00:5::1 nothing
check "started: loopback reaches the three ports" all_three mc 127.0.0.1 "pong 127.0.0.1"
check "started: IPv6 loopback reaches the three ports" all_three mc ::1 "pong ::1"
check "started: status says yes" robot_fw status
mc_started=$(rules mc)
check "start again: the same rules, none twice" robot_fw start
check "start again: the same rules, none twice (compared)" same "$mc_started" "$(rules mc)"

check "ALLOW names the stranger: start" robot_fw ALLOW=192.168.5.77 start
check "ALLOW names the stranger: it reaches the three ports" all_three stranger 192.168.5.1 "pong 192.168.5.77"
check "start without ALLOW" robot_fw start
check "without ALLOW the stranger reaches none again" all_three stranger 192.168.5.1 nothing

check "a wrong address in ALLOW is refused" refuses robot_fw ALLOW=192.168.5.300 start
check "a command in JETSON is refused" refuses robot_fw "JETSON=192.168.5.100;reboot" start
check "a wrong IPV6 value is refused" refuses robot_fw IPV6=yes start
check "after the three refusals: the rules are as they were" same "$mc_started" "$(rules mc)"

check "IPV6=off: start" robot_fw IPV6=off start
check "IPV6=off: a stranger reaches the ports over IPv6" all_three stranger fd00:5::1 "pong fd00:5::77"
check "IPV6=off: a stranger still reaches none over IPv4" all_three stranger 192.168.5.1 nothing

# ip6tables that fails, with IPv6 on: start must say so, and the IPv4 rules must be in all the same.
docker exec $P-mc sh -c 'mkdir -p /t/broken && printf "#!/bin/sh\nexit 1\n" > /t/broken/ip6tables && chmod +x /t/broken/ip6tables'
check "ip6tables fails: start says so" refuses robot_fw PATH=/t/broken:/usr/sbin:/usr/bin:/sbin:/bin start
check "ip6tables fails: a stranger still reaches none over IPv4" all_three stranger 192.168.5.1 nothing
check "start, with ip6tables whole again" robot_fw start
check "then the rules are those of a clean start" same "$mc_started" "$(rules mc)"

check "stop" robot_fw stop
check "stop again" robot_fw stop
check "stopped: every rule is as before the first start (the hand-typed one stayed)" same "$mc_before" "$(rules mc)"
check "stopped: status says no" refuses robot_fw status
check "stopped: a stranger reaches the three ports again" all_three stranger 192.168.5.1 "pong 192.168.5.77"

echo
echo "The Jetson: onboard/remote/medbot-remote-fw.sh, with LAPTOP=100.64.77.10 (the motion computer's rules are on)"
robot_fw start
j_before=$(rules jetson)
check "before: the laptop reaches nothing through the Jetson" all_three laptop 100.64.77.2 nothing
check "start" remote_fw LAPTOP=100.64.77.10 start
check "the laptop reaches the camera, and the motion computer sees the Jetson" sees laptop 100.64.77.2 tcp 8554 "pong 192.168.5.100"
check "the laptop reaches the watchdog, and the motion computer sees the Jetson" sees laptop 100.64.77.2 udp 43990 "pong 192.168.5.100"
check "the laptop does not reach the controller's port" sees laptop 100.64.77.2 udp 43893 nothing
check "another tailnet machine reaches none" all_three other 100.64.77.2 nothing
j_started=$(rules jetson)
check "start again" remote_fw LAPTOP=100.64.77.10 start
check "start again: the same rules, none twice" same "$j_started" "$(rules jetson)"
check "stop" remote_fw LAPTOP=100.64.77.10 stop
check "stop again" remote_fw LAPTOP=100.64.77.10 stop
check "stopped: every rule is as before the first start" same "$j_before" "$(rules jetson)"
check "stopped: the laptop reaches nothing" all_three laptop 100.64.77.2 nothing

# The rules of this script as it was before 2026-11-29: the whole tailnet, and the controller's port.
docker exec $P-jetson sh -c '
  MC=192.168.5.1; ETH=enP8p1s0
  iptables -t nat -A PREROUTING -i tailscale0 -p udp --dport 43893 -j DNAT --to-destination $MC:43893
  iptables -t nat -A PREROUTING -i tailscale0 -p tcp --dport 8554 -j DNAT --to-destination $MC:8554
  iptables -t nat -A PREROUTING -i tailscale0 -p udp --dport 43990 -j DNAT --to-destination $MC:43990
  iptables -t nat -A POSTROUTING -o $ETH -s 100.64.0.0/10 -d $MC -j MASQUERADE
  iptables -I FORWARD 1 -i tailscale0 -o $ETH -d $MC -j ACCEPT
  iptables -I FORWARD 2 -i $ETH -o tailscale0 -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT'
check "the old rules: any tailnet machine reaches the controller's port, past the motion computer's rules" sees other 100.64.77.2 udp 43893 "pong 192.168.5.100"
check "start over the old rules" remote_fw LAPTOP=100.64.77.10 start
check "after it: the rules are those of a clean start" same "$j_started" "$(rules jetson)"
check "after it: nobody reaches the controller's port" sees other 100.64.77.2 udp 43893 nothing
check "stop" remote_fw LAPTOP=100.64.77.10 stop
check "after it: every rule is as before the first start" same "$j_before" "$(rules jetson)"

echo
if [ ${#failed[@]} -eq 0 ]; then
  echo "all $passed checks passed"
else
  echo "$passed passed, ${#failed[@]} FAILED:"
  printf '  %s\n' "${failed[@]}"
  exit 1
fi
