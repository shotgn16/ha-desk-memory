#!/bin/sh
set -e
mkdir -p /data
echo "[desk_memory] Starting Desk Memory on port 8099"
exec python3 /app/main.py
