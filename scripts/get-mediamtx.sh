#!/usr/bin/env bash
# Fetch MediaMTX, the video server medbot serves live video through, into
# .tools/ (not committed). One pinned version, checked against a pinned
# SHA-256, so every machine runs the same, unaltered binary.
set -euo pipefail

VERSION="v1.21.4"
HERE="$(cd "$(dirname "$0")/.." && pwd)"
DEST="$HERE/.tools"

# From the release's checksums.sha256 (github.com/bluenviron/mediamtx/releases/tag/v1.21.4),
# read 2026-11-28; the darwin_arm64 file was also downloaded and hashed here. A new VERSION needs new lines.
case "$(uname -s)-$(uname -m)" in
    Darwin-arm64)              PLATFORM="darwin_arm64"; SHA256="20dfa23c1db149b935c2f23439ffbf0820a0ac1d6979a6eb9b21f74fc8376647" ;;
    Darwin-x86_64)             PLATFORM="darwin_amd64"; SHA256="c8e2423944731bfa11f29029786961492639ffbacd30c0013aa0556a37d112b8" ;;
    Linux-x86_64)              PLATFORM="linux_amd64";  SHA256="be0c05d9c8af8338116977e7f1c3fcb409fbf882075e5ab075cf8baad76a59d2" ;;
    Linux-aarch64|Linux-arm64) PLATFORM="linux_arm64";  SHA256="47784081da54c0608ea4dc359f5cfb19880209434769c532b3ed3a67ea99c29d" ;;
    *) echo "get-mediamtx.sh: no build for $(uname -s) $(uname -m)" >&2; exit 1 ;;
esac

if [ -x "$DEST/mediamtx" ] && "$DEST/mediamtx" --version 2>/dev/null | grep -q "$VERSION"; then
    echo "MediaMTX $VERSION is already in $DEST"
    exit 0
fi

sha256() { if command -v sha256sum >/dev/null; then sha256sum "$1"; else shasum -a 256 "$1"; fi | cut -d' ' -f1; }

mkdir -p "$DEST"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
FILE="mediamtx_${VERSION}_${PLATFORM}.tar.gz"
URL="https://github.com/bluenviron/mediamtx/releases/download/$VERSION/$FILE"
echo "fetching $URL"
curl -fsSL --proto '=https' --tlsv1.2 -o "$TMP/$FILE" "$URL"
GOT="$(sha256 "$TMP/$FILE")"
if [ "$GOT" != "$SHA256" ]; then
    echo "get-mediamtx.sh: $FILE has SHA-256 $GOT, expected $SHA256. Nothing installed." >&2
    exit 1
fi
tar -xzf "$TMP/$FILE" -C "$TMP" mediamtx mediamtx.yml
mv "$TMP/mediamtx" "$DEST/mediamtx"
mv "$TMP/mediamtx.yml" "$DEST/mediamtx.default.yml"   # the vendor's defaults, for reference
echo "MediaMTX $("$DEST/mediamtx" --version) in $DEST (SHA-256 checked)"
