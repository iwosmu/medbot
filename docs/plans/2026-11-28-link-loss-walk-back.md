# Link loss: stop, walk back, ask the person. Implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** When the laptop link is lost while Cerber walks, the robot stops, walks back the way it came until the link returns, and then asks the person what to do next.

**Architecture:** The watchdog on the robot (`onboard/medbot_watchdog.py`) already relays every command and stops the robot on silence. It gains a record of the last 10 s of movement and three more states: walking back, waiting for an answer, looking for connection. medbot and the page learn the watchdog's state from its ack and show the question. A small simulator (a robot on a flat floor with a coverage zone) runs the whole loop in seconds, with no robot.

**Tech Stack:** Python standard library on the robot (Python 3.6 syntax). On the laptop: Python 3.12, FastAPI, pytest, plain JavaScript.

**Spec:** issues [#11](https://github.com/iwosmu/medbot/issues/11) and [#2](https://github.com/iwosmu/medbot/issues/2); `docs/PLAN.md` sections 1 and 4; the decisions below.

## Decisions (read these first)

| What | Value | Why |
|---|---|---|
| Stop | no message from medbot for 500 ms while the robot walks → the robot stops | already in the watchdog (#2). Short on purpose: a blind robot at 0.3 m/s goes 15 cm in 500 ms |
| Record | the last 10 s of movement, one sample every 0.1 s (100 samples); standing still is not recorded. After 5 s of standing with the link up, the record starts again from nothing | "last 10 seconds of movement". The link works where the robot stood and heard us; and in a rest someone may turn the robot with the pad (found in review) |
| Sure that the link is lost | 2.0 s more of silence after the stop (so 2.5 s in all) → only then it walks back. Messages come back in that time: it is a hiccup, driving goes on, no question | stopping fast is safe; walking by itself needs more certainty |
| Walk back | the record backwards, every speed with its sign flipped, at the recorded speeds. **Only until the link is back: then it stops at once.** The 10 s of record is the most it can ever walk back, for when the link never returns | the shortest way back into coverage; #9: the robot may not follow low speeds, so we do not slow the replay down |
| Link back | the robot hears medbot 3 times within 1.0 s. (A datagram is one small message from medbot: a ping every 0.2 s while standing, about 50 a second while driving.) | one lucky message at the edge of coverage must not count |
| After a walk back | the watchdog drops all velocities until the person answers | a key still held must not send the robot back out |
| Look for connection | a direction the person picks, **3 s** on the page (the watchdog takes at most 10 s); no link at the end: it walks back along the look and on along the older record, until the link returns | #11. Changed while building, from 5 s and "the look's samples only": see "What the simulation changed" |
| Walk-back switch | off unless the watchdog is started with `--walk-back` | installing the watchdog for #2 must not make the robot walk by itself |
| medbot stops sending | when no ack came for 0.5 s | one-way loss: the robot must see silence too |
| medbot's ping | every 0.2 s while standing (was 0.5 s) | so "3 within 1 s" is reached fast |

What no simulation tells us: whether the real Lite3 retraces its path when the commands are replayed backwards. That is Part B.

### What the simulation changed (2026-11-28, after Part A was built)

`scripts/walk-back-sweep.py` runs the watchdog against robots that walk less far backwards than forwards, turn a little by themselves, and answer late.

- **The walk back after a loss came back in every run.** The robot is only about 0.15 to 0.25 m past the edge when it stops, so almost any way back works.
- **A failed look must walk back further than the look.** Walking only the look's samples back left a robot that walks 80 % as far backwards outside the coverage in every run. Now it goes on along the older record until the link returns.
- **The look is 3 s, not 5 s.** With a turn of 0.05 rad/s by itself (3 degrees a second) a 5 s look did not come back; a 3 s look did. With 0.1 rad/s not even 2 s is safe. So before "look for connection" is used on the floor, B3 must measure how much the real robot turns by itself.
- **STOP cannot end a look outside the coverage.** No stop reaches the robot there. The look ends by time or when the link is found.
- Main changed the watchdog meanwhile: the silence now counts from the last velocity, so pings cannot hold a walk. The walk back keeps that rule.
- The autopilot from #7 is refused like the driving tab while the watchdog is silent or not in its drive state.

### What the review changed (2026-11-28)

A fresh reviewer read the whole branch. No critical finding. Fixed, each with a test seen failing first:

- Stand / Sit during a look ended the look and was then passed on to the robot. Now it ends the look and is dropped; medbot refuses Stand / Sit while the watchdog walks the robot, waits, or is not heard.
- Closing the driving tab or stopping medbot did not stop a look or a walk back (medbot looked only at its own "moving"). Now the stop goes out.
- With `scripts/staged-link-loss.py` and the real robot, the page's STOP was dropped during a staged loss. Now it goes through and ends the staging. Ctrl-C and a closed terminal also send the stop.
- The record never aged. Now a rest of 5 s with the link up starts a new one.
- The look ran at the Speed slider, up to 0.6 m/s, but the 3 s limit was found at 0.3 m/s. Now a look is never faster than 0.3 m/s.

Left as they are, for Part B to answer: the watchdog sends the auto-mode frame with every step of a walk back, which is the worst case for a person with the vendor's pad (B6); after "stay in teleop" the heartbeat numbers the controller sees go backwards (B6); a watchdog that is killed and restarted sends no stop at its start (matters for B9).

## Global Constraints

- `onboard/medbot_watchdog.py` and `onboard/test_watchdog.py`: standard library only, Python 3.6 syntax (no dataclasses, no walrus, no `from __future__ import annotations`).
- The watchdog never sends stand/sit (`0x21010202`) by itself.
- Without `--walk-back` the watchdog behaves exactly as today. All 8 + 16 existing tests pass unchanged.
- No agent sends a movement or stand/sit command to the real robot. Part B is run by a person, with a person at the vendor's pad, the robot on a stand first.
- No passwords, keys or private addresses in the repo or the issues.
- Branch `feat/11-link-loss-walk-back`. Conventional Commit messages. No AI attribution in commits or PRs.
- Before every push: `uv run pytest` and `python3 -m unittest onboard/test_watchdog.py`.
- `src/medbot/static/` has one owner at a time: get iwosmu's OK before Task 7.
- Docs in the repo's plain English. Say what was seen on the real robot and what only on the stand-in.

## Review Focus

1. **The laptop dies (not a dead spot).** The watchdog cannot tell the difference, so the robot walks back up to 10 s for nothing. Expected: the stop still comes first, within 0.8 s, and the walk back starts only after the pause. Test in Task 3.
2. **Another laptop appears during a walk back** (the operator taking over). Expected: its datagrams count as "link back", it becomes the client, and it gets the question. Test in Task 2.
3. **A broken "look for connection" datagram:** NaN, zero speed, negative or huge time. Expected: dropped or clamped, the robot does not move. Test in Task 3.
4. **A person takes the robot with the vendor's pad during a walk back.** The watchdog keeps sending the auto-mode frame. Cannot be tested on the laptop: Part B, step B6.
5. **The watchdog dies mid walk back** (power, `kill -9`). Then nothing stops the robot except what the Lite3 does by itself. Part B, step B1 answers this.

## File Structure

| File | Change | Responsibility |
|---|---|---|
| `onboard/medbot_watchdog.py` | modify | the record, the states, walk back, look for connection |
| `onboard/test_watchdog.py` | modify | the watchdog's own tests, with a fake clock and a fake socket |
| `src/medbot/sim.py` | create | a robot on a flat floor, a coverage zone, and a run of the real watchdog against them |
| `tests/test_walk_back_sim.py` | create | the whole loop in simulation |
| `scripts/walk-back-sweep.py` | create | how often the robot gets back, for a grid of imperfections |
| `src/medbot/lite3.py` | modify | the watchdog's state from the ack; resume and probe datagrams; link quality |
| `src/medbot/drive.py` | modify | refuse to drive when the watchdog is silent or waiting |
| `src/medbot/app.py` | modify | recovery in `/api/status`; two endpoints for the answer |
| `tests/test_recovery.py` | create | medbot's side against a fake watchdog |
| `tests/test_watchdog.py` | modify | medbot and the real watchdog together |
| `scripts/fake-robot.py` | modify | `--floor`: the simulated robot you can drive from the real page and watch |
| `src/medbot/static/*` | modify | the question; link quality |
| `src/medbot/events.py` | create | link events as JSON lines, for #12 to pick up |
| `README.md`, `onboard/README.md`, `docs/PLAN.md` | modify | what changed, what was seen where |

---

# Part A: on the laptop

### Task 1: The watchdog records the last 10 s of movement

**Files:**
- Modify: `onboard/medbot_watchdog.py`
- Test: `onboard/test_watchdog.py`

**Interfaces:**
- Produces: `Watchdog(listen, controller, timeout_s=0.5, limits=(0.6, 0.3, 1.0), client_hold_s=2.0, clock=time.monotonic, sock=None, walk_back=False, record_s=10.0, pause_s=2.0, link_back=(3, 1.0), probe_max_s=10.0)`. With `sock` given, the watchdog uses it and does not bind (`listen` may be `None`).
- Produces: `RECORD_STEP_S = 0.1`; `Watchdog.record`, a `collections.deque` of `(vx, vy, yaw)` wire values, `maxlen = round(record_s / RECORD_STEP_S)`.
- Produces: the test rig below, used by Tasks 2 and 3.

- [ ] **Step 1: Add the rig and the failing tests to `onboard/test_watchdog.py`**

```python
CLIENT, CONTROLLER = ("10.0.0.2", 5000), ("10.0.0.9", 43893)


class FakeSock:
    def __init__(self):
        self.sent = []  # (frame, address)

    def sendto(self, frame, address):
        self.sent.append((frame, address))

    def getsockname(self):
        return ("127.0.0.1", 43990)

    def close(self):
        pass


class Clock:
    t = 100.0

    def __call__(self):
        return self.t


def triples(frames):
    """The (vx, vy, yaw) of each velocity set among these frames."""
    v = [wd.VELOCITY.unpack(f)[3] for f in frames if len(f) == wd.VELOCITY.size]
    return list(zip(v[0::3], v[1::3], v[2::3]))


class Rig(unittest.TestCase):
    options = {"walk_back": True, "pause_s": 1.0}  # 1 s here keeps the timings below short; the default is 2 s

    def setUp(self):
        self.sock, self.clock = FakeSock(), Clock()
        self.dog = wd.Watchdog(None, CONTROLLER, clock=self.clock, sock=self.sock, **self.options)

    def step(self, *frames, sender=CLIENT):
        """0.1 s: these datagrams arrive, then time passes."""
        for f in frames:
            self.dog.on_datagram(f, sender)
        for _ in range(5):
            self.clock.t += 0.02
            self.dog.tick()

    def walk(self, seconds, vx=0.0, vy=0.0, yaw=0.0):
        for _ in range(int(round(seconds * 10))):
            self.step(vel(wd.VX, vx), vel(wd.VY, vy), vel(wd.YAW, yaw))

    def silence(self, seconds):
        for _ in range(int(round(seconds * 10))):
            self.step()

    def pings(self, n, sender=CLIENT):
        for _ in range(n):
            self.step(wd.PING, sender=sender)

    def out(self):
        """What reached the controller since the last call."""
        got = [f for f, a in self.sock.sent if a == CONTROLLER]
        self.sock.sent = []
        return got


class RecordTest(Rig):
    def test_records_movement_only(self):
        self.walk(1.0, vx=0.2)
        self.walk(1.0)  # zeros: standing still
        self.assertEqual(list(self.dog.record), [(0.2, 0.0, 0.0)] * 10)

    def test_keeps_the_last_10_s(self):
        self.walk(3.0, vx=0.1)
        self.walk(10.0, vx=0.2)
        self.assertEqual(list(self.dog.record), [(0.2, 0.0, 0.0)] * 100)


class OffByDefaultTest(Rig):
    options = {}

    def test_without_walk_back_it_only_stops(self):
        self.walk(1.0, vx=0.2)
        self.out()
        self.silence(5.0)
        self.assertEqual(self.out(), wd.stop_frames())
```

- [ ] **Step 2: Run them, see them fail**

Run: `python3 -m unittest onboard/test_watchdog.py -v`
Expected: the three new tests fail with `TypeError: __init__() got an unexpected keyword argument 'sock'`. The 8 old ones pass.

- [ ] **Step 3: Implement in `onboard/medbot_watchdog.py`**

The new constructor arguments. In `tick()`: the silence check first, then, while `moving`, append `(axes[VX], axes[VY], axes[YAW])`: on the first tick it moves, then once every `RECORD_STEP_S`. Compare times with `>= RECORD_STEP_S - 1e-6`: the fake clock adds 0.02 five times.

- [ ] **Step 4: Run all watchdog tests**

Run: `python3 -m unittest onboard/test_watchdog.py -v` → 11 tests, OK.

- [ ] **Step 5: Commit**

`git commit -m "feat(watchdog): record the last 10 s of movement"`

---

### Task 2: The watchdog walks back and waits for an answer

**Files:**
- Modify: `onboard/medbot_watchdog.py`
- Test: `onboard/test_watchdog.py`

**Interfaces:**
- Consumes: the rig and `Watchdog.record` from Task 1.
- Produces: `DRIVE, BACK, WAIT, PROBE = 0, 1, 2, 3`; `Watchdog.state`.
- Produces: `RESUME = b"MBWDresu"` (medbot → watchdog: "stay in teleop").
- Produces: `ACK = struct.Struct("<4sBBHI")` now carries `magic, version (2), moving, state, count`. The size does not change.
- Produces: `drive_frames(beat, vx, vy, yaw)` → `[heartbeat(beat), auto mode, vx, vy, yaw]`, the same five frames `Lite3Link.send` makes.

**The states:**

```
DRIVE  silence > timeout_s while walking  → stop.  walk_back on and the record not empty → BACK
BACK   first pause_s: send nothing.        link back → DRIVE (a hiccup: no question)
       then every 0.1 s: take the newest sample, send drive_frames with all three signs flipped
       link back → stop → WAIT.            record used up → stop → WAIT
WAIT   velocities and mode frames from medbot are dropped; everything is still acked
       RESUME → DRIVE
```

"Link back" is `link_back[0]` datagrams from the client within `link_back[1]` seconds, counted from the stop. The heartbeat the watchdog sends by itself continues from the last one it passed on, plus one each time. The silence check applies in `DRIVE` only.

- [ ] **Step 1: Write the failing tests**

```python
class WalkBackTest(Rig):
    def lose_the_link(self):
        self.walk(1.0, vx=0.2)
        self.walk(1.0, yaw=0.3)
        self.out()
        self.silence(0.6)

    def test_walks_back_the_way_it_came_then_waits(self):
        self.lose_the_link()
        self.assertEqual(self.out(), wd.stop_frames())
        self.assertEqual(self.dog.state, wd.BACK)
        self.silence(0.7)  # still inside the 1.0 s pause
        self.assertEqual(self.out(), [])
        self.silence(4.0)
        got = self.out()
        back = triples(got[:-len(wd.stop_frames())])
        self.assertEqual(back[-10:], [(-0.2, 0.0, 0.0)] * 10)
        self.assertEqual(set(back[:-10]), {(0.0, 0.0, -0.3)})
        self.assertIn(len(back[:-10]), (14, 15))  # 1.0 s driven + the 0.5 s before the stop
        self.assertEqual(got[-len(wd.stop_frames()):], wd.stop_frames())
        self.assertIn(simple(wd.AUTO_MODE), got)
        self.assertNotIn(simple(wd.STAND_SIT), got)
        self.assertEqual(self.dog.state, wd.WAIT)
        self.silence(3.0)
        self.assertEqual(self.out(), [], "one walk back for one link loss")

    def test_a_hiccup_in_the_pause_goes_on_driving(self):
        self.lose_the_link()
        self.out()
        self.pings(3)
        self.assertEqual(self.dog.state, wd.DRIVE)
        self.silence(3.0)
        self.assertEqual(self.out(), [])

    def test_link_back_ends_the_walk_back_at_once(self):
        self.lose_the_link()
        self.silence(1.5)
        self.out()
        self.pings(3)
        self.assertEqual(self.out()[-len(wd.stop_frames()):], wd.stop_frames())
        self.assertEqual(self.dog.state, wd.WAIT)

    def test_one_datagram_is_not_the_link(self):
        self.lose_the_link()
        self.silence(1.5)
        self.pings(1)
        self.assertEqual(self.dog.state, wd.BACK)

    def test_a_held_key_does_nothing_until_the_answer(self):
        self.lose_the_link()
        self.silence(1.5)
        self.pings(3)
        self.out()
        self.walk(1.0, vx=0.2)  # the person still holds W
        self.assertEqual(wd.ACK.unpack(self.sock.sent[-1][0])[3], wd.WAIT)  # the last ack says so
        self.assertEqual(self.out(), [])
        self.step(wd.RESUME)
        self.assertEqual(self.dog.state, wd.DRIVE)
        self.walk(0.1, vx=0.2)
        self.assertEqual(triples(self.out()), [(0.2, 0.0, 0.0)])

    def test_another_laptop_can_bring_the_link_back(self):
        self.lose_the_link()
        self.silence(2.5)  # the first client has been silent past client_hold_s
        self.pings(3, sender=("10.0.0.3", 6000))
        self.assertEqual(self.dog.state, wd.WAIT)
        self.assertEqual(self.dog.client, ("10.0.0.3", 6000))
```

- [ ] **Step 2: Run them, see them fail** (`AttributeError: module 'medbot_watchdog' has no attribute 'BACK'`)

- [ ] **Step 3: Implement the states in `Watchdog.tick()` and `Watchdog.on_datagram()`**

- [ ] **Step 4: Add to `tests/test_watchdog.py`: the watchdog's drive frames are medbot's**

```python
def test_watchdog_drive_frames_are_medbots():
    sent = []

    class Recorder(Lite3Link):
        def _write(self, datagrams):
            sent.extend(datagrams)
            return True

    Recorder("127.0.0.1", 9, FullStick(0.3, 0.15, 0.5), auto_mode=True).send(0.5, -0.5, 0.5)
    assert wd.drive_frames(1, 0.15, -0.075, -0.25) == sent  # yaw in its wire sign
```

- [ ] **Step 5: Run everything**

Run: `python3 -m unittest onboard/test_watchdog.py -v && uv run pytest -q` → all pass.

- [ ] **Step 6: Commit**

`git commit -m "feat(watchdog): walk back after a link loss, then wait for the person"`

---

### Task 3: Look for connection, and the options on the command line

**Files:**
- Modify: `onboard/medbot_watchdog.py`
- Test: `onboard/test_watchdog.py`, `tests/test_watchdog.py`

**Interfaces:**
- Consumes: the states from Task 2.
- Produces: `PROBE_CMD = struct.Struct("<8sdddd")`: `b"MBWDprob", vx, vy, yaw (wire sign), seconds`.
- Produces: options `--walk-back`, `--record-s 10`, `--pause-ms 2000`, `--probe-max-s 10`.

**The state:**

```
WAIT   PROBE_CMD → PROBE.  Speeds clamped to the limits, seconds to probe_max_s.
       Not finite, all speeds zero, or seconds <= 0 → dropped.  In any other state → dropped.
PROBE  every 0.1 s: send drive_frames, record the sample.  Pings do not end it.
       a velocity or a mode frame from medbot → stop → DRIVE, then handle that frame as usual
       silence > timeout_s → "lost".    lost, then link back → stop → DRIVE  (found it)
       time up, never lost → stop → DRIVE
       time up, lost       → stop → BACK over this probe's samples only → WAIT
```

- [ ] **Step 1: Write the failing tests**

```python
def probe(vx=0.0, vy=0.0, yaw=0.0, seconds=2.0):
    return wd.PROBE_CMD.pack(b"MBWDprob", vx, vy, yaw, seconds)


class ProbeTest(Rig):
    def wait_for_an_answer(self):
        self.walk(1.0, vx=0.2)
        self.silence(2.0)
        self.pings(3)
        self.assertEqual(self.dog.state, wd.WAIT)
        self.out()

    def test_no_link_at_the_end_it_comes_back(self):
        self.wait_for_an_answer()
        self.step(probe(vx=0.2, seconds=2.0))
        self.silence(2.0)
        fwd = triples(self.out())
        self.assertEqual(set(fwd), {(0.2, 0.0, 0.0), (0.0, 0.0, 0.0)})  # the walk, then the stop
        self.silence(4.0)
        back = [t for t in triples(self.out()) if t != (0.0, 0.0, 0.0)]
        self.assertEqual(set(back), {(-0.2, 0.0, 0.0)})
        self.assertEqual(len(back), len([t for t in fwd if t != (0.0, 0.0, 0.0)]))
        self.assertTrue(19 <= len(back) <= 21)
        self.assertEqual(self.dog.state, wd.WAIT)

    def test_finding_the_link_ends_it(self):
        self.wait_for_an_answer()
        self.step(probe(vx=0.2, seconds=5.0))
        self.silence(1.0)
        self.pings(3)
        self.assertEqual(self.dog.state, wd.DRIVE)
        self.assertEqual(self.out()[-len(wd.stop_frames()):], wd.stop_frames())

    def test_time_up_with_the_link_never_lost(self):
        self.wait_for_an_answer()
        self.step(probe(vx=0.2, seconds=1.0))
        self.pings(15)
        self.assertEqual(self.dog.state, wd.DRIVE)
        self.silence(3.0)
        self.assertEqual([t for t in triples(self.out()) if t[0] < 0], [], "no walk back")

    def test_the_person_takes_over(self):
        self.wait_for_an_answer()
        self.step(probe(vx=0.2, seconds=5.0))
        self.out()
        self.walk(0.1, yaw=0.3)
        self.assertEqual(self.dog.state, wd.DRIVE)
        self.assertEqual(triples(self.out())[-1], (0.0, 0.0, 0.3))

    def test_clamped(self):
        self.wait_for_an_answer()
        self.step(probe(vx=5.0, seconds=60.0))
        self.assertEqual(triples(self.out())[0], (0.6, 0.0, 0.0))
        self.silence(11.0)
        self.assertNotEqual(self.dog.state, wd.PROBE)

    def test_broken_or_out_of_place_is_dropped(self):
        self.step(probe(vx=0.2))  # in DRIVE
        self.assertEqual(self.out(), [])
        self.wait_for_an_answer()
        for bad in (probe(vx=float("nan")), probe(), probe(vx=0.2, seconds=0.0), probe(vx=0.2, seconds=-1.0)):
            self.step(bad)
        self.assertEqual(self.out(), [])
        self.assertEqual(self.dog.state, wd.WAIT)
```

- [ ] **Step 2: Run, see them fail. Step 3: implement `PROBE` and the four options in `main()`.**

- [ ] **Step 4: Add to `tests/test_watchdog.py`: the laptop dies while walking, with `--walk-back`**

Copy `test_kill_9_medbot_while_walking_the_watchdog_stops_the_robot`, start the watchdog with `--walk-back --pause-ms 300`, and assert after the kill, in this order: the stop frames within 0.8 s; then no frame for at least 0.25 s; then a velocity frame equal to `wd.VELOCITY.pack(wd.VX, 8, 1, -0.15)`; then the stop frames again within 3 s.

- [ ] **Step 5: Run everything, then update `onboard/README.md`**

Add the states, the four options and "off unless `--walk-back`" to "What it does". Keep the status line: built and tested on the laptop, not on the robot.

- [ ] **Step 6: Commit**

`git commit -m "feat(watchdog): look for connection for a set time, come back if there is none"`

---

### Task 4: The simulator

**Files:**
- Create: `src/medbot/sim.py`, `tests/test_walk_back_sim.py`, `scripts/walk-back-sweep.py`

**Interfaces:**
- Consumes: the watchdog from Tasks 1 to 3, loaded from `onboard/medbot_watchdog.py` by path (as `tests/test_watchdog.py` does).
- Produces, in `src/medbot/sim.py`:

```python
@dataclass
class Floor:
    """A robot on a flat floor. It holds the last speed it was given, like the controller."""
    x: float = 0.0; y: float = 0.0; heading: float = 0.0
    lag_s: float = 0.0       # how slowly the real speed follows the asked one
    back_gain: float = 1.0   # the part of a backward speed the robot really does
    yaw_drift: float = 0.0   # rad/s it turns by itself while it moves
    noise: float = 0.0       # spread of each speed, as a part of it
    seed: int = 0
    def command(self, vx: float, vy: float, yaw: float) -> None: ...   # m/s, rad/s, yaw positive to the left
    def step(self, dt: float) -> None: ...

class SimRun:
    """The real watchdog, a Floor, and a laptop that is heard only inside the coverage."""
    def __init__(self, floor: Floor, covered: Callable[[float, float], bool], **watchdog_options): ...
    dog: Watchdog            # walk_back=True unless told otherwise
    floor: Floor
    cut: bool                # True: the laptop is gone, wherever the robot is
    acked_state: int | None  # the state in the last ack that reached the laptop
    def drive(self, seconds: float, vx: float = 0.0, vy: float = 0.0, yaw: float = 0.0) -> None: ...  # the laptop holds this speed
    def idle(self, seconds: float) -> None: ...     # the laptop pings every 0.2 s
    def send(self, datagram: bytes) -> None: ...    # e.g. RESUME, a PROBE_CMD
```

Time moves in 0.02 s steps on a fake clock: the laptop's datagrams (ten times a second while driving, built with `medbot.lite3.command` and `simple`), then `dog.tick()`, then `floor.step(0.02)`. A datagram to the watchdog and an ack to the laptop both pass only when `covered(floor.x, floor.y)` and not `cut`.

- [ ] **Step 1: Write the failing tests in `tests/test_walk_back_sim.py`**

```python
import math
from medbot.sim import Floor, SimRun, wd   # wd: the watchdog module, loaded by sim.py

EDGE = 2.0
def inside(x, y): return x < EDGE                       # a wall of no signal at 2 m
def strip(x, y): return x < EDGE or x > EDGE + 1.0       # a dead strip 1 m wide

def test_walks_out_of_coverage_and_gets_back():
    run = SimRun(Floor(), inside)
    run.drive(12.0, vx=0.3)                  # would reach 3.6 m
    assert run.floor.x < EDGE and run.dog.state == wd.WAIT and run.acked_state == wd.WAIT

def test_a_held_key_does_not_send_it_back_out():
    run = SimRun(Floor(), inside)
    run.drive(30.0, vx=0.3)                  # W held the whole time
    assert run.floor.x < EDGE and run.dog.stops == 2   # the loss, the end of the walk back

def test_the_laptop_dies_it_retraces_a_curve():
    run = SimRun(Floor(), lambda x, y: True)
    run.drive(6.0, vx=0.3, yaw=0.3)
    run.cut = True
    run.idle(20.0)
    assert math.hypot(run.floor.x, run.floor.y) < 0.1 and abs(run.floor.heading) < 0.1   # after about 2 m of path

def test_look_for_connection_crosses_a_dead_strip():
    run = SimRun(Floor(), strip)
    run.drive(12.0, vx=0.3)
    run.send(wd.PROBE_CMD.pack(b"MBWDprob", 0.3, 0.0, 0.0, 5.0))
    run.idle(8.0)
    assert run.floor.x > EDGE + 1.0 and run.dog.state == wd.DRIVE

def test_look_for_connection_in_a_dead_end_comes_back():
    run = SimRun(Floor(), inside)
    run.drive(12.0, vx=0.3)
    run.send(wd.PROBE_CMD.pack(b"MBWDprob", 0.3, 0.0, 0.0, 5.0))
    run.idle(15.0)
    assert run.floor.x < EDGE and run.dog.state == wd.WAIT

def test_an_imperfect_robot_still_gets_back():
    ok = 0
    for seed in range(200):
        run = SimRun(Floor(lag_s=0.3, back_gain=0.8, yaw_drift=0.05, noise=0.1, seed=seed), inside)
        run.drive(12.0, vx=0.3)
        run.idle(15.0)
        ok += run.floor.x < EDGE
    assert ok >= 190
```

- [ ] **Step 2: Run, see them fail** (`ModuleNotFoundError: No module named 'medbot.sim'`)

- [ ] **Step 3: Implement `src/medbot/sim.py`**

`Floor.step`: the real speed moves toward the asked one with `lag_s` (first order; none when 0), a negative `vx` is multiplied by `back_gain`, `yaw_drift` is added while any speed is not zero, and each speed is multiplied by `1 + gauss(0, noise)` from `random.Random(seed)`. Then turn the body speed by `heading` and add it to `x`, `y`.

- [ ] **Step 4: Run** `uv run pytest tests/test_walk_back_sim.py -v` → 6 pass, in a few seconds.

- [ ] **Step 5: Write `scripts/walk-back-sweep.py`**

For each `back_gain` in (1.0, 0.8, 0.6), `yaw_drift` in (0, 0.05, 0.1, 0.2) and `lag_s` in (0, 0.3): 100 seeds of `test_walks_out_of_coverage_and_gets_back`'s run with `noise=0.1`. Print one line each: the part of runs that ended inside the coverage, and the worst distance left outside. Options `--record-s`, `--pause-ms`, `--speed` to try other values.

Run: `uv run scripts/walk-back-sweep.py` → a table of 24 lines. Put the table in the PR.

- [ ] **Step 6: Commit**

`git commit -m "test: simulate link loss and the walk back on a flat floor"`

---

### Task 5: medbot knows the watchdog's state

**Files:**
- Modify: `src/medbot/lite3.py`, `src/medbot/drive.py`, `src/medbot/app.py`
- Create: `tests/test_recovery.py`

**Interfaces:**
- Consumes: the ack layout, `RESUME` and `PROBE_CMD` from Tasks 2 and 3.
- Produces, in `lite3.py`: `DRIVE, BACK, WAIT, PROBE = 0, 1, 2, 3`; `Lite3Link.robot_state: int | None` (from the last ack); `Lite3Link.heard_within(seconds: float) -> bool`; `Lite3Link.resume() -> bool`; `Lite3Link.probe(vx: float, vy: float, yaw: float, seconds: float) -> bool` (sticks -1 to 1, turned into speeds like `send`); `Lite3Link.quality -> float | None` (acks received / datagrams sent in the last 2 s; `None` without the relay or with fewer than 5 sent).
- Produces, in `drive.py`: `class NotWaiting(Exception)`; `Driver.resume() -> bool`; `Driver.probe(vx, vy, seconds) -> bool` (sticks through `_stick`, `seconds` from 1 to 10, else `ValueError`). Both raise `NotWaiting` unless `link.robot_state == WAIT`.
- Produces, in `app.py`: `"recovery": {"state": "drive" | "back" | "wait" | "probe" | None, "quality": float | None}` in `/api/status`; `POST /api/recovery/resume`; `POST /api/recovery/probe` with JSON `{"vx": …, "vy": …, "seconds": …}`. Both behind `guard`; 409 for `NotWaiting`, 400 for bad numbers; the answer is `{"sent": bool, "error": …}` like `/api/stop`.

**Rules for `Driver.command` with the relay:**
- no ack within 0.5 s → refuse, `last_error = "the watchdog on the robot does not answer"`;
- `robot_state` is not `DRIVE` → refuse, `last_error = "the robot waits for your answer"`;
- refused while `moving` → send the stop first.

`Driver._watch` pings every 0.2 s. With the relay it also reads the acks on every tick (`link.heard`): an ack counts from when it is read, so it must be read at once.

- [ ] **Step 1: Write the failing tests in `tests/test_recovery.py`**

```python
class FakeRelay:
    """A watchdog that only acks, with the state the test sets."""
    def __init__(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0)); self.sock.settimeout(0.05)
        self.link = Lite3Link("127.0.0.1", self.sock.getsockname()[1], FullStick(0.3, 0.15, 0.5), auto_mode=True, relay=True)
        self.count = 0
    def answer(self, state) -> list[bytes]:
        """Ack everything that came, and return it."""
        got = []
        while True:
            try: data, sender = self.sock.recvfrom(64)
            except TimeoutError: return got
            got.append(data); self.count += 1
            self.sock.sendto(ACK.pack(ACK_MAGIC, 2, 0, state, self.count), sender)

@pytest.fixture
def relay():
    r = FakeRelay()
    yield r
    r.sock.close(); r.link.close()

def driver(relay, state=DRIVE):
    d = Driver(relay.link); me = object(); d.take(me)
    relay.link.ping(); relay.answer(state)
    return d, me

def test_drives_when_the_watchdog_answers(relay):
    d, me = driver(relay)
    assert d.command(me, 1, 0, 0) is True

def test_refuses_when_the_watchdog_never_answered(relay):
    d = Driver(relay.link); me = object(); d.take(me)
    assert d.command(me, 1, 0, 0) is False
    assert "does not answer" in relay.link.last_error and relay.answer(DRIVE) == []

def test_stops_and_refuses_when_the_acks_stop(relay):
    d, me = driver(relay)
    d.command(me, 1, 0, 0); relay.answer(DRIVE)
    assert relay.link.heard_within(0.5)   # reads the acks now; none come after this
    time.sleep(0.6)
    assert d.command(me, 1, 0, 0) is False and not d.moving
    assert relay.answer(DRIVE) == command(0.0, 0.0, 0.0) * 3 + [simple(MANUAL_MODE)]

def test_refuses_while_the_robot_waits_for_an_answer(relay):
    d, me = driver(relay, WAIT)
    assert d.command(me, 1, 0, 0) is False and "waits for your answer" in relay.link.last_error

def test_resume_and_probe_reach_the_watchdog(relay):
    d, me = driver(relay, WAIT)
    assert d.resume() and d.probe(1, 0, 5)
    assert relay.answer(WAIT) == [b"MBWDresu", struct.pack("<8sdddd", b"MBWDprob", 0.3, 0.0, -0.0, 5.0)]

def test_answers_are_refused_when_nothing_was_asked(relay):
    d, me = driver(relay, DRIVE)
    with pytest.raises(NotWaiting): d.resume()
    with pytest.raises(NotWaiting): d.probe(1, 0, 5)
    with pytest.raises(ValueError): driver(relay, WAIT)[0].probe(1, 0, 60)

def test_status_and_endpoints(relay):
    app = create_app(relay.link, "rtsp://127.0.0.1:1/none", 8000, spawn_video=False)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        assert client.post("/api/recovery/probe", json={"vx": 1, "vy": 0, "seconds": 5}, headers={"Origin": "https://evil.example"}).status_code == 403
        assert client.post("/api/recovery/resume").status_code == 409
        relay.answer(WAIT); time.sleep(0.3); relay.answer(WAIT)   # the pings get WAIT acks
        assert client.get("/api/status").json()["recovery"]["state"] == "wait"
        assert client.post("/api/recovery/resume").json()["sent"] is True
```

- [ ] **Step 2: Run, see them fail. Step 3: implement. Step 4: `uv run pytest -q` → all pass,** including the two `kill -9` tests (their first command may be refused; four more follow).

- [ ] **Step 5: Commit**

`git commit -m "feat: medbot follows the watchdog's state and stops driving into silence"`

---

### Task 6: A simulated robot you can drive from the real page

**Files:**
- Modify: `scripts/fake-robot.py`, `src/medbot/sim.py`
- Create: `scripts/staged-link-loss.py`

**Interfaces:**
- Consumes: `Floor` from Task 4, the watchdog, medbot's `--relay`.
- Produces: `uv run scripts/fake-robot.py --floor [--edge 2.0] [--strip 0]`, and a picture of the floor at `http://127.0.0.1:8001`. `--strip 1` makes the dead zone a strip 1 m wide after the edge, with coverage again behind it; 0 means everything past the edge is dead.

With `--floor` the script is the robot's computer and the controller in one: it runs the watchdog (with `walk_back=True`) on UDP `127.0.0.1:43990` in its own loop, in real time. A datagram from medbot goes to `dog.on_datagram` only when the `Floor` is inside the coverage; an ack leaves only then too. What the watchdog sends to the controller moves the `Floor` and is printed as today. A thread serves one page on port 8001 (`http.server`): a canvas with the coverage edge, the track, the robot and the watchdog's state, from `/pose.json` five times a second.

- [ ] **Step 1: Implement `--floor`.** Without it the script works as today. Put the loop in `src/medbot/sim.py` as `run_floor(listen, covered, forward=None, picture_port=8001)`, so the staged version below uses the same one.

- [ ] **Step 2: Try it by hand**

```bash
uv run scripts/fake-robot.py --floor                                                          # terminal 1
uv run medbot --host 127.0.0.1 --relay 127.0.0.1:43990 --camera rtsp://127.0.0.1:8554/fake   # terminal 2
```

Open `http://127.0.0.1:8000` and `http://127.0.0.1:8001`. Hold W. Expected on the floor picture: the robot crosses the edge, stops, waits 2 s, walks back, and stops as soon as it is inside again. Expected on the medbot page: "watchdog silent", then "Command not sent: the robot waits for your answer".

- [ ] **Step 3: Write `scripts/staged-link-loss.py`, for the real robot when the watchdog cannot run on it**

`uv run scripts/staged-link-loss.py [--robot 192.168.2.1:43893] [--edge 2.0] [--strip 0]`

The same loop with `forward` set: the watchdog runs on this laptop and what it sends goes to the real controller. The link loss is staged between medbot and the watchdog, both on this laptop; the real wifi to the robot stays up. Two ways to stage it:
- the edge: the `Floor` follows the commands that were passed on, as a guess of where the robot is. Past `--edge` metres from the start, medbot's datagrams are dropped. Put tape on the floor at that distance;
- Enter in the script's terminal: cuts the link, and Enter again brings it back.

Like `silence-test.py`, it asks "Robot on a stand, legs free, a person at the pad? Type 'yes'" before it starts, and it refuses to forward when this laptop is not on the robot's network (`source_for` from `lite3.py`). A person runs it, never an agent. Try it against `scripts/fake-robot.py` first: `--robot 127.0.0.1:43893`.

- [ ] **Step 4: Commit**

`git commit -m "feat: a floor with a coverage edge to watch the walk back, simulated or staged on the robot"`

---

### Task 7: The page asks the person

**Before you start:** ask iwosmu for `src/medbot/static/` (one owner at a time).

**Files:**
- Modify: `src/medbot/static/index.html`, `app.js`, `style.css`

**Interfaces:**
- Consumes: `recovery` in `/api/status`, `POST /api/recovery/resume`, `POST /api/recovery/probe` from Task 5.

**What the page does:**
- `recovery.state` is `wait`: let go of every held key (`clearHeld()`), disable the pad, and show a panel above it: *"The robot lost the connection here and walked back. What now?"* with **Stay in teleop** and **Look for connection** → **Forward / Back / Left / Right**, and the line *"It walks for 5 s. If it finds no connection, it comes back by itself."*
- A direction posts `{"vx", "vy", "seconds": 5}` with the Speed slider's part as the stick value. **Stay in teleop** posts resume. The panel goes when the state is `drive` again.
- `recovery.state` is `probe` or `back`: the link pill says "looking for connection" or "walking back". STOP and Space stay active in every state.
- `recovery.quality` under 0.7: the link pill says "weak link" in the `bad` colour. This is the early warning.
- The watchdog is silent while a key is held: `clearHeld()`.

- [ ] **Step 1: Implement.**

- [ ] **Step 2: Check by hand against Task 6's setup, in Chrome**

| Do | Must see |
|---|---|
| Hold W across the edge | the robot walks back; the panel appears; W does nothing |
| Keep W held the whole time | the robot does not leave again |
| **Stay in teleop** | the panel goes; W works |
| Lose the link again, **Forward** | the robot walks 5 s past the edge, comes back; the panel appears again |
| During "looking for connection", press Space | the robot stops at once |
| Start the fake robot again with `--strip 1`, lose the link, **Forward** | "Look for connection" ends on the far side of the strip; W works there |

- [ ] **Step 3: Commit**

`git commit -m "feat(page): ask the person what to do after a link loss"`

---

### Task 8: Link events for the database

**Files:**
- Create: `src/medbot/events.py`
- Modify: `src/medbot/drive.py`, `src/medbot/__main__.py`
- Test: `tests/test_recovery.py`

**Interfaces:**
- Produces: `Events(path: Path | None)`, `Events.write(event: str, **fields) -> None`: one JSON line `{"t": <unix time>, "event": …, …}` appended to `path`, and a `log.info` line. With `path=None`, the log line only.
- Produces: option `--events FILE`.
- Produces: `Driver(link, deadman_s=0.3, tick_s=0.05, events=None)` and `create_app(…, events=None)`.
- `Driver._watch` writes on each change: `link-silent`, `link-heard`, and `robot-state` with `{"state": "back" | "wait" | "probe" | "drive"}`. It starts from "silent" and "drive", so a normal start writes one `link-heard` and nothing else.

This is the hand-over to #12: Tymon's ClickHouse writer reads this file or replaces `Events`. Tell him the three event names.

- [ ] **Step 1: Write the failing test**

```python
async def test_link_events_are_written(relay, tmp_path):
    d = Driver(relay.link, tick_s=0.02, events=Events(tmp_path / "e.jsonl"))
    d.start()
    await asyncio.sleep(0.1); relay.answer(DRIVE); await asyncio.sleep(0.1)
    await asyncio.sleep(1.7)                       # no acks: ACK_FRESH_S is 1.5
    relay.answer(WAIT); await asyncio.sleep(0.1)
    await d.close()
    lines = [json.loads(line) for line in (tmp_path / "e.jsonl").read_text().splitlines()]
    assert [e["event"] for e in lines] == ["link-heard", "link-silent", "link-heard", "robot-state"]
    assert lines[-1]["state"] == "wait"
```

- [ ] **Step 2: Run, see it fail. Step 3: implement. Step 4: `uv run pytest -q`. Step 5: commit** `feat: write link events to a file`.

---

### Task 9: Docs and the pull request

- [ ] `README.md`: the watchdog bullet in "How it works", the new options, `fake-robot.py --floor`, the new files in "Layout", the test count. What was seen, and that all of it was on the stand-in.
- [ ] `docs/PLAN.md` section 2: a row for #11 with its state and evidence.
- [ ] Comment on #11: what is built, what is not (Part B).
- [ ] `uv run pytest` and `python3 -m unittest onboard/test_watchdog.py`, then push and open a PR for iwosmu with the sweep table from Task 4.

---

# Part B: at the robot

A person runs every step. Another person stands at the robot with the vendor's pad. The robot is on a stand, legs free, until a step says "floor". Write each result in the issue it belongs to. Do not write the login anywhere in the repo or the issues.

**The login to the robot's own computer (an NVIDIA Jetson) is back (2026-11-28).** So the watchdog can go where it belongs, and a real wifi loss can be handled. The staged version on the laptop (`scripts/staged-link-loss.py`, Task 6) stays as the fallback, and for showing the walk back before B6 is done. Say which one it was, every time: in the README, in the issue and in the demo video.

Nothing is installed on the robot without the user's go-ahead. Leave the vendor's services alone.

- [ ] **B1: What does the robot do when commands just stop? (#2)** `uv run scripts/silence-test.py`, direct, no watchdog. Write down how long the legs keep walking and whether the pad works after. This is what protects the robot whenever the watchdog is not running, and it answers Review Focus 5.
- [ ] **B2: Look at the Jetson, read only. (#2)** Log in and run: `hostname; python3 --version; ip -br addr; ip route; ss -ulnp; systemctl is-system-running; df -h ~`. And `sudo iptables -t nat -L -n` if sudo is there. Find out: which machine `192.168.2.1` is; how port 43893 reaches the controller (`192.168.1.120` in the vendor's documents); that `ping -c 2 192.168.1.120` answers from the Jetson; that UDP port 43990 is free; the Python version (the watchdog needs 3.6 or newer).
- [ ] **B3: Copy and test, nothing started yet. (#2)** `scp onboard/medbot_watchdog.py onboard/test_watchdog.py <user>@<jetson>:~/medbot/`, then on the Jetson `cd ~/medbot && python3 -m unittest test_watchdog.py`. All tests must pass there: it is the first run on the robot's own Python.
- [ ] **B4: The watchdog by hand, without `--walk-back`. (#2)** On the Jetson: `python3 medbot_watchdog.py --controller <controller>:43893` (the address from B2). On the laptop: `uv run medbot --relay <jetson>:43990`. The page must show "watchdog hears us". Hold W on the stand: the legs walk. Let go: they stop.
- [ ] **B5: Silence through the watchdog. (#2)** `uv run scripts/silence-test.py --relay <jetson>:43990`: the legs stop about 0.5 s after "SILENT NOW". Then on the floor: walk, switch the laptop's wifi off, the robot stops within 1 s. This closes #2.
- [ ] **B6: The walk back, on the stand. (#11)** Start the watchdog with `--walk-back`. Hold W for 3 s, switch the laptop's wifi off. Must see: stop, 2 s of nothing, the legs walk backwards for about 3.5 s, stop. Again, and switch the wifi back on while it walks back: it must stop at once, and the page asks. Then: during a walk back, take the robot with the vendor's pad. Write down whether the pad wins (Review Focus 4). Also write down whether the robot minds the watchdog's own heartbeat numbers.
  - **Measured on Cerber on 2026-11-28, on the floor, with a staged cut over Tailscale** (the watchdog on the motion computer, medbot on the laptop with `--relay` through Tailscale and a forwarding rule on the Jetson; the cut dropped the relay's datagrams on the Jetson, both ways; the camera and the odometry stayed up; not a real wifi loss). Branch head 7c0d2ed, the old walk back (0.3 m/s, one go).
    - Without `--walk-back`, driving at 0.18 m/s: the robot stood still about 0.4 s after the cut, 5 cm past the cut point. The watchdog: "no velocity ... for 508 ms while walking".
    - With `--walk-back`: the stop within about 0.7 s (8 cm), the pause, the walk back from 3.0 s after the cut for 10.3 s (the whole record), straight (0.2 degrees of heading), then "walked back all of the record, still no link", the state wait, and the page asked.
    - **The fault: 3.34 m back after 2.47 m forward in the record, 0.87 m (35 %) too far**, onto floor it had not walked. Back at 0.325 m/s on average, forward at 0.247 m/s. From the leg odometry: backwards the robot covered 1.14 (walk back) to 1.20 (teleop) times the ground asked at 0.3 m/s; and over Tailscale the link stuttered, the watchdog stopped the robot four times on the way out ("the link is back before the walk back: driving goes on"), so the record held speed the robot did not walk.
    - The fix (branch `feat/11-walk-back-legs`): slower (0.15 m/s), in legs of 1 m with a 5 s listen, a backward gain of 1.25, and a record of what the robot can have walked. See onboard/README.md. Not yet on Cerber.
    - Not tried yet: the link back during a walk back, the vendor's pad during a walk back, the heartbeat numbers.
- [ ] **B7: The walk back, on the floor. (#11)** Tape a mark at the start. Walk straight 3 s, cut the wifi, measure how far from the mark the robot ends. The same with a curve, and with 10 s. Measure how much the robot turns by itself on a straight walk (degrees after 10 s). Put the numbers into `scripts/walk-back-sweep.py`'s knobs (`back_gain`, `yaw_drift`).
  - **First numbers, 2026-11-28, staged cut over Tailscale, one run (see B6):** back_gain 1.14-1.20 at 0.3 m/s; yaw drift about 0 (0.2 degrees over a 3.3 m straight walk back). The robot's speed follows a command in about 0.25-0.3 s from standing; it stops in about 0.3-0.4 s. The watchdog's defaults (`--back-gain 1.25`, `--ramp-ms 300`) come from these. Still to measure: the gain at 0.15 m/s, the walk back with legs (end against the mark), a curve.
- [ ] **B8: A real dead spot. (#11)** Walk the robot to where the wifi ends in our building. Must see: it walks back only as far as it needs, stops, and the page asks. "Look for connection" only if B7's turn is under 0.05 rad/s (3 degrees a second), once, with a clear floor ahead.
- [ ] **B9: Start at boot. (#2)** A systemd unit, only after B5 passed. `--walk-back` goes into it only after B7.

- [ ] **B10: The walk back by leg odometry. (#11, #14)** Only after B6 and B7 by the velocity record. The steps are in onboard/README.md ("To check on Cerber"): the bridge's rates and latency, the odometry's scale walking forwards and backwards at 0.15 and 0.3 m/s against a tape, its yaw after a turn on the spot (and the IMU's), what `/leg_odom2` does at sit, stand-up and power-up (a reset to 0? its z lying down?), then the walk back with `--odom-link` against the tape mark, straight and on a curve, and the bridge pulled in the middle of one.

**If the Jetson cannot be used after all** (B2 shows it cannot reach the controller, or its Python is too old): the staged version. `uv run scripts/staged-link-loss.py` and `uv run medbot --relay 127.0.0.1:43990`; the loss is staged past a tape line (`--edge`) or with Enter. #2 cannot be closed that way.

## Open after this plan

- In the shared space (issue #32, 2026-11-28): `scripts/fake-robot.py --floor --space spaces/space-v1` puts the floor in the space's closed map, with the twin's signal model for the link. At the twin's -88 dBm the link is never lost in space-v1 (-77 dBm at worst); with `--lost-dbm -50` the walk back works there, in simulation only. Which dBm the real link is lost at is open (Part B).

- The walk back stops as soon as the link is back, so the robot stands right at the edge of the coverage. If B7 shows the link flapping there, let it walk back about 1 s more.
- The record is by time, not by position. A map position (#1) would make the way back exact in the building's frame. **The leg odometry is built (2026-11-29, `--odom-link`, see "The walk back by leg odometry" below); it has not run on Cerber.**
- What the passer-by's control shows while the link is lost (#8).
- Signal strength on the robot's computer as a better early warning than the ack count (after B2).

## The walk back by leg odometry (`--odom-link`, 2026-11-29, issues #11, #14)

**Why.** On Cerber (B6, 2026-11-28) the walk back went 3.34 m after 2.47 m forward: the watchdog replays the velocities it was asked for, and backwards the robot covers 1.14-1.20 times the ground asked. `--back-gain 1.25` is a patch measured on one floor at one speed. The robot measures its own movement: `/leg_odom2` (odom → base_link, about 80 Hz) and `/imu/data`, ROS 2 on the Jetson (192.168.5.100). The watchdog runs on the motion computer (192.168.2.1, Python 3.8, no ROS).

**What was built.**

| Part | What |
|---|---|
| `onboard/odom_bridge.py` | On the Jetson, in the ROS 2 environment. Subscribes only. Sends the pose to the watchdog on the inner network: UDP 43992, 56 bytes, magic `MBWDodom` v1 (flags, seq, stamp, x, y, z, yaw), 25 a second, only when the odometry sent something new. `--yaw imu` for the IMU's yaw in the odom frame. `medbot-odom-bridge.service`, not installed. |
| watchdog `--odom-link` | Off by default (needs `--walk-back`). With fresh odometry each record step also holds the measured pose where it ended (the path, in step with the record). The walk back steers along the path to where the record began, never past it (2 cm, or as soon as it is past), in legs of measured ground with the listens, at most `--back-mps` of measured ground; the gain is measured, `--back-gain` is not used. |
| Fallback | Odometry stale (> 300 ms, ASSUMED), silent > 1 s, jumping (0.2 m + 1 m/s or 0.5 rad + 2 rad/s between readings, ASSUMED) or restarted while the record was made: the velocity record's walk back, exactly as without `--odom-link`. Mid-walk too: the rest by the velocity record. No progress for 6 s in a leg: it ends there and waits. |
| Dropped record | medbot's stand/sit passed on, or z lower than at the record's start by 0.15 m (ASSUMED): the robot lay down or got up. |
| Log | "the walk back by odometry: ..." or "the walk back by the velocity record: <why>", and at the end of each leg the gain it measured. |
| Simulation | `medbot.sim.Floor` keeps a leg odometry (true movement; `odom_scale`, `odom_yaw_drift`, `odom_noise`), `SimRun(odom_hz=, odom_delay_s=)` feeds it; `scripts/walk-back-odom.py` prints where each walk back ends for robots with a back gain and a lag, by the velocity record (watchdog gain 1.0 and 1.25) and by odometry; `scripts/fake-robot.py --floor --odom` and the panel's link-loss card ("By leg odometry") show it live. |

**Guessed, to be measured (B10):** the odometry's scale and yaw while walking, its latency (300 ms stale limit), what it does at stand-up and power-up (frame reset, z), and whether the bridge reaches the motion computer from inside the ROS container. The simulated odometry measures the body's true movement; the real one slips.

**Not seen run.** Per the task's rules nothing was run here (no tests, no simulation runs): the code was checked by reading and `py_compile`. `scripts/walk-back-odom.py` is there to show the numbers; its table is not in this document yet.
