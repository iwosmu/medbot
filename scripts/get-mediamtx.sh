#!/usr/bin/env bash
# Fetch MediaMTX, the video server medbot serves live video through, into
# .tools/ (not committed). One pinned version, so every machine runs the same one.
set -euo pipefail

VERSION="v1.21.4"
HERE="$(cd "$(dirname "$0")/.." && pwd)"
DEST="$HERE/.tools"

case "$(uname -s)-$(uname -m)" in
    Darwin-arm64)            PLATFORM="darwin_arm64" ;;
    Darwin-x86_64)           PLATFORM="darwin_amd64" ;;
    Linux-x86_64)            PLATFORM="linux_amd64" ;;
    Linux-aarch64|Linux-arm64) PLATFORM="linux_arm64" ;;
    *) echo "get-mediamtx.sh: no build for $(uname -s) $(uname -m)" >&2; exit 1 ;;
esac

if [ -x "$DEST/mediamtx" ] && "$DEST/mediamtx" --version 2>/dev/null | grep -q "$VERSION"; then
    echo "MediaMTX $VERSION is already in $DEST"
    exit 0
fi

mkdir -p "$DEST"
URL="https://github.com/bluenviron/mediamtx/releases/download/$VERSION/mediamtx_${VERSION}_${PLATFORM}.tar.gz"
echo "fetching $URL"
curl -fsSL "$URL" | tar -xz -C "$DEST" mediamtx mediamtx.yml
mv "$DEST/mediamtx.yml" "$DEST/mediamtx.default.yml"   # the vendor's defaults, for reference
echo "MediaMTX $("$DEST/mediamtx" --version) in $DEST"
