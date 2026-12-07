# CloudShield

This is our final project for the networking course (CptS). We wanted to find out if
detecting and rate-limiting unusually high traffic can keep a web server up for real users
during a flood. The main thing we are comparing is two ways to set the detection cutoff: a
fixed threshold vs an adaptive one. The tricky part is that a real spike in visitors can look
a lot like an attack, and we do not want to block the people we are trying to protect.

Team: Joanne Lee, Anh Duong, Aman Verma, Michael Morris
Repo: https://github.com/amanverma-wsu/cloudshield (private, for class)

Everything runs in an isolated host-only lab. We only use fake traffic. There is no route to
the internet or the campus network.

## The idea

The server has a normal job: serve legitimate clients. The "attacker" is just one source we
control inside the lab that can send a flood. We run the same workloads three ways and see
what happens to the real users.

We keep detection and protection separate on purpose:

- Detection decides whether a source's traffic is unusually high.
- Protection (rate limiting) decides how much to restrict a flagged source.

The rate-limiting policy is the same in both defended runs, so any difference in the results
should come from the detector and not the limiter.

## The three setups we compare

1. A - No defense (baseline). The limiter is in the path but does nothing.
2. B - Fixed threshold. One constant per-source cutoff that we pick from pilot measurements.
3. C - Adaptive threshold. The cutoff follows each source's recent rate. We also guard against
   baseline contamination, which means a flagged interval does not get to update the baseline.

## The workloads

- W1 - Steady normal. Ordinary client traffic. Checks whether the defense adds overhead or
  false alarms when nothing bad is happening.
- W2 - Legitimate spike. Real clients ramp up for a bit. Checks whether the detector cries wolf.
- W3 - Normal + flood. Real clients keep working while one source floods. Checks whether the
  defense actually holds.

For now we are only doing one flood type: an HTTP request flood. A TCP SYN flood is a maybe,
if we have time at the end.

## What we measure

The main thing we care about is the experience of the legitimate users, not the raw traffic
numbers.

- Legitimate request success rate
- Median and 95th-percentile response time
- Detection time (from when the flood starts to the first flag)
- False-positive rate (normal source-time intervals we flagged / total normal intervals)
- False-negative rate (flood source-time intervals we missed / total flood intervals)
- Overhead (CPU and memory of the monitor, detector, and server)

A source-time interval is just one source IP during one monitoring interval (1 second to start).

## Layout

```
lab/          the isolated host-only network + reset/teardown scripts
server/       Nginx static page + reverse proxy to a small Flask endpoint
workload/     the legitimate client generator + the HTTP flood generator
detect/       traffic monitor + the fixed and adaptive detectors
limiter/      rate-limit wrappers (iptables / nftables)
experiments/  the three configs + the trial runner
analysis/     metrics (success, latency, detection time, FP/FN) + plots
docs/         the proposal and notes
data/         captures, logs, results (not tracked in git)
tests/        unit tests
```

## Setup

```bash
git config core.hooksPath .githooks    # turns on the pre-commit artifact guard
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
```

Trials need Linux or WSL, with Docker running. Plotting a finished CSV does not.
The rules for configs, failed trials, and output files are in
[docs/PHASE6_7.md](docs/PHASE6_7.md).

Smoke one trial, then summarize it and draw the figures:

```bash
python -m experiments.runner --configurations A --workloads W1 --repeats 1
python -m analysis.metrics --input data/trials --output data/summary.csv
python -m analysis.plots --input data/summary.csv --output data/figures
```

One of every combination is `--repeats 1` with no other filters (9 trials). The
evaluation matrix is `--repeats 5` (45 trials). Each trial's `metadata.json`
records the git revision, a hash of the source, the installed package versions,
and the Docker image ids of the server, client, and flood containers.

## Safety

- Fake traffic only. No real users.
- Host-only network with no route to the internet or the campus network.
- Captures and trial data stay out of git. data/ is ignored and a pre-commit hook blocks
  .pcap files and anything over 5 MB.
- The flood generator only ever points at our own lab server.

## Status

Still a work in progress. We are building it in phases over the project window.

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
- [ ] Phase 10 - report and packaging
