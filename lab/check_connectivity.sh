#!/usr/bin/env bash
# Verifies the topology after bringup.sh: client and flood can reach the server, and the
# network is isolated (no internet).
set -uo pipefail
cd "$(dirname "$0")"
fail=0

echo "[1/3] client -> server (expect success)"
docker compose exec -T client curl -fsS --max-time 5 http://server/ >/dev/null \
  && echo "    OK" || { echo "    FAIL: client cannot reach server"; fail=1; }

echo "[2/3] flood -> server (expect success)"
docker compose exec -T flood curl -fsS --max-time 5 http://server/ >/dev/null \
  && echo "    OK" || { echo "    FAIL: flood cannot reach server"; fail=1; }

echo "[3/3] client -> internet (expect FAILURE = isolated)"
if docker compose exec -T client curl -fsS --max-time 5 http://example.com/ >/dev/null 2>&1; then
  echo "    FAIL: reached the internet; labnet is not isolated"; fail=1
else
  echo "    OK (blocked, as required)"
fi

[ "$fail" -eq 0 ] && { echo "connectivity check PASSED"; } || { echo "connectivity check FAILED"; exit 1; }
