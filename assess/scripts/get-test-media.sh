#!/usr/bin/env bash
# Fetch the test video into assess/media/ (not committed). Both files are
# openly licensed and come from Wikimedia Commons. The checksums pin the
# exact files the README's numbers were measured on.
set -euo pipefail

HERE="$(cd "$(dirname "$0")/.." && pwd)"
DEST="${TEST_MEDIA_DIR:-$HERE/media}"

# The media folder must be a real folder of this user, not a link to somewhere else.
[ -L "$DEST" ] && { echo "$DEST is a symlink: refusing to write through it" >&2; exit 1; }
(umask 077; mkdir -p "$DEST")
[ -O "$DEST" ] || { echo "$DEST belongs to another user: refusing to write there" >&2; exit 1; }

fetch() {  # name, url, sha256
    local file="$DEST/$1" tmp
    if [ -L "$file" ] || { [ -e "$file" ] && [ ! -f "$file" ]; }; then
        echo "$file is a symlink or not a regular file: refusing to replace it" >&2
        exit 1
    fi
    if [ -f "$file" ] && echo "$3  $file" | shasum -a 256 -c --status; then
        echo "$1 is already in $DEST"
        return
    fi
    echo "fetching $1"
    # Download to a new file (mktemp makes it, it cannot exist before), check it, then
    # move it into place. mv renames: it replaces a link, it never writes through one.
    tmp="$(mktemp "$DEST/.$1.XXXXXX")"
    trap 'rm -f "$tmp"' EXIT
    curl -fL --progress-bar -A "test-media-fetch/0.1" -o "$tmp" "$2"
    echo "$3  $tmp" | shasum -a 256 -c --status || { echo "$1: wrong checksum" >&2; exit 1; }
    mv -f "$tmp" "$file"
    trap - EXIT
}

# "Save a Life Cymru - Training video", Welsh Government, CC BY 3.0. A staged
# first-aid scene: an actor lies on the floor, seen from above. 6 min 39 s, 91 MB.
# https://commons.wikimedia.org/wiki/File:Save_a_Life_Cymru_-_Training_video.webm
fetch save-a-life-cymru.webm \
    "https://upload.wikimedia.org/wikipedia/commons/3/3e/Save_a_Life_Cymru_-_Training_video.webm" \
    52d32f03ddeed2f4dca400755f6f680bcf8049f73c8787e646c9c3c1499807aa

# "Calle preciados", OsvaldoGago (www.fotografar.net), CC BY-SA 3.0. People
# walking in a street. 19 s, 19 MB.
# https://commons.wikimedia.org/wiki/File:Calle_preciados.ogv
fetch calle-preciados.ogv \
    "https://upload.wikimedia.org/wikipedia/commons/0/0b/Calle_preciados.ogv" \
    ac479582b1462a96feec1382da3bc52313f8afc0b486b211d56907cfc837b664

echo "test video is in $DEST"
