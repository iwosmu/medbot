#!/usr/bin/env bash
# Fetch the person detector's model (YOLOX, Apache-2.0) into .tools/models/ and check its SHA-256.
# Usage: scripts/get-person-model.sh [yolox_s|yolox_tiny|yolox_nano ...]   (default: yolox_s)
# The sums are the ones in src/medbot/detect/person.py. Nothing else is downloaded.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p .tools/models
for name in "${@:-yolox_s}"; do
  case "$name" in
    yolox_nano) sum=c789161ed43c8269fcd4e67c67eeeb4e80c622da2eb296a20bc6007bd18a0b7d ;;
    yolox_tiny) sum=427cc366d34e27ff7a03e2899b5e3671425c262ea2291f88bb942bc1cc70b0f7 ;;
    yolox_s)    sum=c5c2d13e59ae883e6af3b45daea64af4833a4951c92d116ec270d9ddbe998063 ;;
    *) echo "unknown model: $name (yolox_s, yolox_tiny, yolox_nano)" >&2; exit 2 ;;
  esac
  out=".tools/models/$name.onnx"
  if [ -f "$out" ] && echo "$sum  $out" | shasum -a 256 -c --status; then
    echo "$out is there"
    continue
  fi
  curl -fsSL --retry 3 -o "$out.part" "https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/$name.onnx"
  if ! echo "$sum  $out.part" | shasum -a 256 -c --status; then
    rm -f "$out.part"; echo "$name: the SHA-256 is not the expected one; nothing kept" >&2; exit 1
  fi
  mv "$out.part" "$out"
  echo "$out fetched and checked"
done
