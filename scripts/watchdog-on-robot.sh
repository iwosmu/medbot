#!/usr/bin/env bash
# Run medbot's watchdog on Cerber's motion computer, by hand, over SSH.
#
#   scripts/watchdog-on-robot.sh start --key-file relay.key --allow-from 192.168.5.100
#                                                    # stop-only: stops the robot when medbot goes silent
#   scripts/watchdog-on-robot.sh start --key-file relay.key --allow-from 192.168.5.100 --walk-back
#                                                    # also walks back after a lost link (issue #11)
#   scripts/watchdog-on-robot.sh status
#   scripts/watchdog-on-robot.sh log                 # copy the watchdog's log to this laptop
#   scripts/watchdog-on-robot.sh stop
#   scripts/watchdog-on-robot.sh camera              # the robot's camera answers 404: start its sender again
#
# Then, on this laptop:   MEDBOT_RELAY_KEY_FILE=~/.config/medbot/relay.key uv run medbot --relay 192.168.2.1:43990
#
# It needs a key login to the robot (ssh-copy-id, once) and this laptop on the
# robot's wifi. It needs no internet. Nothing is installed: two files go to
# ~/medbot on the robot, and one process runs there until `stop` or until the
# robot is switched off. It does not start at boot. The watchdog refuses to
# start without --key-file (relay.key in ~/medbot on the robot, mode 600).
# On Cerber it runs as the user systemd unit medbot-watchdog.service since
# 2026-11-29: there, use systemctl --user stop/start, not this script.
#
# `start` copies the watchdog from this checkout, runs its tests on the robot's
# own Python, and starts it only if they pass. The watchdog keeps running when
# the wifi drops: that is its job.
#
# With --walk-back the robot walks by itself after a lost link. The first time:
# the robot on a stand, legs free. A person at the robot, always.
#
# `camera`: the vendor's camera sender stops when the robot stands up (the USB
# camera drops for a moment) and nothing starts it again. This runs the vendor's
# own pipeline again, as root (sudo asks you for the password), until the robot
# is switched off. The watchdog does not need the camera.
#
# Another robot or login:  ROBOT_SSH=user@host scripts/watchdog-on-robot.sh ...

set -euo pipefail

ROBOT_SSH="${ROBOT_SSH:-ysc@192.168.2.1}"
CONTROLLER="${CONTROLLER:-127.0.0.1:43893}"   # the motion controller runs on the same computer
DIR="medbot"
# What the watchdog's process looks like to pgrep, whatever the interpreter is called.
# The brackets keep pgrep from finding the remote shell that runs pgrep itself.
RUNS="[m]edbot_watchdog.py --controller"
HERE="$(cd "$(dirname "$0")/.." && pwd)"
SSH=(ssh -o BatchMode=yes -o ConnectTimeout=6 "$ROBOT_SSH")

usage() { sed -n '2,35p' "$0" | sed 's/^# \{0,1\}//'; exit "${1:-0}"; }

reach() {
  if ! "${SSH[@]}" true 2>/dev/null; then
    echo "Cannot log in to $ROBOT_SSH with a key." >&2
    echo "Is this laptop on the robot's wifi? Was ssh-copy-id done?" >&2
    exit 1
  fi
}

status() {
  "${SSH[@]}" "
    if pgrep -f '$RUNS' >/dev/null; then
      echo 'watchdog: RUNNING'; pgrep -af '$RUNS' | sed 's/^/  /'
    else
      echo 'watchdog: not running'
    fi
    echo 'last lines of its log:'
    tail -n 8 ~/$DIR/watchdog.log 2>/dev/null | sed 's/^/  /' || true
  "
}

cmd="${1:-}"
[ $# -gt 0 ] && shift
case "$cmd" in
  start)
    reach
    if "${SSH[@]}" "pgrep -f '$RUNS' >/dev/null"; then
      echo "The watchdog already runs on the robot. To change its options: stop, then start." >&2
      status
      exit 1
    fi
    echo "Copying the watchdog from this checkout ($(git -C "$HERE" log --oneline -1 2>/dev/null | cut -c1-60)) ..."
    "${SSH[@]}" "mkdir -p ~/$DIR"
    scp -q -o BatchMode=yes "$HERE/onboard/medbot_watchdog.py" "$HERE/onboard/test_watchdog.py" "$ROBOT_SSH:$DIR/"
    echo "Its tests on the robot's own Python ..."
    if ! tests=$("${SSH[@]}" "cd ~/$DIR && nice -n 19 python3 -m unittest test_watchdog.py 2>&1"); then
      echo "$tests" | tail -n 20
      echo "The tests FAILED on the robot: NOT started." >&2
      exit 1
    fi
    echo "$tests" | tail -n 3
    # The inner ( exec ... & ) leaves one process on the robot, with no shell around it.
    # shellcheck disable=SC2029  # the options are meant to be expanded here
    "${SSH[@]}" "cd ~/$DIR && echo \"=== start \$(date '+%F %T') options: $*\" >> watchdog.log && (exec nohup python3 medbot_watchdog.py --controller $CONTROLLER $* >> watchdog.log 2>&1 < /dev/null &) ; sleep 1.5"
    status
    if ! "${SSH[@]}" "pgrep -f '$RUNS' >/dev/null"; then
      echo "The watchdog did NOT start: see the log lines above." >&2
      exit 1
    fi
    echo
    echo "Now on this laptop:  MEDBOT_RELAY_KEY_FILE=~/.config/medbot/relay.key uv run medbot --relay ${ROBOT_SSH#*@}:43990"
    case " $* " in *" --walk-back "*) echo "WALK BACK IS ON: after a lost link the robot walks by itself. A person at the robot.";; esac
    ;;
  stop)
    reach
    # SIGTERM: the watchdog sends the stop to the robot if it walks, then ends.
    "${SSH[@]}" "pkill -TERM -f '$RUNS' || true; sleep 1; pgrep -f '$RUNS' >/dev/null && echo 'STILL RUNNING' || echo 'watchdog: stopped'"
    ;;
  status)
    reach
    status
    ;;
  log)
    reach
    out="${TMPDIR:-/tmp}/medbot-watchdog-$(date +%Y%m%d-%H%M%S).log"
    scp -q -o BatchMode=yes "$ROBOT_SSH:$DIR/watchdog.log" "$out"
    echo "The watchdog's log is in: $out"
    tail -n 25 "$out"
    ;;
  camera)
    reach
    # The vendor's own pipeline (~/rtsp_stream/push_video.sh). It must run as root: the hardware
    # encoder (/dev/mpp_service) is root's only. So sudo asks for the robot's login password here.
    # You type it; it is not stored anywhere.
    ssh -t -o ConnectTimeout=6 "$ROBOT_SSH" "
      if pgrep -x gst-launch-1.0 >/dev/null; then
        echo 'camera sender: already running'
      else
        echo 'The camera sender needs root on the robot. sudo asks for the login password of this user:'
        sudo -b nohup gst-launch-1.0 v4l2src device=/dev/video0 ! image/jpeg, width=1280, height=720, framerate=30/1 ! jpegdec ! videoconvert ! mpph264enc ! rtspclientsink location=rtsp://127.0.0.1:8554/test latency=10 >/dev/null 2>&1
        sleep 4
        if pgrep -x gst-launch-1.0 >/dev/null; then
          echo 'camera sender: started. The picture comes back on the page in a few seconds.'
        else
          echo 'camera sender: did NOT start.'
        fi
      fi
    "
    ;;
  -h|--help|help) usage 0 ;;
  *) usage 1 ;;
esac
