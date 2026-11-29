"""onboard/remote/medbot-remote-fw.sh against a stand-in iptables that keeps its rules in a file.

What runs on the Jetson since 2026-11-29: the camera (8554) and the watchdog (43990) from the laptop only,
the controller's own port (43893) not at all, and a start or stop that also takes away the wider rules of the
versions before.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "onboard" / "remote" / "medbot-remote-fw.sh"

# Rules are lines "table chain rest"; -A and -I add, -D takes one copy away or fails.
FAKE = r"""#!/bin/sh
table=filter
if [ "$1" = -t ]; then table=$2; shift 2; fi
op=$1; chain=$2; shift 2
case "$op" in -I) case "$1" in [0-9]*) shift ;; esac ;; esac
rule="$table $chain $*"
case "$op" in
  -A|-I) echo "$rule" >> "$RULES" ;;
  -D) n=$(grep -nxF -- "$rule" "$RULES" | head -n 1 | cut -d: -f1)
      [ -n "$n" ] || exit 1
      sed -i.bak "${n}d" "$RULES" ;;
  *) exit 2 ;;
esac
"""

OLD = [  # the version of 2026-11-28, as it added them
    "nat PREROUTING -i tailscale0 -p udp --dport 43893 -j DNAT --to-destination 192.168.5.1:43893",
    "nat PREROUTING -i tailscale0 -p tcp --dport 8554 -j DNAT --to-destination 192.168.5.1:8554",
    "nat PREROUTING -i tailscale0 -p udp --dport 43990 -j DNAT --to-destination 192.168.5.1:43990",
    "nat POSTROUTING -o enP8p1s0 -s 100.64.0.0/10 -d 192.168.5.1 -j MASQUERADE",
    "filter FORWARD -i tailscale0 -o enP8p1s0 -d 192.168.5.1 -j ACCEPT",
    "filter FORWARD -i enP8p1s0 -o tailscale0 -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT",
]


@pytest.fixture
def jetson(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "iptables").write_text(FAKE)
    (bin_dir / "iptables").chmod(0o755)
    rules = tmp_path / "rules"
    rules.write_text("")

    def run(*args: str, **env: str) -> list[str]:
        e = {"PATH": f"{bin_dir}:{os.environ['PATH']}", "RULES": str(rules)} | env
        subprocess.run(["sh", str(SCRIPT), *args], env=e, check=True, timeout=10)
        return [line for line in rules.read_text().splitlines() if line]

    run.rules = rules
    return run


@pytest.mark.skipif(not shutil.which("sh"), reason="needs sh")
def test_start_forwards_the_camera_and_the_watchdog_from_the_laptop_only(jetson):
    rules = jetson("start")
    assert not any("43893" in r for r in rules)  # the controller's port: commands go through the watchdog
    nat = [r for r in rules if r.startswith("nat PREROUTING")]
    assert sorted(r.split("--dport ")[1].split()[0] for r in nat) == ["43990", "8554"]
    assert all("-s 100.125.1.83" in r for r in rules if "tailscale0 -o" in r or r.startswith("nat"))
    assert len(rules) == 5


def test_laptop_is_set_by_the_environment(jetson):
    rules = jetson("start", LAPTOP="100.101.102.103")
    assert all("100.125.1.83" not in r for r in rules) and sum("100.101.102.103" in r for r in rules) == 5


def test_start_and_stop_take_away_the_wider_rules_of_before(jetson):
    jetson.rules.write_text("\n".join(OLD + OLD[:2]) + "\n")  # and a rule that was added twice
    rules = jetson("start")
    assert not set(OLD) & set(rules) and len(rules) == 5
    assert jetson("start") == rules  # a second start leaves the same five, not ten
    jetson.rules.write_text("\n".join(rules + OLD) + "\n")
    assert jetson("stop") == []
