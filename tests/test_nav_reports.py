"""The robot's report format: the layout against the vendor's header, the strict decoder, the listener."""

import asyncio
import math
import shutil
import struct
import subprocess

import pytest

from medbot.nav import reports
from medbot.nav.pose import Pose2D
from nav_rig import fake

# The structs as they stand in the vendor's header (DeepRoboticsLab/Lite3_ROS,
# src/transfer/include/protocol.hpp), packing pragmas in the same places.
VENDOR_HEADER = r"""
#include <cstdint>
#include <cstddef>
#include <cstdio>
#pragma pack(push, 4)
namespace QNX2ROSProtocol{
struct ImuData{
    uint32_t timestamp;
    union{
        float buffer_float[9];
        uint8_t buffer_byte[3][12];
        struct{
            float angle_roll,angle_pitch,angle_yaw;
            float angular_velocity_roll,angular_velocity_pitch,angular_velocity_yaw;
            float acc_x,acc_y,acc_z;
        };
    };
};
struct ImuDataReceived{ int code; int size; int cons_code; struct ImuData data; };
#pragma pack(pop)
struct RobotState {
  int robot_basic_state;
  int robot_gait_state;
  int robot_policy_state;
  double rpy[3];
  double rpy_vel[3];
  double xyz_acc[3];
  double pos_world[3];
  double vel_world[3];
  double vel_body[3];
  unsigned touch_down_and_stair_trot;
  bool is_charging;
  unsigned error_state;
  int robot_motion_state;
  double battery_level;
  int task_state;
  bool is_robot_need_move;
  bool zero_position_flag;
  double ultrasound[2];
};
#pragma pack(push, 4)
struct RobotStateReceived { int code; int size; int cons_code; struct RobotState data; };
struct JointState { double j[12]; };
struct JointStateReceived { int code; int size; int cons_code; struct JointState data; };
struct HandleState { double left_axis_forward, left_axis_side, right_axis_yaw, goal_vel_forward, goal_vel_side, goal_vel_yaw; };
struct HandleStateReceived { int code; int size; int cons_code; struct HandleState data; };
}
#pragma pack(pop)
using namespace QNX2ROSProtocol;
#define F(f) printf(#f " %zu\n", offsetof(RobotStateReceived, data) + offsetof(RobotState, f))
int main(){
  printf("state %zu\njoint %zu\nhandle %zu\nimu %zu\n", sizeof(RobotStateReceived), sizeof(JointStateReceived), sizeof(HandleStateReceived), sizeof(ImuDataReceived));
  F(robot_basic_state); F(robot_gait_state); F(rpy); F(rpy_vel); F(pos_world); F(vel_body); F(is_charging); F(error_state);
  F(robot_motion_state); F(battery_level); F(ultrasound);
}
"""


@pytest.fixture(scope="module")
def layout(tmp_path_factory) -> dict[str, int]:
    """Sizes and offsets from a C++ compiler reading the vendor's structs."""
    cxx = shutil.which("c++") or shutil.which("g++") or shutil.which("clang++")
    if not cxx:
        pytest.skip("no C++ compiler: cannot check the layout against the vendor's header")
    d = tmp_path_factory.mktemp("layout")
    (d / "layout.cpp").write_text(VENDOR_HEADER)
    subprocess.run([cxx, "-std=c++14", "-Wno-invalid-offsetof", "-o", str(d / "layout"), str(d / "layout.cpp")], check=True, capture_output=True)
    out = subprocess.run([str(d / "layout")], check=True, capture_output=True, text=True).stdout
    return {name: int(n) for name, n in (line.split() for line in out.splitlines())}


def test_sizes_match_the_vendors_header(layout):
    assert (layout["state"], layout["joint"], layout["handle"], layout["imu"]) == (reports.STATE.size, reports.JOINT.size, reports.HANDLE.size, reports.IMU.size)
    assert reports.STATE.size == 220


