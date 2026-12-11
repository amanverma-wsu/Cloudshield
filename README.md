# CloudShield

This is our final project for CptS 455 (computer networks). We wanted to find out if detecting
and rate-limiting unusually high traffic can keep a web server up for real users during a flood.
The main thing we compare is two ways to set the detection cutoff: a fixed threshold vs an
adaptive one. The tricky part is that a real spike in visitors can look a lot like an attack,
and we do not want to block the people we are trying to protect.

Team: Joanne Lee, Anh Duong, Aman Verma, Michael Morris
Repo: https://github.com/amanverma-wsu/cloudshield (private, for class)

Everything runs in an isolated Docker lab with fake traffic only. The lab network is created
with `internal: true`, so there is no route to the internet or the campus network.

## Results in one paragraph

Across 35 trials, a single-source HTTP flood cut legitimate request success to 70.0% with no
defense. The fixed threshold kept 92.5% of legitimate requests successful and the adaptive
threshold kept 82.2%. During a legitimate traffic spike, the fixed threshold flagged 33.3% of
the real client's one-second windows as an attack, while the adaptive threshold flagged none.
Under the flood, adaptive missed 25.0% of flood windows against 13.0% for fixed. Both detectors
flagged the flood about 4.2 seconds after it started. So it is a tradeoff: fixed protects more
during an attack, adaptive avoids false alarms during a real rush. The full write-up is in
`docs/CloudShield_Final_Report.pdf`.

## The idea

The server has a normal job: serve legitimate clients. The "attacker" is one source we control
inside the lab that sends an HTTP request flood. We run the same workloads three ways and see
what happens to the real users.

We keep detection and protection separate on purpose:

- Detection decides whether a source's traffic is unusually high.
- Protection (rate limiting) decides how much to restrict a flagged source.

The rate-limiting policy is the same in both defended runs, so any difference in the results
comes from the detector and not the limiter.

## The three setups we compare

1. A - No defense (baseline). The limiter rule is in the path but its set stays empty.
2. B - Fixed threshold. A source is flagged in any second where it sends more than 10 requests.
3. C - Adaptive threshold. The cutoff is `max(EWMA mean + 4 standard deviations, 10)` per source,
   with alpha = 0.3 and a 5-second warmup. Flagged seconds do not update the baseline, so a
   flood is not learned as normal (we call this baseline contamination).

All values live in `experiments/configs/A.json`, `B.json` and `C.json`. We set them before
running the evaluation and did not tune them on the results.

## The workloads

- W1 - Steady normal. 2 requests/s from the legitimate client. Checks for false alarms when
  nothing bad is happening.
- W2 - Legitimate spike. The real client ramps from 2 to 12 requests/s over 5 s and back down.
  Checks whether a detector cries wolf.
- W3 - Normal + flood. The client keeps sending 2 requests/s while one source floods at
  20 requests/s (8 concurrent) from second 8 to second 23. Checks whether the defense holds.

Each trial is 30 seconds long. We only tested an HTTP request flood. A TCP SYN flood was in the
proposal but we did not get to it.

## What we measure

The main thing we care about is the experience of the legitimate users, not raw traffic.

- Legitimate request success rate (2xx responses with no transport error)
- Median and 95th-percentile response time of successful requests
- Detection delay (from flood start to the first correct flag)
- False-positive rate (normal source-seconds we flagged / all normal source-seconds)
- False-negative rate (flood source-seconds we missed / all flood source-seconds)

A source-second is one source IP during one 1-second window. Every trial also records Docker
CPU and memory samples and a header-only packet capture, but we did not analyze those for the
report.

## Layout

```
lab/          isolated Docker lab network, bringup/teardown scripts and topology checks
server/       Nginx reverse proxy in front of Gunicorn + Flask (GET /work is CPU-bound)
workload/     legitimate client generator and the capped HTTP flood generator
detect/       traffic monitor plus the fixed and adaptive detectors
limiter/      nftables rate-limit planner
experiments/  the three configs, the Docker lab driver and the trial runner
analysis/     metrics, plots and the HTML results dashboard
docs/         design notes, final report and slides
tests/        unit tests and the opt-in Docker integration tests
data/         trial output (not tracked in git)
```

## Dependencies

- Docker with Docker Compose v2 (`docker compose version` must work). We ran trials on macOS
  with Docker Desktop and on Ubuntu with Docker Engine plus the Compose v2 plugin.
- Python 3.10 or newer (CI runs 3.12).
- Python packages in `requirements.txt` (flask, gunicorn, requests, httpx, pandas, matplotlib)
  and `requirements-dev.txt` (pytest, pyyaml).

You only need Docker to run trials. Running the tests, metrics, plots and dashboard on finished
trial data works without it.

## Setup

```bash
git clone https://github.com/amanverma-wsu/cloudshield.git
cd cloudshield
git config core.hooksPath .githooks
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
```

