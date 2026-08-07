#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
COMPOSE_FILE="${SCRIPT_DIR}/docker-compose.yml"
HA_TEST_PORT="${HA_TEST_PORT:-8125}"
export HA_TEST_PORT

compose() {
  docker compose -f "${COMPOSE_FILE}" "$@"
}

compose config --quiet
compose up -d --pull missing --wait --wait-timeout 240

python3 - "${HA_TEST_PORT}" <<'PY'
import sys
import urllib.request

port = sys.argv[1]
with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=10) as response:
    assert response.status == 200, response.status
print(f"Home Assistant HTTP verification passed on port {port}")
PY

compose exec -T homeassistant python /docker-test/verify_component.py
compose exec -T homeassistant \
  python -m homeassistant --script check_config -c /config

logs="$(compose logs --no-color homeassistant)"
if grep -Eqi "(setup failed for custom integration qingping_air_monitor_2|unable to install package python-miio|error loading custom_components.qingping_air_monitor_2)" <<<"${logs}"; then
  printf '%s\n' "${logs}" >&2
  exit 1
fi

printf 'Docker integration test passed: http://localhost:%s\n' "${HA_TEST_PORT}"
