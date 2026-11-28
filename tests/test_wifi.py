"""The wifi probe: the parser on what macOS really gives, the robot's network, and the thread behind GET /api/wifi."""

import json
import logging
import sys
import threading
import time

import pytest

from medbot.incidents import wifi
from medbot.incidents.wifi import Probe, addresses, on_robot_net, parse

# `system_profiler SPAirPortDataType -json` on this MacBook (macOS 15.6), 2026-11-28, as it came, but:
# every network's name replaced, the MAC address and the country blanked, and the lists cut short
# (20 networks nearby to 3, 61 channels to 2). The first neighbour is another access point of the joined network.
SAMPLE = """
{
 "SPAirPortDataType": [
  {
   "spairport_airport_interfaces": [
    {
     "_name": "en0",
     "spairport_airport_other_local_wireless_networks": [
      {
       "_name": "Example-Neighbour-1",
       "spairport_network_channel": "37 (6GHz, 160MHz)",
       "spairport_network_phymode": "802.11ax",
       "spairport_network_type": "spairport_network_type_station",
       "spairport_signal_noise": "-57 dBm / -94 dBm"
      },
      {
       "_name": "Example-Neighbour-2",
       "spairport_network_channel": "44 (5GHz, 40MHz)",
       "spairport_network_phymode": "802.11a/n/ac/ax",
       "spairport_network_type": "spairport_network_type_station",
       "spairport_security_mode": "spairport_security_mode_wpa2_personal"
      },
      {
       "_name": "Example-Neighbour-3",
       "spairport_network_channel": "37 (6GHz, 160MHz)",
       "spairport_network_phymode": "802.11ax",
       "spairport_network_type": "spairport_network_type_station",
       "spairport_security_mode": "spairport_security_mode_wpa3_personal"
      }
     ],
     "spairport_caps_airdrop": "spairport_caps_supported",
     "spairport_caps_autounlock": "spairport_caps_supported",
     "spairport_caps_wow": "spairport_caps_supported",
     "spairport_current_network_information": {
      "_name": "Example-Network",
      "spairport_network_channel": "37 (6GHz, 160MHz)",
      "spairport_network_country_code": "XX",
      "spairport_network_mcs": 8,
      "spairport_network_phymode": "802.11ax",
      "spairport_network_rate": 1921,
      "spairport_network_type": "spairport_network_type_station",
      "spairport_security_mode": "spairport_security_mode_none",
      "spairport_signal_noise": "-67 dBm / -94 dBm"
     },
     "spairport_status_information": "spairport_status_connected",
     "spairport_supported_channels": [
      "1 (2GHz)",
      "2 (2GHz)"
     ],
     "spairport_supported_phymodes": "802.11 a/b/g/n/ac/ax",
     "spairport_wireless_card_type": "spairport_wireless_card_type_wifi (0x14E4, 0x4388)",
     "spairport_wireless_country_code": "XX",
     "spairport_wireless_firmware_version": "wl0: version 23.40.31.0.41.51.179",
     "spairport_wireless_locale": "XX",
     "spairport_wireless_mac_address": "00:00:00:00:00:00"
    },
    {
     "_name": "awdl0",
     "spairport_current_network_information": {
      "spairport_network_type": "spairport_network_type_station"
     },
     "spairport_supported_channels": [
      "1 (2GHz)",
      "2 (2GHz)"
     ],
     "spairport_wireless_mac_address": "00:00:00:00:00:00"
    }
   ],
   "spairport_software_information": {
    "spairport_corewlan_version": "16.0 (1657)",
    "spairport_corewlankit_version": "16.0 (1657)",
    "spairport_diagnostics_version": "11.0 (1163)",
    "spairport_extra_version": "17.0 (1728)",
    "spairport_family_version": "12.0 (1200.13.1)",
    "spairport_profiler_version": "15.0 (1502)",
    "spairport_utility_version": "6.3.9 (639.26)"
   }
  }
 ]
}
"""

GOOD = {"rssi": -52, "noise": -90, "ssid_known": True, "on_robot_net": False}


def sample(change) -> str:
    """The sample with something changed in the joined network's part."""
    data = json.loads(SAMPLE)
    change(data["SPAirPortDataType"][0]["spairport_airport_interfaces"][0])
    return json.dumps(data)


