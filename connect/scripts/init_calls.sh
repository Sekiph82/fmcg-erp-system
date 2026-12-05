#!/usr/bin/env bash
# M55.S01.T001: adds the LiveKit API secret for calls to connect/.local/.env once (never printed, never committed).
set -euo pipefail
cd "$(dirname "$0")/.."
grep -q '^LIVEKIT_SECRET=' .local/.env || echo "LIVEKIT_SECRET=$(openssl rand -hex 32)" >> .local/.env
echo "calls secret ready"
