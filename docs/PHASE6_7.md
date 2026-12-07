# CloudShield phases 6 and 7

Michael Morris

Phase 6 runs comparable A/B/C trials inside the existing internal Docker lab. Phase 7 turns their request and detector logs into metrics, a per-window classification CSV, and a combined results CSV.

## Install

Run from the project root in Linux or WSL with Docker Desktop's WSL integration enabled. Docker Compose v2 is required. Docker must be running.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest -q
```

## Check the matrix without starting Docker

```bash
python -m experiments.runner --plan --repeats 1
```

The full default matrix has 3 configurations x 3 workloads x 5 repeats = 45 trials. Configurations rotate order between repeats.

## Run one smoke trial first

```bash
python -m experiments.runner --configurations A --workloads W1 --repeats 1
python -m analysis.metrics --input data/trials --output data/summary.csv
```

Builds may download base images and packages. Runtime traffic is restricted to `http://server/work` on the internal lab network; no server port is published to the host. The runner has its own Compose project and container names, so it does not tear down the ordinary `cs-server` lab.

## Run one of every combination

```bash
python -m experiments.runner --repeats 1
python -m analysis.metrics --input data/trials --output data/summary.csv
```

After pilot calibration, run the required repeated trials:

```bash
python -m experiments.runner --repeats 5
python -m analysis.metrics --input data/trials --output data/summary.csv
```

Do not run two matrices or opt-in Docker tests at once. A CLI lock prevents overlapping matrices. If a process was killed without cleanup, verify no trial is still running before removing `data/.phase67.lock`.

## Configurations and workloads

`experiments/configs/A.json`, `B.json`, and `C.json` share all server, workload, timing, adaptive, and limiter parameters. They differ only in name, detector, and enforcement:

| Configuration | Detector | Enforcement |
| --- | --- | --- |
| A | None | Disabled; limiter rule exists but its source set stays empty |
| B | Fixed | Enabled |
| C | Adaptive | Enabled |

W1 is steady legitimate traffic. W2 uses the existing legitimate spike profile. W3 runs steady legitimate traffic and a bounded flood that starts after warmup. Existing flood limits remain 20 requests/second, 8 concurrent requests, and 60 seconds maximum. These caps are not changed.

The checked-in parameters are starting settings, not calibrated results. If pilots do not degrade the undefended server, adjust the fixed work cost or server CPU allocation in **all three** JSON files, then calibrate detector thresholds on separate runs. Do not tune configurations separately on evaluation results. A full duration is 30 seconds before drain and cleanup; image building adds time.

## How phase 6 works

Each trial creates a new output directory, recreates the three trial containers, checks server health and internal-network isolation, resolves source IPs, installs the limiter, and starts header-limited packet capture. Existing workload generators start at epoch barriers. Request dispatch has an absolute end deadline, including any client setup delay. The first logged request timestamp and the generation deadline define the recorded generation interval; outstanding requests may finish afterward.

Nginx logs are parsed with phase 4's request-start estimator. The controller fills every known-source second, including zero-count windows. It reuses phase 5's fixed/adaptive detector and limiter-action planner. Decisions are applied online, not computed only after the trial. The live nftables adapter keys the token bucket by source IP; this avoids the shared bucket in the phase 5 command scaffold. Limits are **TCP packets per second**, not HTTP requests per second, and are identical in B/C.

A window is finalized two seconds after its end. Trial Nginx upstream inactivity timeouts are one second in all configurations; these are not a strict total request-duration bound. A request observation arriving after its window has been finalized causes the trial to fail instead of silently revising old decisions. After generators drain, the runner stops Nginx and audits its final log before accepting a trial, so late shutdown records cannot be silently lost. If this happens under load, investigate the logs, then increase the same `lateness_seconds` setting in every configuration. Longer lateness increases real detection delay.

The runner samples Docker CPU/memory statistics and records decision and successful command-application timestamps. Cleanup removes the trial containers and their nftables state on success, exceptions, or Ctrl+C. Failed and interrupted trials are marked in metadata and excluded from summaries.

## Files produced per trial

