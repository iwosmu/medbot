"""scripts/capture-phone-pose.py and scripts/capture-reports.py: a sender on the wifi cannot
stop them, fill the disk, grow their memory without end, or write to the operator's terminal.

Each test runs the real script on loopback, port 0, and sends it datagrams.
"""

import json
import socket
import struct
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def capture(script: str, tmp_path: Path, send, *args: str, seconds: float = 3.0) -> tuple[str, str, list[str]]:
    """Run the script, call send(address) once it listens; returns stdout, stderr and the capture file's lines."""
    proc = subprocess.Popen(
        [sys.executable, str(ROOT / "scripts" / script), "--bind", "127.0.0.1", "--port", "0", "--seconds", str(seconds),
         "--out-dir", str(tmp_path), *args],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )  # fmt: skip
    first = proc.stdout.readline()  # "listening on udp 127.0.0.1:PORT ..."
    port = int(first.split()[3].split(":")[1].rstrip(";"))
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 1 << 17)  # macOS sends at most 9216 bytes by default
        send(lambda data: s.sendto(data, ("127.0.0.1", port)))
    out, err = proc.communicate(timeout=seconds + 20)
    assert proc.returncode == 0, err
    files = list(tmp_path.glob("*.jsonl"))
    return first + out, err, files[0].read_text().splitlines() if files else []


def pose(seq: int) -> bytes:
    return json.dumps({"v": 1, "t": "pose", "seq": seq, "p": [0.1 * seq, 0, 0], "q": [0, 0, 0, 1]}).encode()


def test_a_deeply_nested_datagram_does_not_end_the_pose_capture(tmp_path):
    def send(to):
        to(b"[" * 65000)  # json.loads raises RecursionError; before the fix it ended the script
        time.sleep(0.3)
        to(pose(1))

    out, err, lines = capture("capture-phone-pose.py", tmp_path, send)
    assert "Traceback" not in err
    assert "2 datagrams" in out and "seq 1" in out


def test_text_in_a_hello_cannot_send_terminal_control_sequences(tmp_path):
    hello = {"v": 1, "t": "hello", "device": "phone\x1b[2J\x1b]0;owned\x07", "app": "x\r\u202eok"}

    def send(to):
        to(json.dumps(hello).encode())  # JSON's \u001b becomes a real ESC after json.loads

    out, err, _ = capture("capture-phone-pose.py", tmp_path, send, seconds=2.5)
    assert "\x1b" not in out and "\x07" not in out and "\r" not in out and "\u202e" not in out
    assert "device phone\\x1b[2J\\x1b]0;owned\\x07 app x\\r\\u202eok" in out  # shown, not run


def test_a_pose_flood_is_counted_but_not_saved_past_the_rate(tmp_path):
    def send(to):
        for i in range(60):
            to(pose(i))

    out, _, lines = capture("capture-phone-pose.py", tmp_path, send, "--max-rate", "5", seconds=2.5)
    assert "not saved: more than --max-rate 5" in out
    assert len(lines) - 1 <= 15  # the header line, then at most 5 a second


@pytest.mark.parametrize("script", ["capture-phone-pose.py", "capture-reports.py"])
def test_the_capture_file_stops_at_its_size_limit(tmp_path, script):
    def send(to):
        for _ in range(40):
            to(b"x" * 200)

    out, err, lines = capture(script, tmp_path, send, "--max-mb", "0.002", seconds=2.5)
    assert "reached --max-mb" in err
    assert sum(len(line) + 1 for line in lines) <= 2000 and len(lines) > 1


def test_report_kinds_are_counted_apart_only_up_to_a_limit(tmp_path):
    def send(to):
        for code in range(300):  # each a new (size, code) pair: before the fix, 300 table entries
            to(struct.pack("<iii", 100000 + code, 0, 0))

    out, _, lines = capture("capture-reports.py", tmp_path, send, seconds=2.5)
    summary = out.split(" datagrams in ")[1].splitlines()[1:]
    kinds = [line for line in summary if "bytes  code" in line]
    assert len(kinds) == 65 and any("other kinds" in line for line in kinds)
    assert len(lines) == 301  # every datagram is still saved
