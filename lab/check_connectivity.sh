#!/usr/bin/env bash
# Verifies the topology after bringup.sh: client and flood reach the server (static page,
# health, and the work endpoint), and the network is isolated (no internet).
set -uo pipefail
cd "$(dirname "$0")"
fail=0

echo "[1/5] client -> server static page (expect success)"
docker compose exec -T client curl -fsS --max-time 5 http://server/ >/dev/null \
  && echo "    OK" || { echo "    FAIL: client cannot reach server"; fail=1; }

echo "[2/5] client -> /healthz (expect success)"
docker compose exec -T client curl -fsS --max-time 5 http://server/healthz >/dev/null \
  && echo "    OK" || { echo "    FAIL: /healthz not reachable"; fail=1; }

echo "[3/5] client -> /work (expect success)"
docker compose exec -T client curl -fsS --max-time 10 http://server/work >/dev/null \
  && echo "    OK" || { echo "    FAIL: /work not reachable"; fail=1; }

echo "[4/5] flood -> server (expect success)"
docker compose exec -T flood curl -fsS --max-time 5 http://server/ >/dev/null \
  && echo "    OK" || { echo "    FAIL: flood cannot reach server"; fail=1; }

echo "[5/5] client -> internet (expect FAILURE = isolated)"
if docker compose exec -T client curl -fsS --max-time 5 http://example.com/ >/dev/null 2>&1; then
  echo "    FAIL: reached the internet; labnet is not isolated"; fail=1
else
  echo "    OK (blocked, as required)"
fi

[ "$fail" -eq 0 ] && { echo "connectivity check PASSED"; } || { echo "connectivity check FAILED"; exit 1; }
