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
