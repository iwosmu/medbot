#!/bin/sh
# Put the Jetson's wifi on a building's guest wifi and open its sign-in page when it has one.
# Use: sh guest-wifi.sh PROFILE      (the profile is made once, by hand: see README.md)
# It handles one kind of sign-in page: the UniFi guest portal with no password, only "Connect"
# (accepting it accepts the wifi's terms of use: read them once in a browser first).
# Safe to run again and again (medbot-guest-wifi.timer does): it does nothing when the internet
# is open, and it leaves the hotspot alone when the guest wifi is not in range.
set -eu
PROFILE="${1:?give the name of the wifi profile}"
CHECK=http://captive.apple.com/hotspot-detect.html
SUDO=sudo; [ "$(id -u)" = 0 ] && SUDO=
if ! nmcli -t -f NAME con show --active | grep -qx "$PROFILE"; then
  ssid=$(nmcli -g 802-11-wireless.ssid con show "$PROFILE")
  nmcli -t -f SSID dev wifi list --rescan auto | grep -qxF "$ssid" || { echo "the guest wifi is not in range: nothing changed"; exit 0; }
  $SUDO nmcli --wait 40 con up "$PROFILE"
fi
out=$(curl -s -m 8 -o /dev/null -w '%{http_code} %{redirect_url}' "$CHECK" || true)
code=${out%% *}; url=${out#* }
if [ "$code" = 200 ]; then echo "internet: open"; exit 0; fi
case "$url" in
  */guest/s/*) base=${url%%\?*}; base=${base%/} ;;
  *) echo "no internet and no sign-in page that this script knows: $out"; exit 1 ;;
esac
jar=$(mktemp)
curl -s -m 10 -c "$jar" -o /dev/null "$url"
curl -s -m 15 -b "$jar" -X POST -H 'Content-Type: application/json' -H "Referer: $url" "$base/login"; echo
rm -f "$jar"
for i in 1 2 3 4 5 6; do
  [ "$(curl -s -m 6 -o /dev/null -w '%{http_code}' "$CHECK" || true)" = 200 ] && { echo "internet: open"; exit 0; }
  sleep 5
done
echo "the sign-in page answered, but the internet is still closed"; exit 1
