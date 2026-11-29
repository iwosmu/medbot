#!/usr/bin/env bash
# Fetch the person detector's model (YOLOX, Apache-2.0) into .tools/models/ and check its SHA-256.
# Usage: scripts/get-person-model.sh [yolox_s|yolox_tiny|yolox_nano|yolo26x_spotter ...]   (default: yolox_s)
# The sums are the ones in src/medbot/detect/person.py. Nothing else is downloaded.
# yolo26x_spotter is our own detector, trained for the search (213 MB; its weights come from Ultralytics
# YOLO26, AGPL-3.0). It is an asset of this repository's release spotter-yolo26x-2026-11-29, fetched with
# `gh` (signed in: the repository is private). When its file is there and onnxruntime runs it fast, medbot
# uses it in place of yolox_s (docs/search.md, section 4).
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p .tools/models
for name in "${@:-yolox_s}"; do
  case "$name" in
    yolox_nano) sum=c789161ed43c8269fcd4e67c67eeeb4e80c622da2eb296a20bc6007bd18a0b7d ;;
    yolox_tiny) sum=427cc366d34e27ff7a03e2899b5e3671425c262ea2291f88bb942bc1cc70b0f7 ;;
    yolox_s)    sum=c5c2d13e59ae883e6af3b45daea64af4833a4951c92d116ec270d9ddbe998063 ;;
    yolo26x_spotter) sum=6771ec6aac66adc72a38c9ada38284add33eb1cbd20582cac9846d512d265b4f ;;
    *) echo "unknown model: $name (yolox_s, yolox_tiny, yolox_nano, yolo26x_spotter)" >&2; exit 2 ;;
  esac
  out=".tools/models/$name.onnx"
  if [ -f "$out" ] && echo "$sum  $out" | shasum -a 256 -c --status; then
    echo "$out is there"
    continue
  fi
  if [ "$name" = yolo26x_spotter ]; then
    gh release download spotter-yolo26x-2026-11-29 --repo iwosmu/medbot --pattern yolo26x-spotter-2026-11-29.onnx --output "$out.part" --clobber
  else
    curl -fsSL --retry 3 -o "$out.part" "https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/$name.onnx"
  fi
  if ! echo "$sum  $out.part" | shasum -a 256 -c --status; then
    rm -f "$out.part"; echo "$name: the SHA-256 is not the expected one; nothing kept" >&2; exit 1
  fi
  mv "$out.part" "$out"
  echo "$out fetched and checked"
done