def until(what, timeout_s: float = 5.0) -> bool:
    """Wait for another thread: True as soon as what() is, False after the timeout."""
    deadline = time.monotonic() + timeout_s
    while not what():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.005)
    return True


# --- the parser -------------------------------------------------------------------


def test_the_parser_on_the_real_output():
    got = parse(SAMPLE)
    # The joined network's two numbers, not the stronger neighbour's (-57), and nothing else.
    assert got == {"rssi": -67, "noise": -94, "ssid_known": True}
    assert "Example" not in json.dumps(got)  # the name stays behind


def test_ssid_known_says_only_that_there_is_a_name():
    def hidden(interface):
        interface["spairport_current_network_information"]["_name"] = "<redacted>"  # macOS to a program it does not trust

    def nameless(interface):
        del interface["spairport_current_network_information"]["_name"]

    assert parse(sample(hidden)) == {"rssi": -67, "noise": -94, "ssid_known": False}
    assert parse(sample(nameless)) == {"rssi": -67, "noise": -94, "ssid_known": False}


def test_no_reading_when_no_network_is_joined():
    def off(interface):  # what we take wifi off or not connected to look like: no signal for a joined network
        del interface["spairport_current_network_information"]
        interface["spairport_status_information"] = "spairport_status_off"

    def no_signal(interface):
        del interface["spairport_current_network_information"]["spairport_signal_noise"]

    assert parse(sample(off)) is None and parse(sample(no_signal)) is None


RUBBISH = [
    "", "   ", "not json", "{", "null", "7", "[]", "{}", '"-67 dBm / -94 dBm"',
    '{"SPAirPortDataType": []}', '{"SPAirPortDataType": {}}', '{"SPAirPortDataType": [{}]}', '{"SPAirPortDataType": [null]}',
    '{"SPAirPortDataType": [{"spairport_airport_interfaces": null}]}',
    '{"SPAirPortDataType": [{"spairport_airport_interfaces": [3, null, "en0"]}]}',
    '{"SPAirPortDataType": [{"spairport_airport_interfaces": [{"spairport_current_network_information": "joined"}]}]}',
    '{"SPAirPortDataType": [{"spairport_airport_interfaces": [{"spairport_current_network_information": {"spairport_signal_noise": 7}}]}]}',
    '{"SPAirPortDataType": [{"spairport_airport_interfaces": [{"spairport_current_network_information": {"spairport_signal_noise": "strong"}}]}]}',
    '{"SPAirPortDataType": [{"spairport_airport_interfaces": [{"spairport_current_network_information": {"spairport_signal_noise": "-67 dBm"}}]}]}',
    '{"SPAirPortDataType": [{"spairport_airport_interfaces": [{"spairport_current_network_information": {"spairport_signal_noise": "-67 dBm / -94 dBm and more"}}]}]}',
    "[" * 100_000, None, 7, b"\xff\xfe", ["a"],
]  # fmt: skip


@pytest.mark.parametrize("text", RUBBISH)
def test_the_parser_on_rubbish(text):
    assert parse(text) is None  # and never an exception


# --- the robot's network -------------------------------------------------------------

IFCONFIG = """\
lo0: flags=8049<UP,LOOPBACK,RUNNING,MULTICAST> mtu 16384
	inet 127.0.0.1 netmask 0xff000000
	inet6 ::1 prefixlen 128
	inet6 fe80::1%lo0 prefixlen 64 scopeid 0x1
en0: flags=8863<UP,BROADCAST,SMART,SIMPLEX,MULTICAST> mtu 1500
	ether 00:00:00:00:00:00
	inet6 fe80::1c2b:192.168.2.9%en0 prefixlen 64 secured scopeid 0xe
	inet 192.168.2.57 netmask 0xffffff00 broadcast 192.168.2.255
	status: active
utun2: flags=8051<UP,POINTOPOINT,RUNNING,MULTICAST> mtu 1280
	inet 100.64.0.7 --> 100.64.0.7 netmask 0xffffffff
"""


def test_the_laptops_addresses():
    assert addresses(IFCONFIG) == ["127.0.0.1", "192.168.2.57", "100.64.0.7"]  # IPv4 only, each interface
    assert addresses("") == [] and addresses("inet\ninet 1.2.3\nether 00:00") == []