def test_decoder_reads_a_datagram_built_from_the_compilers_offsets(layout):
    """The datagram is built field by field at the compiler's offsets, not with the decoder's own format."""
    d = bytearray(layout["state"])
    struct.pack_into("<iii", d, 0, 2305, 208, 1)
    struct.pack_into("<ii", d, layout["robot_basic_state"], 6, 3)
    struct.pack_into("<3d", d, layout["rpy"], 1.0, -2.0, 135.0)
    struct.pack_into("<3d", d, layout["rpy_vel"], 0.0, 0.0, 0.25)
    struct.pack_into("<3d", d, layout["pos_world"], 1.5, -2.5, 0.31)
    struct.pack_into("<3d", d, layout["vel_body"], 0.3, -0.1, 0.0)
    struct.pack_into("<?", d, layout["is_charging"], True)
    struct.pack_into("<I", d, layout["error_state"], 7)
    struct.pack_into("<i", d, layout["robot_motion_state"], 4)
    struct.pack_into("<d", d, layout["battery_level"], 63.0)
    r = reports.decode(bytes(d), at=12.0)
    assert (r.x, r.y, r.z) == (1.5, -2.5, 0.31)
    assert r.yaw == pytest.approx(math.radians(135.0)) and r.roll == pytest.approx(math.radians(1.0))
    assert (r.vx, r.vy, r.yaw_rate) == (0.3, -0.1, 0.25)
    assert (r.battery, r.basic_state, r.gait_state, r.motion_state, r.error_state, r.charging, r.at) == (63.0, 6, 3, 4, 7, True, 12.0)
    assert r.pose == Pose2D(1.5, -2.5, r.yaw)


def test_the_stand_ins_encoder_agrees_with_the_compilers_offsets(layout):
    d = reports.encode(Pose2D(4.0, 5.0, math.radians(-30)), vel_body=(0.2, 0.1, 0.0), battery=50.0)
    assert struct.unpack_from("<3d", d, layout["pos_world"])[:2] == (4.0, 5.0)
    assert struct.unpack_from("<3d", d, layout["rpy"])[2] == pytest.approx(-30.0)
    assert struct.unpack_from("<d", d, layout["battery_level"])[0] == 50.0
    assert struct.unpack_from("<3d", d, layout["vel_body"])[:2] == (0.2, 0.1)


def test_decoder_refuses_what_does_not_fit():
    good = reports.encode(Pose2D(1.0, 2.0, 0.5))
    assert reports.decode(good) is not None
    assert reports.decode(good[:-1]) is None and reports.decode(good + b"\0") is None  # 219 and 221 bytes
    assert reports.decode(struct.pack("<i", 2306) + good[4:]) is None  # the right size, another code
    assert reports.decode(b"") is None and reports.decode(b"\0" * 220) is None
    for offset in (12 + 16 + 16, 12 + 88, 12 + 176):  # yaw, pos_world x, battery
        bad = bytearray(good)
        struct.pack_into("<d", bad, offset, float("nan"))
        assert reports.decode(bytes(bad)) is None
    wild = bytearray(good)
    struct.pack_into("<d", wild, 12 + 16 + 16, 5000.0)  # a yaw of 5000 degrees: the layout is not what we think
    assert reports.decode(bytes(wild)) is None
    # The header's size and type fields are not known: they do not decide.
    assert reports.decode(reports.encode(Pose2D(0, 0, 0), size_field=0, cons_code=0)) is not None


def test_yaw_is_degrees_and_wraps():
    for degrees, radians in ((180.0, math.pi), (-180.0, math.pi), (270.0, -math.pi / 2), (359.0, math.radians(-1.0))):
        d = bytearray(reports.encode(Pose2D(0, 0, 0)))
        struct.pack_into("<d", d, 12 + 16 + 16, degrees)
        assert reports.decode(bytes(d)).yaw == pytest.approx(radians)


async def test_listener_keeps_the_newest_state_and_only_a_state_makes_it_fresh():
    listener = reports.ReportListener()
    port = await listener.start("127.0.0.1", 0)
    loop = asyncio.get_running_loop()
    tx, _ = await loop.create_datagram_endpoint(asyncio.DatagramProtocol, remote_addr=("127.0.0.1", port))
    assert listener.latest() is None and listener.age() is None
    tx.sendto(reports.encode(Pose2D(1.0, 0.0, 0.0)))
    tx.sendto(reports.encode(Pose2D(2.0, 0.0, 0.1), battery=42.0))
    await asyncio.sleep(0.05)
    assert listener.state.x == 2.0 and listener.state.battery == 42.0
    assert listener.latest().pose.yaw == pytest.approx(0.1) and listener.latest().pose.x == 2.0 and listener.latest().frame == "odom"
    await asyncio.sleep(0.2)
    # the controller's other frames, and rubbish: counted, never a pose
    tx.sendto(reports.IMU.pack(reports.IMU_CODE, 40, 1, 0, *([0.0] * 9)))
    tx.sendto(reports.HANDLE.pack(reports.HANDLE_CODE, 48, 1, *([0.0] * 6)))
    tx.sendto(reports.JOINT.pack(reports.JOINT_CODE, 96, 1, *([0.0] * 12)))
    tx.sendto(b"x" * 220)
    tx.sendto(b"hello")
    await asyncio.sleep(0.05)
    assert listener.age() > 0.2 and listener.state.x == 2.0
    assert listener.seen[(220, 2305)] == 2 and listener.seen[(52, reports.IMU_CODE)] == 1 and listener.ignored == 2
    tx.close()
    listener.close()


