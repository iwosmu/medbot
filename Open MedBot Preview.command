#!/bin/zsh
# Double-click in Finder or run this file in Terminal.
set -eu
cd -- "${0:A:h}"
export PYTHONPATH="$PWD/src"

for python in .venv/bin/python .tools/preview-runtime/bin/python; do
  if [[ -x "$python" ]] && "$python" -c 'import medbot.app, uvicorn; from PIL import Image' >/dev/null 2>&1; then
    exec "$python" scripts/preview_fleet.py "$@"
  fi
done

if ! command -v uv >/dev/null && [[ -x "$HOME/.local/bin/uv" ]]; then
  export PATH="$HOME/.local/bin:$PATH"
fi
if ! command -v uv >/dev/null; then
  print -u2 'Install uv to set up the Python runtime, then open this launcher again.'
  exit 1
fi
print 'Preparing the MedBot runtime…'
exec uv run --locked --no-default-groups python scripts/preview_fleet.py "$@"
