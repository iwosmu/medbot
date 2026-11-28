#!/bin/zsh
# Open the three-robot simulation with its private partner settings and saved exercise history.
set -eu
exec "${0:A:h}/Open MedBot Preview.command" --services "$@"
