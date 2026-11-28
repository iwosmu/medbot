#!/bin/sh
set -eu
cd "$(dirname "$0")"
exec python3 scripts/check_fleet_clickhouse.py --admin-key "$HOME/Downloads/clickhouse-api-key-admin.txt" "$@"
