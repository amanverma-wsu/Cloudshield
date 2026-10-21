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
