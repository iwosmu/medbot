#!/bin/sh
# medbot (2026-11-29): a password on the robot's camera (Aikido 1241658518). Run on the motion
# computer, as the user that owns ~/rtsp_stream (not with sudo; it calls sudo where it must).
#
#   sh robot-camera-auth.sh PASSWORD_FILE    put robot-mediamtx-paths.yml in the paths section
#   sh robot-camera-auth.sh --restore        put the newest backup back
#
# The camera's own path /test is then for this computer only (the vendor's sender and track app);
# everyone else reads /medbot as user medbot with the password in PASSWORD_FILE.
# Steps: back up mediamtx.yml, replace its paths section, check the new file with
# "./mediamtx mediamtx.yml" (the old file comes back if MediaMTX refuses it), restart
# rtsp_stream.service, then stop the gst-launch senders so their loops connect again (after a
# config change they stall).
set -eu
DIR=${RTSP_DIR:-$HOME/rtsp_stream}
HERE=$(cd "$(dirname "$0")" && pwd)
PATHS=${PATHS_FILE:-$HERE/robot-mediamtx-paths.yml}
CONF=mediamtx.yml
SERVICE=rtsp_stream.service

die() { echo "robot-camera-auth: $*" >&2; exit 1; }

restart() {
  sudo systemctl restart "$SERVICE"
  # The senders (the vendor's push_video.sh, medbot-camera.service) loop: killed, they start again
  # in about 2 s and publish to the new server. -x: the program's own name, not its loop's shell.
  sudo pkill -x gst-launch-1.0 || true
}

cd "$DIR" || die "no $DIR (set RTSP_DIR)"
[ -f "$CONF" ] || die "no $DIR/$CONF"
[ -x ./mediamtx ] || die "no $DIR/mediamtx"

if [ "${1:-}" = --restore ]; then
  last=$(ls -1t "$CONF".medbot-bak-* 2>/dev/null | head -n 1) || true
  [ -n "$last" ] || die "no backup ($CONF.medbot-bak-*) in $DIR"
  cp -p "$last" "$CONF"
  restart
  echo "robot-camera-auth: $last is back in place; $SERVICE restarted"
  exit 0
fi

[ $# -eq 1 ] || die "usage: $0 PASSWORD_FILE | --restore"
[ -f "$PATHS" ] || die "no $PATHS"
pass=$(tr -d ' \t\r\n' < "$1") || die "cannot read $1"
# Letters, digits and - . _ ~ only: the password goes into YAML here and into an RTSP URL on the
# laptop as it is. Make one with: openssl rand -hex 24 > camera.pass
printf '%s' "$pass" | grep -Eq '^[A-Za-z0-9._~-]{16,}$' || die "the password in $1: 16 or more of A-Z a-z 0-9 - . _ ~"

backup="$CONF.medbot-bak-$(date +%Y%m%d-%H%M%S)"
cp -p "$CONF" "$backup"
new="$CONF.medbot-new"
# Everything before "paths:" and after its section (the next line that starts at column 0 with a
# key), with our paths section in its place. A file with no paths section gets it at the end.
cp -p "$CONF" "$new"  # the same owner and mode; awk writes the content
awk -v paths="$PATHS" -v pass="$pass" '
  function ours(  line) {
    while ((getline line < paths) > 0) { sub(/CAMERA_PASSWORD/, pass, line); print line }
    close(paths); done = 1
  }
  /^paths:/ { skip = 1; ours(); next }
  skip && /^[A-Za-z_]/ { skip = 0 }
  !skip { print }
  END { if (!done) ours() }
' "$CONF" > "$new"
mv "$new" "$CONF"

# Check the new file. MediaMTX reads the whole file first and stops at once on an error. The
# running server holds the ports, so a good file ends in "address already in use"; with free ports
# it keeps running until the timeout (exit 124).
rc=0; out=$(timeout 5 ./mediamtx "$CONF" 2>&1) || rc=$?
if [ "$rc" -ne 124 ] && ! printf '%s' "$out" | grep -q 'address already in use'; then
  cp -p "$backup" "$CONF"
  printf '%s\n' "$out" | grep -v "$pass" >&2 || true
  die "MediaMTX refused the new file (exit $rc); $backup is back in place, nothing restarted"
fi

restart
echo "robot-camera-auth: done. Backup: $DIR/$backup. /test: this computer only; /medbot: user medbot with the password."
echo "Check from the laptop: medbot --camera-pass-file ~/.config/medbot/camera.pass ... shows the picture."
