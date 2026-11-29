#!/bin/sh
# The interview the phone runs with no connection, to talk to on a Mac (issue #6): phone/Tests/TalkSample.
# The same rules, ears and voice the phone will use, with this computer's microphone and loudspeaker.
# Speech is turned into text on this computer only; no sound is kept.
#
#   scripts/talk-offline.sh check     what this Mac can do: no prompt, no sound
#   scripts/talk-offline.sh talk      the interview; the first run asks for the microphone and speech recognition
set -eu
here="$(cd "$(dirname "$0")/.." && pwd)"
out="${TMPDIR:-/tmp}/medbot-talk-sample"
mkdir -p "$out"
app="$here/phone/MedbotPhone"

# The interview's files are the app's own (phone/MedbotPhone/Offline/). Each is taken by its name, wherever
# under MedbotPhone/ it is: the folder may be moved, and this must not break on that day.
build() {
  set --
  for name in FindWire FindStore FindUpload OfflineInterview OfflineRoutine PhoneSound SpeechEars SpokenVoice; do
    found="$(find "$app" -name "$name.swift" -print | sort | head -n 1)"
    if [ -z "$found" ]; then
      echo "talk-offline: $name.swift is not under $app" >&2
      exit 1
    fi
    set -- "$@" "$found"
  done
  swiftc -swift-version 6 -o "$out/talk-sample" "$@" "$here/phone/Tests/TalkSample/main.swift" \
    "$app/Wire/PhoneLinkWire.swift" "$app/Wire/AheadSectors.swift" "$app/Wire/FloorLevel.swift" "$app/Wire/FrontCorridor.swift" \
    -Xlinker -sectcreate -Xlinker __TEXT -Xlinker __info_plist -Xlinker "$here/phone/Tests/TalkSample/Info.plist"
}
build
# The questions: the app bundles this file; a program on the laptop is told where it is (OfflineWords).
MEDBOT_QUESTIONS="$here/src/medbot/voice/questions.json" exec "$out/talk-sample" "$@"
