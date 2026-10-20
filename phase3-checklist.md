## Phase 3 checklist: workload generators

**Generating traffic and recording raw observations.** It should not implement monitoring, detection, rate limiting, trial orchestration, metric calculations, or analysis. Those are for Phases 4–8.

### Define the generator interface
- [x] Decide how each script is launched and configured.
  - Using a one-shot CLI interface, launched with `docker compose run --rm client ...` or `docker compose run --rm flood ...`.
  - Both generators take explicit target, duration, concurrency, request-rate, and output settings; actual rates remain run-time inputs, not baked-in defaults.
  - The legitimate client selects a `steady` or `spike` profile. The spike profile takes explicit baseline/peak rates and ramp-up/ramp-down settings.
  - Restrict the target to the isolated lab server's `http://server/work` endpoint. Use `/healthz` only for readiness checks.
  - Treat request rate as the paced target rate and concurrency as the maximum in-flight requests; do not send catch-up bursts after delays.
- [ ] Use `/work` for measured requests and reserve `/healthz` for readiness checks.
- [ ] Decide on a raw per-request log schema that Phases 6–7 can consume.
- [ ] Support the workload shapes needed later: steady legitimate traffic, a legitimate spike, and legitimate traffic running concurrently with a flood. Keep these as generator capabilities, not automated A/B/C trials.

### Implement the legitimate client
- [ ] Write an async Python client for the lab server.
- [ ] Support repeatable steady and spike profiles, with clearly configured ramp-up and ramp-down.
- [ ] Record raw request observations, including timestamps, duration, status/result, and errors.
- [ ] Make any randomness or variable scheduling reproducible with an explicit seed or configuration.

### Implement the controlled HTTP flood generator
- [ ] Write a separate async Python generator that targets only the lab server’s `/work` endpoint.
- [ ] Fail closed for invalid or out-of-lab targets; require explicit duration and concurrency settings.
- [ ] Add transparent hard safety ceilings, configured so they do **not** throttle or reshape the intended experimental load.
- [ ] Record raw request observations in the same schema as the legitimate client.
- [ ] Do not add source-IP spoofing, detection logic, or rate-limiting behavior.

### Wire the scripts into the isolated lab
- [ ] Replace or update the curl-only client and flood containers in `docker-compose.yml` so they can run the Python scripts.
- [ ] Add an async HTTP client dependency; current `requirements.txt` lists synchronous `requests`.
- [ ] Confirm both generators run on the existing isolated lab network and that the server remains unpublished to the host.
- [ ] Preserve distinct client and flood source containers so Phase 4 can count them separately. Coordinate with Phase 4 (also done by me) on where source IPs are observed, especially if requests pass through a proxy; don’t implement the monitor as part of this phase.

### Record raw, reusable results
- [ ] Write per-request logs to the ignored `data/` area in a stable, documented format.
- [ ] Include enough context to interpret raw records later: workload type, configured parameters, generator version, and timestamps.
- [ ] Keep request-level observations distinct from summaries. Do not calculate success rates, latency percentiles, detection times, or FP/FN rates, those belong to Phase 7.
- [ ] Don’t implement run orchestration or the full A/B/C trial record; Phase 6 owns those. Make the generator configuration available for the future harness to record.
- [ ] Confirm logs and captures remain out of Git, consistent with `data/README.md`.

### Test the Phase 3 deliverables
- [ ] Test configuration validation, scheduling, error handling, reproducibility, and the raw log schema.
- [ ] Run each workload against the server and verify that raw records are written as expected.
- [ ] Verify legitimate traffic continues concurrently with a bounded flood, without claiming or measuring detector or limiter effectiveness.
- [ ] Document how to launch each generator, configure its workload, and interpret its raw logs.

Phase 3 is complete when both generators run safely inside the isolated lab, produce consistent raw request logs, and can create the workload shapes needed by later phases without implementing those phases’ monitoring, defenses, trial runner, metrics, or plots.