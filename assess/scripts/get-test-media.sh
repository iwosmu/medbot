#!/usr/bin/env bash
# Fetch the test video into assess/media/ (not committed). Both files are
# openly licensed and come from Wikimedia Commons. The checksums pin the
# exact files the README's numbers were measured on.
#
# Nothing is written inside the media folder before the file is checked
# (Aikido 1241658516): the download goes into a new private folder outside it
# (mktemp -d, mode 0700, under TMPDIR), is checked there, and only then moves
# in. The move never follows a link and never replaces a file it did not
# expect: a name that is there already and is not the same checked file
# stops the script.
set -euo pipefail
umask 077

HERE="$(cd "$(dirname "$0")/.." && pwd)"
DEST="${TEST_MEDIA_DIR:-$HERE/media}"

# The media folder must be a real folder of this user that nobody else can write to.
[ -L "$DEST" ] && { echo "$DEST is a symlink: refusing to write through it" >&2; exit 1; }
mkdir -p "$DEST"
[ -d "$DEST" ] && [ ! -L "$DEST" ] || { echo "$DEST is not a folder" >&2; exit 1; }
[ -O "$DEST" ] || { echo "$DEST belongs to another user: refusing to write there" >&2; exit 1; }
if [ -n "$(find "$DEST" -maxdepth 0 \( -perm -020 -o -perm -002 \) -print)" ]; then
    echo "$DEST can be written by other users (chmod go-w it): refusing to use it" >&2
    exit 1
fi

# The private folder for downloads: new, this user's only, outside DEST.
WORK="$(mktemp -d "${TMPDIR:-/tmp}/test-media.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
[ -O "$WORK" ] && [ ! -L "$WORK" ] || { echo "the temporary folder $WORK is not ours" >&2; exit 1; }

checked() {  # file, sha256: the file is a regular file (not a link) with this checksum
    [ -f "$1" ] && [ ! -L "$1" ] && echo "$2  $1" | shasum -a 256 -c --status
}

fetch() {  # name, url, sha256
    local file="$DEST/$1" tmp="$WORK/$1"
    if [ -L "$file" ] || { [ -e "$file" ] && [ ! -f "$file" ]; }; then
        echo "$file is a symlink or not a regular file: refusing to replace it" >&2
        exit 1
    fi
    if checked "$file" "$3"; then
        echo "$1 is already in $DEST"
        return
    fi
    if [ -e "$file" ]; then
        echo "$file is there with another checksum: move it away, then run this again" >&2
        exit 1
    fi
    echo "fetching $1"
    curl -fL --proto '=https' --tlsv1.2 --progress-bar -A "test-media-fetch/0.1" -o "$tmp" "$2"
    checked "$tmp" "$3" || { echo "$1: wrong checksum" >&2; exit 1; }
    # Nobody else can write in DEST (checked above), so nothing can appear there now. Still: -n never
    # replaces what is there, and a rename never writes through a link.
    mv -n "$tmp" "$file"
    if [ -e "$tmp" ] || ! checked "$file" "$3"; then
        echo "$file appeared while downloading: refusing to replace it" >&2
        exit 1
    fi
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