The `core.hooksPath` line turns on the pre-commit guard that keeps captures and trial data out
of git.

## Running it

Run these from the repo root with the virtual environment active.

### 1. Run the tests

```bash
python -m pytest -q
```

Expected output:

```
152 passed, 3 skipped
```

The 3 skipped tests start the real Docker lab. To run them too (about 90 seconds):

```bash
CS_RUN_DOCKER_TESTS=1 python -m pytest tests/test_phase67_docker.py -v
```

Expected output ends with `3 passed`.

### 2. Look at the trial plan

```bash
python -m experiments.runner --plan
```

Expected output: a JSON list of 45 trials (3 configurations x 3 workloads x 5 repeats). This
does not need Docker.

### 3. Run one trial

```bash
python -m experiments.runner --configurations A --workloads W3 --repeats 1
```

Expected output: the path of the new trial folder, for example
`data/trials/20261117T110301-A-W3-f515b902`. The first run builds the Docker images and takes a
few minutes. After that, a trial takes about 50 seconds.

### 4. Run the full experiment

```bash
python -m experiments.runner --repeats 5
```

This runs all 45 trials, about 40 minutes. Each trial prints its folder path. Use `--repeats 3`
for a quicker run (27 trials).

### 5. Turn trials into metrics

```bash
python -m analysis.metrics --input data/trials --output data/summary.csv
```

Expected output: `Wrote N trial summaries to data/summary.csv`. Failed or interrupted trials are
skipped with a message like `Skipping data/trials/...: failed`.

### 6. Make the figures and the dashboard

```bash
python -m analysis.plots --input data/summary.csv --output data/figures
python -m analysis.dashboard --input data/summary.csv --output data/dashboard.html
```

Expected output: PNG figures and a mean/spread `summary.csv` in `data/figures/`, and
`Wrote dashboard for N trials to data/dashboard.html`. Open the dashboard in any browser. It
needs no server.

## What a trial produces

Each folder under `data/trials/` contains:

| File | Contents |
|---|---|
| `metadata.json` | status, config, source IPs, flood timing, git revision, package versions, Docker image ids |
| `requests.jsonl`, `flood.jsonl` | one line per legitimate or flood request: time, duration, status or error |
| `access.jsonl`, `counts.jsonl` | raw Nginx records and per-source, per-second counts |
| `detections.jsonl`, `actions.jsonl` | detector flags with thresholds, and limiter add/release actions |
| `resources.jsonl` | Docker CPU and memory samples, about one per second |
| `traffic.pcap*` | header-only packet capture (96-byte snaplen, at most two 5 MB files) |
| `metrics.json`, `classification.csv` | the trial's metrics and the TP/FP/TN/FN label of every source-second |

A baseline W1 trial's `metrics.json` looks like this (trimmed):

```json
{
  "configuration": "A",
  "workload": "W1",
  "legitimate_requests": 60,
  "successful_requests": 60,
  "success_rate": 1.0,
  "median_latency_ms": 43.331,
  "false_positive_rate": 0.0,
  "false_negative_rate": null,
  "detection_delay_seconds": null
}
```

`null` means the metric does not apply. For example, there is no false-negative rate when there
is no flood.

## Troubleshooting

- `unknown flag: --project-name` or `docker: unknown command: docker compose`: Compose v2 is
  missing. On Ubuntu, `sudo apt install docker-compose-v2` (or install the Compose v2 CLI
  plugin).
- `permission denied ... /var/run/docker.sock`: run `sudo usermod -aG docker $USER`, then log
  out and back in.
- `No module named experiments.runner`: run commands from the repo root, on `main`.
- `python: command not found`: use `python3`, or activate the virtual environment first.
- Keep extra demo runs out of your results by moving them out of `data/trials/` before running
  the metrics step.

## Safety

- Fake traffic only. No real users.
- Internal Docker network with no route to the internet or the campus network. The harness
  checks this before every trial and refuses to run otherwise.
- The flood generator is capped in code at 20 requests/s, 8 concurrent requests and 60 seconds,
  and only ever points at our own lab server.
- Captures and trial data stay out of git. `data/` is ignored and the pre-commit hook blocks
  `.pcap` files, anything under `data/` and anything over 5 MB.

## Status

- [x] Phase 0 - repo setup and scaffold
- [x] Phase 1 - isolated lab network
- [x] Phase 2 - web server (Nginx + Flask)
- [x] Phase 3 - workload generators
- [x] Phase 4 - traffic monitor
- [x] Phase 5 - detectors + rate limiter
- [x] Phase 6 - three configs + trial harness
- [x] Phase 7 - metrics + classifier
- [x] Phase 8 - analysis + plots
- [x] Phase 9 - reproducibility (run metadata: package versions and image ids)
- [x] Phase 10 - report and packaging
