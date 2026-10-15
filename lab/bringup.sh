#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
docker compose up -d
echo "Lab is up: cs-server, cs-client, cs-flood on labnet (internal, no internet route)."
