## Phase 3 checklist: workload generators

**Generating traffic and recording raw observations.** It should not implement monitoring, detection, rate limiting, trial orchestration, metric calculations, or analysis. Those are for Phases 4–8.

### Define the generator interface
- [x] Decide how each script is launched and configured.
  - Use a one-shot CLI interface: `docker compose run --rm client python -m workload.client ...` or `docker compose run --rm flood python -m workload.flood ...`.
  - Both generators take explicit target, duration, concurrency, request-rate, and output settings; actual rates remain run-time inputs, not baked-in defaults.
  - The legitimate client selects a `steady` or `spike` profile. The spike profile takes explicit baseline/peak rates and ramp-up/ramp-down settings.
  - The client CLI uses `--target`, `--duration-seconds`, `--concurrency`, `--profile`, rate/profile options, and `--output`; see `python -m workload.client --help`.
  - Restrict the target to the isolated lab server's `http://server/work` endpoint. Use `/healthz` only for readiness checks.
  - Treat request rate as the paced target rate and concurrency as the maximum in-flight requests; do not send catch-up bursts after delays.
- [X] (reminder) Use `/work` for measured requests and reserve `/healthz` for readiness checks.
- [x] Decide on a raw per-request log schema that Phases 6–7 can consume.
  - Use JSON Lines (JSONL): one JSON object per request, with a versioned schema.
  - Record `timestamp_utc` (request start, ISO 8601 UTC), `duration_ms`, `request_index`, `workload` (`legitimate` or `flood`), `profile` (such as `steady` or `spike`), `method`, `path`, and `status_code`.
  - Record transport/request failures in an `error` field (`type` and concise `message`); use `null` for `status_code` when no HTTP response was received. For an HTTP response, leave `error` null, including for non-2xx status codes.
  - Include `schema_version`; do not log response bodies or derive success/latency metrics. Trial/run identifiers and full run metadata are supplied by Phase 6 rather than defined as generator-owned orchestration here.
- [x] Specify the workload shapes needed later without implementing automated A/B/C trials.
  - **Steady legitimate:** send at the configured constant paced request rate for the configured duration.
  - **Legitimate spike:** begin at the configured baseline rate, linearly ramp to the configured peak over the ramp-up duration, hold peak for the remaining middle interval, then linearly return to baseline over the ramp-down duration. The configured duration covers the full profile; reject settings whose ramp periods exceed it.
  - **Normal + flood:** run the legitimate client with either legitimate profile while the separate flood generator sends at its own configured constant paced rate. Start the two one-shot commands close enough together to overlap; precise trial synchronization and A/B/C sequencing belong to Phase 6.
  - In every profile, concurrency caps in-flight requests, rate pacing does not issue catch-up bursts, and selected rate values remain explicit run-time inputs.

### Implement the legitimate client
- [x] Write an async Python client for the lab server in `workload/client.py`.
- [x] Support repeatable steady and spike profiles, with clearly configured ramp-up and ramp-down.
- [x] Record raw request observations, including timestamps, duration, status/result, and errors.
- [x] Make any randomness or variable scheduling reproducible with an explicit seed or configuration. The client uses no randomness; its pacing is derived from the explicit profile settings.

### Implement the controlled HTTP flood generator
- [x] Write a separate async Python generator in `workload/flood.py` that targets only the lab server’s `/work` endpoint.
- [x] Fail closed for invalid or out-of-lab targets; require explicit target, duration, concurrency, request rate, and output settings.
- [x] Add transparent hard safety ceilings: 60 seconds per invocation, 8 in-flight requests, and 20 requests per second. Requests above a ceiling are rejected, not silently capped; these limits do not throttle accepted settings.
- [x] Record raw request observations in the same JSONL schema as the legitimate client (`workload: "flood"`, `profile: "constant_rate"`).

### Wire the scripts into the isolated lab
- [x] Replace the curl-only client and flood images in `docker-compose.yml` with the Python workload image, retaining curl for connectivity checks.
- [x] Add an async HTTP client dependency (`httpx`); current `requirements.txt` also retains `requests` for other project uses.
- [x] Confirm both generators run on the existing isolated lab network and that the server remains unpublished to the host. Docker Compose integration verified HTTP 200 from client and flood, `labnet` has `internal=true`, and `cs-server` has no published host port; external DNS resolution from the client failed as expected.
- [x] Preserve distinct client and flood source containers on `labnet` so Phase 4 can count them separately. Coordinate with Phase 4 (also done by me) on where source IPs are observed, especially if requests pass through a proxy; don’t implement the monitor as part of this phase.

### Record raw, reusable results
- [x] Write per-request logs to the ignored `data/` area in a stable, documented JSONL format. Generators accept a new `.jsonl` filename only and resolve it under `data/`; schema version 1 is documented in `data/README.md`.
- [x] Include enough context to interpret raw records later: workload type, effective configured parameters, generator version, and request timestamps. The per-request `config` object leaves trial IDs and A/B/C orchestration to Phase 6.
- [X] Keep request-level observations distinct from summaries. Do not calculate success rates, latency percentiles, detection times, or FP/FN rates, those belong to Phase 7.
- [x] Keep run orchestration and the full A/B/C trial record out of Phase 3; Phase 6 owns those. Each request record includes the effective generator `config` for the future harness to capture alongside its trial metadata.
- [x] Confirm logs and captures remain out of Git, consistent with `data/README.md`. Verified that `data/*` ignores workload JSONL and data files, while `*.log`, `*.pcap`, and `*.pcapng` also have ignore rules.

### Test the Phase 3 deliverables
- [x] Test configuration validation, scheduling, error handling, reproducibility, and the raw log schema. Focused tests cover invalid targets/rates/profiles, flood safety limits, spike schedules, concurrency, HTTP and transport outcomes, and the JSONL schema.
- [x] Run each workload against the server and verify that raw records are written as expected. The integration run produced 10 legitimate and 20 flood JSONL records, all with HTTP 200 and schema/version/config fields.
- [x] Verify legitimate traffic continues concurrently with a bounded flood, without claiming or measuring detector or limiter effectiveness. The request intervals from both bounded 5-second generators overlapped.
- [x] Document how to launch each generator, configure its workload, and interpret its raw logs in `lab/README.md` and `data/README.md`.

Phase 3 is complete when both generators run safely inside the isolated lab, produce consistent raw request logs, and can create the workload shapes needed by later phases without implementing those phases’ monitoring, defenses, trial runner, metrics, or plots.