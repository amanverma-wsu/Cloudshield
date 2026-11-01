data/ holds captures, logs and results at runtime. Git-ignored on purpose.

# Runtime data

This directory holds runtime captures, logs, and results and is ignored by Git.

## Workload request logs

The legitimate-client and controlled-flood generators write one JSON object per line
(JSONL) to a new `.jsonl` file in this directory. Each line is one raw request observation;
the generators do not calculate aggregate success or latency metrics. Existing output files
are never overwritten.

Schema version 1 contains:

| Field | Meaning |
| --- | --- |
| `schema_version` | Integer schema version (`1`). |
| `generator_version` | Workload-generator version string. |
| `timestamp_utc` | Request start time in ISO 8601 UTC, with a `Z` suffix. |
| `duration_ms` | Elapsed request duration in milliseconds. |
| `request_index` | One-based request sequence number within this generator invocation. |
| `workload` | `legitimate` or `flood`. |
| `profile` | Legitimate profile (`steady` or `spike`) or flood profile (`constant_rate`). |
| `config` | Effective target, duration, concurrency, profile, rates, and ramp durations used for the invocation; inapplicable profile settings are `null`. |
| `method` | HTTP method (`GET`). |
| `path` | Measured endpoint (`/work`). |
| `status_code` | HTTP response status; `null` if no response was received. Non-2xx responses are recorded as responses, not transport errors. |
| `error` | `null` for an HTTP response; otherwise an object with exception `type` and concise `message`. |

Response bodies are not stored. Trial identifiers, A/B/C configuration, and orchestration
are owned by the later trial harness, not these per-request records.

## Traffic monitor request observations

Nginx writes versioned JSON observations for requests to the exact `/work` endpoint to
stdout. The monitor consumes these JSONL records, not the workload-generator JSONL. Nginx's
`source_ip` is `$remote_addr`, the address it observes at the request edge; client-supplied
forwarding headers are not used to determine it.

| Field | Meaning |
| --- | --- |
| `schema_version` | Integer input schema version (`1`). |
| `completed_at_epoch` | Nginx request completion time as Unix epoch seconds. |
| `request_time_seconds` | Nginx request duration in seconds. |
| `source_ip` | Source IP observed by Nginx. |
| `method` | Request method. |
| `uri` | Normalized request URI; the monitor counts `/work` only. |
| `status` | HTTP response status recorded by Nginx. |

The monitor estimates request-start time as `completed_at_epoch - request_time_seconds` and
assigns the request to that timestamp's fixed window.

## Traffic monitor window counts

The Phase 4 monitor emits one JSON object per line (JSONL) for each observed source-IP and
one-second window. Records are ordered by window start, then IP address. Window boundaries
are epoch-aligned and half-open: `window_start_epoch` is included and `window_end_epoch`
is excluded. A request that's exactly on a boundary belongs to the window beginning there.

Count schema version 1 contains:

| Field | Meaning |
| --- | --- |
| `schema_version` | Integer count-output schema version (`1`). |
| `source_ip` | Canonical IP address observed by Nginx. |
| `window_start_epoch` | Inclusive Unix epoch second for the window. |
| `window_end_epoch` | Exclusive Unix epoch second for the window (`start + 1`). |
| `request_count` | Number of eligible `/work` requests from this IP in this window. |

These are raw counts only, they don't contain detector flags, thresholds, or rate-limit
actions. An empty input produces no count records. If an input record is malformed, the
monitor raises an error and does not produce a valid count set. The schema does not mark a
window as complete or partial. Use the observation period to determine whether the first or
last window is partial. Do not treat partial windows as complete one-second intervals.