| File | Contents |
| --- | --- |
| `metadata.json` | Status, effective config, source addresses, trial/flood bounds, code hash/revision, Python/platform, host package versions, and Docker image ids |
| `requests.jsonl` | Legitimate request outcomes and latency from phase 3 |
| `flood.jsonl` | Flood outcomes; empty for W1/W2 |
| `legitimate.events.json`, `flood.events.json` | Actual generation timing; flood events only in W3 |
| `access.jsonl` | Raw phase 4-compatible Nginx observations |
| `counts.jsonl` | Complete source-window counts, including zeroes |
| `detections.jsonl` | Flags, thresholds and actual decision timestamps |
| `actions.jsonl` | Limiter actions and application timestamps |
| `resources.jsonl` | Timestamped Docker CPU/memory samples |
| `traffic.pcap*` | At most two rotating 5 MB captures, snaplen 96 |
| `*.stderr.log` | Generator/capture diagnostic output |
| `metrics.json` | Phase 7 metrics for this trial |
| `classification.csv` | Ground truth and TP/FP/TN/FN for each source-second |

Capture snaplen limits exposure but does not guarantee that every captured byte is a header. All traffic is generated inside the isolated lab. Runtime artifacts stay under ignored `data/` and must not be committed.

## Phase 7 definitions

Success means an HTTP 2xx response with no transport error. Only `workload=legitimate` contributes to request success and latency. HTTP failures, transport errors, and timeouts are counted separately; timeouts are a subset of transport errors. Median/p95 use successful legitimate requests only, with linear percentile interpolation. An empty denominator or missing successful latency sample is JSON `null` and an empty CSV field, not zero.

Classification uses every known source IP for every integer second in `[start_epoch, end_epoch)`. A source-second is flood ground truth when it overlaps that source's actual flood-generation interval; otherwise it is normal. Missing, duplicate, out-of-range or impossible early decision records are errors. Warmup and silent windows remain in the denominator. For A, all flags are false by design.

- False-positive rate = FP / (FP + TN).
- False-negative rate = FN / (FN + TP).
- Detection delay = earliest correct flood decision timestamp minus actual flood start. This includes window completion, lateness and controller scheduling. It is not the window's start time and is not the limiter application delay.

No attack or no correct detection gives a null detection delay. Per-trial results stay separate for phase 8's repeated-trial graphs and aggregation. Resource samples and captures are preserved as evidence; phase 7 does not interpret them as a causal explanation of performance.

## Verification

The source package includes unit tests and a synthetic access-log-to-controller-to-metrics CLI integration test for A/B/C. Synthetic fixture data is created only in test temporary directories and is not presented as experimental results.

The automated suite passes without Docker. Three additional live tests require Docker. Live Docker, nftables and capture behavior therefore require the following local smoke tests before evaluation:

```bash
CS_RUN_DOCKER_TESTS=1 python -m pytest tests/test_phase67_docker.py -q -s
```

This runs a short W3 trial for each configuration, stores evidence in `data/docker-smoke`, and calculates phase 7 metrics. Do not use smoke tests as the required repeated evaluation trials.

## Phases 8 and 9

Phase 8 turns the combined summary CSV into report figures and a table of means and sample standard deviations:

```bash
python -m analysis.plots --input data/summary.csv --output data/figures
```

No Docker is involved. The figures are legitimate success rate, median and 95th-percentile latency, false-positive and false-negative rates, and detection delay for W3 only. Empty cells stay blank. A bar is the mean of the repeats, the whisker is the sample standard deviation, and the points are the individual trials. Generated files belong under ignored `data/` and must not be committed. The HTML dashboard is unchanged and is still useful for a live demo.

Phase 9 records two extra fields on every trial's `metadata.json`:

- `package_versions` — versions of the host packages named in `requirements.txt`. A package that is not installed is JSON `null`.
- `image_ids` — `sha256` ids of the server, client, and flood images, captured after those containers start. A failed trial keeps the ids when they were captured before the failure.

`implementation_version` is `phase9-v1`. The lab Compose files are the ones phases 1 and 6 already ship.

## Team handoff

Phases 6 through 9 are in this tree. Phase 10 (evaluation runs, report, and slides) is still open. Phase 6's optional absolute deadline on the phase 3 scheduler is unchanged. Now we just need do phase 10 with evaluations run then we can get report and slides ready.
