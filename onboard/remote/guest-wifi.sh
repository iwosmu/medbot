#!/bin/sh
# Put the Jetson's wifi on a building's guest wifi and open its sign-in page when it has one.
# Use: sh guest-wifi.sh PROFILE      (the profile is made once, by hand: see README.md)
# It handles one kind of sign-in page: the UniFi guest portal with no password, only "Connect"
# (accepting it accepts the wifi's terms of use: read them once in a browser first).
# Safe to run again and again: it does nothing when the internet is open, and it leaves the
# hotspot alone when the guest wifi is not in range.
#   PORTAL_ONLY=1  never brings the profile up, only accepts the page (for the fast watch loop:
#                  after the wifi moves to another access point the page can close the internet again)
#   QUIET=1        say nothing when all is well
set -eu
PROFILE="${1:?give the name of the wifi profile}"
CHECK=http://captive.apple.com/hotspot-detect.html
SUDO=sudo; [ "$(id -u)" = 0 ] && SUDO=
say() { [ -n "${QUIET:-}" ] || echo "$*"; }
if ! nmcli -t -f NAME con show --active | grep -qx "$PROFILE"; then
  [ -n "${PORTAL_ONLY:-}" ] && exit 0
  ssid=$(nmcli -g 802-11-wireless.ssid con show "$PROFILE")
  nmcli -t -f SSID dev wifi list --rescan auto | grep -qxF "$ssid" || { say "the guest wifi is not in range: nothing changed"; exit 0; }
  $SUDO nmcli --wait 40 con up "$PROFILE"
fi
out=$(curl -s -m 4 -o /dev/null -w '%{http_code} %{redirect_url}' "$CHECK" || true)
code=${out%% *}; url=${out#* }
if [ "$code" = 200 ]; then say "internet: open"; exit 0; fi
case "$url" in
  */guest/s/*) base=${url%%\?*}; base=${base%/} ;;
  *) say "no internet and no sign-in page that this script knows: $out"; exit 1 ;;
esac
echo "the sign-in page is back: accepting it"
jar=$(mktemp)
curl -s -m 6 -c "$jar" -o /dev/null "$url"
curl -s -m 8 -b "$jar" -X POST -H 'Content-Type: application/json' -H "Referer: $url" "$base/login"; echo
rm -f "$jar"
for i in 1 2 3 4 5 6 7 8 9 10; do
  [ "$(curl -s -m 4 -o /dev/null -w '%{http_code}' "$CHECK" || true)" = 200 ] && { echo "internet: open"; exit 0; }
  sleep 2
done
echo "the sign-in page answered, but the internet is still closed"; exit 1