def test_on_robot_net():
    assert on_robot_net(addresses(IFCONFIG)) is True  # 192.168.2.0/24, the robot's wifi, is the default
    assert on_robot_net(["192.168.2.1"]) and on_robot_net(["192.168.2.254"]) and on_robot_net(["10.0.0.5", "192.168.2.57"])
    assert not on_robot_net(["192.168.1.120"]) and not on_robot_net(["192.168.3.2"]) and not on_robot_net(["127.0.0.1", "10.0.0.5"])
    assert not on_robot_net([])
    # The robot's Ethernet port is another network: it can be named.
    assert on_robot_net(["192.168.1.50"], "192.168.1.0/24") and on_robot_net(["192.168.1.50"], "192.168.1.120/24")
    assert not on_robot_net(["192.168.2.57"], "192.168.1.0/24")
    # Rubbish is "no", never an exception.
    assert not on_robot_net(["not an address", "", "999.1.1.1", "::1"]) and not on_robot_net(["192.168.2.57"], "the robot")
    assert on_robot_net(["rubbish", "192.168.2.57"])


# --- the thread ------------------------------------------------------------------------


def probe(ask, **more) -> Probe:
    return Probe(ask, **({"period_s": 0.01, "start_delay_s": 0} | more))


def test_a_reading_with_its_age_and_source():
    p = probe(lambda: dict(GOOD), period_s=60)
    assert p.reading() is None  # before the first answer
    p.start()
    try:
        assert until(lambda: p.reading() is not None)
        got = p.reading()
        assert got == GOOD | {"age_s": got["age_s"], "source": "measured"} and list(got) == ["rssi", "noise", "ssid_known", "on_robot_net", "age_s", "source"]
        assert 0 <= got["age_s"] < 5
        time.sleep(0.25)
        assert p.reading()["age_s"] >= 0.2  # it is the answer's age, not the request's
        assert p._thread.daemon  # a probe nobody stopped does not keep medbot alive
    finally:
        p.stop()
    assert not p._thread.is_alive()


def test_only_the_reading_gets_out_never_the_name():
    p = probe(lambda: GOOD | {"ssid": "Example-Network", "_name": "Example-Network"})
    p.start()
    try:
        assert until(lambda: p.reading() is not None)
        assert "Example" not in json.dumps(p.reading())
    finally:
        p.stop()


def test_an_error_is_no_reading_and_never_an_exception(caplog):
    answers = [dict(GOOD)]
    asked = []

    def ask():
        asked.append(1)
        if not answers:
            raise RuntimeError("could not read the network Example-Network")  # an error's text may quote what it read
        return answers[0]

    p = probe(ask)
    with caplog.at_level(logging.DEBUG):
        p.start()
        try:
            assert until(lambda: p.reading() is not None)
            answers.clear()  # from now on every question fails
            assert until(lambda: p.reading() is None)
            n = len(asked)
            assert until(lambda: len(asked) > n + 3)  # it goes on asking
            assert p.reading() is None
            answers.append(dict(GOOD))  # and takes the next good answer
            assert until(lambda: p.reading() is not None)
        finally:
            p.stop()
    said = [r.getMessage() for r in caplog.records]
    assert said == ["no wifi reading: RuntimeError"]  # once, not every 10 s, and only the kind of error
    assert "Example" not in caplog.text


def test_wifi_off_is_no_reading():
    answers = [dict(GOOD)]
    p = probe(lambda: answers[0])
    p.start()
    try:
        assert until(lambda: p.reading() is not None)
        answers[0] = None  # the parser's answer when no network is joined
        assert until(lambda: p.reading() is None)
    finally:
        p.stop()


def test_an_old_reading_is_not_given():
    asked = []

    def ask():
        asked.append(1)
        if len(asked) > 1:
            threading.Event().wait(30)  # macOS hangs; the thread is a daemon and this test does not wait for it
        return dict(GOOD)

    p = probe(ask, stale_s=0.15)
    p.start()
    try:
        assert until(lambda: p.reading() is not None)
        assert until(lambda: p.reading() is None)  # 0.15 s later it says nothing about now
    finally:
        p._stop.set()  # not stop(): that would wait for the hanging question


