# Lab network (Phase 1)

An isolated, host-only Docker network for the experiments. No route to the internet or campus.

## Hosts
- `cs-server` - the web server we protect (plain Nginx for now; Nginx + Flask in Phase 2)
- `cs-client` - legitimate traffic source
- `cs-flood` - controlled flood source

All three sit on `labnet`, a bridge network marked `internal: true` - that's what guarantees
nothing in the lab can reach the outside.

## Use
```bash
./bringup.sh            # start the lab
./check_connectivity.sh # clients reach the server; internet is blocked
./teardown.sh           # stop and clean up
```
Requires Docker Desktop (or Docker Engine) with the Compose plugin.

## Workload generators
From this directory, run either one-shot generator with `docker compose run --rm`. The
client and flood containers remain separate on the isolated `labnet`; both write to the
host's ignored `data/` directory through `/data` inside the container. Output files must be
new (the generators will not overwrite existing files).

```bash
docker compose run --rm client python -m workload.client \
  --target http://server/work --duration-seconds 30 --concurrency 4 \
  --profile steady --rate-rps 2 --output client.jsonl

docker compose run --rm flood python -m workload.flood \
  --target http://server/work --duration-seconds 30 --concurrency 4 \
  --rate-rps 5 --output flood.jsonl
```

For a legitimate spike, replace `--profile steady --rate-rps 2` with
`--profile spike --baseline-rps 2 --peak-rps 8 --ramp-up-seconds 10
--ramp-down-seconds 10`. The flood generator rejects values above its safety limits.
The `--output` value must be a new `.jsonl` filename; generators place it in the ignored
`data/` directory on the host (mounted as `/data` in each container).

To overlap legitimate and flood traffic, run the client and flood commands in separate
terminals, starting them close together and using the same duration. Each command produces
its own JSONL file. Interpret individual fields and status/error records using the schema in
[the data README](../data/README.md); records are raw observations, not aggregate metrics.