async def test_listener_reads_the_stand_in_robots_mixed_stream():
    listener = reports.ReportListener(only_from="127.0.0.1")
    port = await listener.start("127.0.0.1", 0)
    robot = fake.StandIn(odom_start=(1.0, 2.0, 0.5))
    runner = fake.Runner(robot, reports_to=("127.0.0.1", port), report_hz=100.0)
    runner.start()
    await asyncio.sleep(0.5)
    runner.stop()
    assert listener.state.pose == Pose2D(1.0, 2.0, 0.5) and listener.state.battery == 87.0
    assert 30 <= listener.seen[(220, 2305)] <= 60  # about 100 a second
    assert listener.seen[(52, reports.IMU_CODE)] > 0 and listener.seen[(60, 2309)] > 0 and listener.seen[(108, 2306)] > 0
    assert listener.ignored == 0
    listener.close()


async def test_listener_sends_nothing_unless_told_to_subscribe():
    import socket

    relay = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    relay.bind(("127.0.0.1", 0))
    relay.settimeout(0.3)
    quiet = reports.ReportListener()
    await quiet.start("127.0.0.1", 0)
    await asyncio.sleep(0.2)
    with pytest.raises(TimeoutError):
        relay.recv(64)
    quiet.close()
    asking = reports.ReportListener()
    port = await asking.start("127.0.0.1", 0, subscribe=relay.getsockname())
    await asyncio.sleep(0.1)
    data, sender = relay.recvfrom(64)
    assert data == reports.SUBSCRIBE and sender[1] == port  # the relay answers to the listening socket
    asking.close()
    relay.close()


async def test_a_flood_of_rubbish_cannot_grow_the_count_without_end():
    """Aikido 1241658545: the sender chooses (length, first int); seen keeps at most MAX_SEEN kinds."""
    listener = reports.ReportListener()
    for n in range(10_000):
        listener.datagram_received(struct.pack("<i", n), ("127.0.0.1", 1))
    listener.datagram_received(reports.encode(Pose2D(1.0, 0.0, 0.0)), ("127.0.0.1", 1))
    listener.datagram_received(reports.IMU.pack(reports.IMU_CODE, 40, 1, 0, *([0.0] * 9)), ("127.0.0.1", 1))
    assert len(listener.seen) <= reports.MAX_SEEN + len(reports.KNOWN)
    assert sum(listener.seen.values()) == 10_002 and listener.seen[reports.OTHER] > 9_000
    assert listener.seen[(220, reports.STATE_CODE)] == 1 and listener.seen[(52, reports.IMU_CODE)] == 1  # the robot's own kinds are still counted
    assert listener.ignored == 10_000 and listener.state.x == 1.0


async def test_reports_come_from_one_sender_only():
    """Aikido 1241658539: loopback by default; another address needs only_from or a relay to subscribe to."""
    with pytest.raises(ValueError, match="only_from"):
        await reports.ReportListener().start("0.0.0.0", 0)
    loose = reports.ReportListener()
    await loose.start(port=0)  # the default is loopback
    assert loose._transport.get_extra_info("sockname")[0] == "127.0.0.1"
    loose.close()
    relay = reports.ReportListener()
    await relay.start("127.0.0.1", 0, subscribe=("127.0.0.1", 9))  # the relay is the one sender
    assert relay.only_from == "127.0.0.1"
    with pytest.raises(ValueError, match="only_from"):  # a relay named by host name gives no address to check against
        await reports.ReportListener().start("0.0.0.0", 0, subscribe=("robot.local", 43899))
    relay.close()
    fixed = reports.ReportListener(only_from="192.0.2.7")
    fixed.datagram_received(reports.encode(Pose2D(5.0, 0.0, 0.0)), ("192.0.2.8", 43897))
    assert fixed.state is None and fixed.ignored == 1 and not fixed.seen  # another sender: not even counted
    fixed.datagram_received(reports.encode(Pose2D(5.0, 0.0, 0.0)), ("192.0.2.7", 43897))
    assert fixed.state.x == 5.0


def test_the_layout_check_is_no_assert():
    """Aikido 1241633933: the size check must run under python -O too."""
    import ast
    import inspect

    assert not any(isinstance(n, ast.Assert) for n in ast.walk(ast.parse(inspect.getsource(reports))))