def test_it_asks_only_while_somebody_reads():
    asked = []

    def ask():
        asked.append(time.monotonic())
        return dict(GOOD)

    p = probe(ask, idle_s=0.1)
    p.start()
    try:
        assert until(lambda: len(asked) >= 2)  # after the start it asks unread: a page that opens finds an answer
        assert until(lambda: time.monotonic() - asked[-1] > 0.3, 10)  # then, with nobody reading, it stops
        n = len(asked)
        time.sleep(0.2)
        assert len(asked) == n
        p.reading()  # the page is back
        assert until(lambda: len(asked) > n + 2)
    finally:
        p.stop()
    assert not p._thread.is_alive()  # also stopped while idle


def test_a_server_that_stops_at_once_never_asks():
    asked = []
    p = probe(lambda: asked.append(1), start_delay_s=5)
    p.start()
    began = time.monotonic()
    p.stop()
    assert time.monotonic() - began < 2 and not p._thread.is_alive() and asked == []
    p.stop()  # twice is fine
    Probe(lambda: None).stop()  # and so is a probe that never started


def test_start_twice_is_one_thread_and_it_can_start_again():
    p = probe(lambda: dict(GOOD))
    p.start()
    first = p._thread
    p.start()
    assert p._thread is first
    p.stop()
    p.start()  # a server whose lifespan runs twice
    try:
        assert p._thread is not first and until(lambda: p.reading() is not None)
    finally:
        p.stop()


def test_not_macos_no_thread_and_no_reading(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    ran = []
    monkeypatch.setattr(wifi.subprocess, "Popen", lambda *a, **k: ran.append(a))
    p = Probe(start_delay_s=0)
    p.start()
    time.sleep(0.05)
    assert p._thread is None and p.reading() is None and ran == []
    p.stop()


def test_a_missing_or_failing_program_is_no_reading(monkeypatch, caplog):
    monkeypatch.setattr(sys, "platform", "darwin")  # so the real question is asked, of a program that is not macOS's
    for command, kind in ((["/no/such/system_profiler"], "FileNotFoundError"), ([sys.executable, "-c", "print('Example-Network'); raise SystemExit(3)"], "CalledProcessError")):
        monkeypatch.setattr(wifi, "PROFILER", command)
        caplog.clear()
        p = Probe(start_delay_s=0, period_s=0.05)
        with caplog.at_level(logging.DEBUG):
            p.start()
            try:
                assert until(lambda: caplog.records)
                assert p.reading() is None
            finally:
                p.stop()
        assert [r.getMessage() for r in caplog.records] == [f"no wifi reading: {kind}"]


def test_the_real_question_end_to_end_with_stand_in_programs(monkeypatch, tmp_path):
    """The thread, the two programs and the parser together: the sample comes out of a program as it would out of macOS's."""
    (tmp_path / "profiler.json").write_text(SAMPLE)
    (tmp_path / "ifconfig.txt").write_text(IFCONFIG)
    cat = "import sys; sys.stdout.write(open(sys.argv[1]).read())"
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(wifi, "PROFILER", [sys.executable, "-c", cat, str(tmp_path / "profiler.json")])
    monkeypatch.setattr(wifi, "IFCONFIG", [sys.executable, "-c", cat, str(tmp_path / "ifconfig.txt")])
    p = Probe(start_delay_s=0, period_s=60)
    p.start()
    try:
        assert until(lambda: p.reading() is not None, 20)
        got = p.reading()
        assert got == {"rssi": -67, "noise": -94, "ssid_known": True, "on_robot_net": True, "age_s": got["age_s"], "source": "measured"}
    finally:
        p.stop()
    # Named otherwise, the robot's network is not the one this laptop is in.
    other = Probe(start_delay_s=0, period_s=60, robot_net="192.168.1.0/24")
    other.start()
    try:
        assert until(lambda: other.reading() is not None, 20) and other.reading()["on_robot_net"] is False
    finally:
        other.stop()


def test_stop_ends_a_question_under_way(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(wifi, "PROFILER", [sys.executable, "-c", "import time; time.sleep(60)"])  # a question that takes a minute
    p = Probe(start_delay_s=0)
    p.start()
    assert until(lambda: p._child is not None)
    child = p._child
    began = time.monotonic()
    p.stop()  # the server stops: it does not wait a minute, and leaves no program behind
    assert time.monotonic() - began < 2 and not p._thread.is_alive()
    assert child.poll() is not None and p.reading() is None
