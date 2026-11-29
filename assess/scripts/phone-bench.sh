#!/usr/bin/env bash
# Start a MediaMTX that a phone on the same network can publish its camera
# to, over HTTPS (WHIP). For the bench: see ../PHONE.md.
#
# It makes, once, in assess/certs/ (not committed): a TLS key and a
# self-signed certificate for this machine's address, and a random password
# for the user "phone". Then it prints the address to open on the phone.
set -euo pipefail

HERE="$(cd "$(dirname "$0")/.." && pwd)"
MEDIAMTX="$HERE/../.tools/mediamtx"
CERTS="$HERE/certs"
[ -x "$MEDIAMTX" ] || { echo "MediaMTX is missing: run ./scripts/get-mediamtx.sh in the repo root" >&2; exit 1; }

# This machine's address on the network the phone is on. Set PHONE_BENCH_IP to choose.
IFACE="$(route -n get default 2>/dev/null | awk '/interface:/{print $2}')"
IP="${PHONE_BENCH_IP:-$(ipconfig getifaddr "${IFACE:-en0}" 2>/dev/null || true)}"
[ -n "$IP" ] || { echo "no network address found: set PHONE_BENCH_IP" >&2; exit 1; }

mkdir -p "$CERTS"
chmod 700 "$CERTS"
if [ ! -f "$CERTS/phone-password" ]; then
    (umask 077; openssl rand -hex 12 > "$CERTS/phone-password")
fi
PASSWORD="$(cat "$CERTS/phone-password")"

# A new certificate when the address changed: the phone checks the address in it.
if [ ! -f "$CERTS/server.crt" ] || [ "$(cat "$CERTS/server.ip" 2>/dev/null)" != "$IP" ]; then
    (umask 077; openssl req -x509 -newkey rsa:2048 -sha256 -nodes -days 365 \
        -keyout "$CERTS/server.key" -out "$CERTS/server.crt" \
        -subj "/CN=medbot phone bench" \
        -addext "subjectAltName=IP:$IP,IP:127.0.0.1,DNS:localhost" \
        -addext "extendedKeyUsage=serverAuth" \
        -addext "basicConstraints=critical,CA:FALSE" 2>/dev/null)
    echo "$IP" > "$CERTS/server.ip"
fi

# PHONE_BENCH_APP=1 also opens RTSP to the network, for a phone app that publishes RTSP.
RTSP_BIND="127.0.0.1"
[ "${PHONE_BENCH_APP:-0}" = "1" ] && RTSP_BIND=""

sed -e "s|@RTSP_BIND@|$RTSP_BIND|" -e "s|@KEY@|$CERTS/server.key|" -e "s|@CERT@|$CERTS/server.crt|" -e "s|@PASSWORD@|$PASSWORD|" \
    "$HERE/phone/mediamtx.phone.template.yml" > "$CERTS/mediamtx.phone.yml"
chmod 600 "$CERTS/mediamtx.phone.yml"

# The certificate is self-signed, so the phone cannot tell it from another machine's.
# Its fingerprint is printed: compare it on the phone before you accept the warning.
FINGERPRINT="$(openssl x509 -in "$CERTS/server.crt" -noout -fingerprint -sha256 | cut -d= -f2)"

cat <<EOF
Phone bench is starting. On the phone, on the same network as this machine:

  open      https://$IP:8899/phone/publish
  user      phone
  password  $PASSWORD

The certificate is self-signed. The browser warns before the page opens.
Before you accept, open the certificate's details on the phone and compare
its SHA-256 fingerprint with this one:

  $FINGERPRINT

If they differ, another machine answered: do not accept, do not type the
password. Use the bench only on a network you control (assess/PHONE.md).
On this machine the stream is then at
  rtsp://127.0.0.1:8564/phone          (for: uv run assess find ...)
  https://127.0.0.1:8899/phone         (in a browser, WebRTC)
Ctrl-C stops it.
EOF
[ -z "$RTSP_BIND" ] && echo "RTSP is open to the network: an app can publish to rtsp://phone:<password>@$IP:8564/phone"
exec "$MEDIAMTX" "$CERTS/mediamtx.phone.yml"
