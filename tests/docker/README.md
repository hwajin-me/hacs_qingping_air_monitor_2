# Docker Home Assistant Integration Test

This environment runs the integration in the official Home Assistant Container
and publishes Home Assistant on `http://localhost:8125`.

## Run

```sh
tests/docker/run_integration_test.sh
```

The test starts Home Assistant, waits for its health check, verifies the HTTP
endpoint, imports the custom component inside the container, validates its
local-only config-flow fields, and checks startup logs for component errors.
The container remains running after the test for manual config-flow testing.

To use a different host port:

```sh
HA_TEST_PORT=18125 tests/docker/run_integration_test.sh
```

## Logs and cleanup

```sh
docker compose -f tests/docker/docker-compose.yml logs -f homeassistant
docker compose -f tests/docker/docker-compose.yml down
```

Device credentials are not stored in this Docker environment. Add the
integration from `Settings > Devices & services > Add integration` and enter a
local IP address, token, and pull interval when manual device testing is needed.
