"""Regression tests for the phase 6/7 review findings."""

import asyncio
from copy import deepcopy
import io
import json
from pathlib import Path
import time

import httpx
import pytest
from experiments.config import load_config, validate_config
from experiments.docker_lab import DockerLab
from workload.client import WorkloadConfig, run_workload


@pytest.mark.parametrize(
    "key,value",
    [
        ("name", []),
        ("adaptive", None),
        ("limiter", {}),
        ("schema_version", True),
        (
            "adaptive",
            {
                "alpha": 0.3,
                "k": 4.0,
                "warmup": 5,
                "min_threshold": 10.0,
                "unexpected": True,
            },
        ),
    ],
)
def test_malformed_config_is_rejected_before_setup(key, value):
    c = load_config(Path("experiments/configs/B.json"))
    c[key] = value
    with pytest.raises(ValueError):
        validate_config(c)


def test_expired_absolute_deadline_sends_nothing():
    async def scenario():
        calls = []

        async def handler(request):
            calls.append(request)
            return httpx.Response(200)

        config = WorkloadConfig(
            "http://server/work", 0.1, 1, "steady", "unused.jsonl", rate_rps=10
        )
        output = io.StringIO()
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await run_workload(config, output, client, stop_at_epoch=time.time() - 0.1)
        return calls, output.getvalue()

    assert asyncio.run(scenario()) == ([], "")


def test_absolute_deadline_survives_delayed_client_setup():
    async def scenario():
        sent = []

        async def handler(request):
            sent.append(time.time())
            return httpx.Response(200)

        deadline = time.time() + 0.08
        await asyncio.sleep(
            0.03
        )  # connection/client setup already spent part of the interval
        config = WorkloadConfig(
            "http://server/work", 0.2, 1, "steady", "unused.jsonl", rate_rps=100
        )
        output = io.StringIO()
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await run_workload(config, output, client, stop_at_epoch=deadline)
        return sent, deadline

    sent, deadline = asyncio.run(scenario())
    assert sent and all(t < deadline + 0.002 for t in sent)


def test_capture_args_keep_output_writable_in_container():
    # Exercise the exact command supplied by the backend, not a separate test command.
    try:
        args = DockerLab.capture_command()
    except AttributeError:
        pytest.fail("capture command does not set an explicit writable user")
    assert args[args.index("-Z") + 1] == "root"
    assert "-U" in args


def test_capture_exit_after_startup_is_an_error():
    class DeadCapture:
        def poll(self):
            return 1

    try:
        DockerLab.check_capture(DeadCapture())
    except AttributeError:
        pytest.fail("capture failures after startup are not checked")
    except RuntimeError:
        return
    pytest.fail("dead capture was accepted")


class FakeClock:
    def __init__(self):
        self.now = 100.0

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class CaptureProcess:
    def __init__(self, clock, crash=False):
        self.clock = clock
        self.code = None
        self.crash = crash

    def poll(self):
        return 1 if self.crash and self.clock.now > 101 else self.code

    def wait(self, timeout=None):
        return self.code

    def terminate(self):
        self.code = -15

    def kill(self):
        self.code = -9


class WorkloadProcess:
    def __init__(self, clock, end):
        self.clock = clock
        self.end = end

    def poll(self):
        return 0 if self.clock.now >= self.end else None

    def wait(self, timeout=None):
        return 0

    def terminate(self):
        self.end = self.clock.now

    def kill(self):
        self.end = self.clock.now


class SimulatedDocker(DockerLab):
    """Replaces external Docker only; exercises the real controller and backend loop."""

    def __init__(self, clock, *, late=False, crash=False, bad_stop=False):
        super().__init__()
        self.clock = clock
        self.late = late
        self.crash = crash
        self.bad_stop = bad_stop
        self.closed = False

    def _source_ip(self, service):
        return {"client": "10.0.0.2", "flood": "10.0.0.3"}[service]

    def image_ids(self):
        return {
            "server": "sha256:" + "a" * 64,
            "client": "sha256:" + "b" * 64,
            "flood": "sha256:" + "c" * 64,
        }

    def command(self, *args, **kwargs):
        if args[:4] == ("exec", "-T", "client", "curl"):
            return '{"status":"ok"}'
        if args[0] == "stats":
            return "{}"
        if "pkill" in args:
            self.capture.code = 3 if self.bad_stop else 0
        if args[0] == "stop" and self.late:
            record = dict(
                schema_version=1,
                source_ip="10.0.0.2",
                uri="/work",
                method="GET",
                status=499,
                completed_at_epoch=self.clock.now,
                request_time_seconds=self.clock.now - self.start - 0.1,
            )
            self.access.write_text(json.dumps(record) + "\n")
        return ""

    def spawn(self, service, args, directory, name):
        self.access = directory / "access.jsonl"
        if name == "capture":
            import struct

            (directory / "traffic.pcap0").write_bytes(
                struct.pack("<IHHIIII", 0xA1B2C3D4, 2, 4, 0, 0, 96, 1)
                + struct.pack("<IIII", 100, 0, 40, 40)
                + bytes(40)
            )
            p = self.capture = CaptureProcess(self.clock, self.crash)
        else:
            self.start = float(args[4])
            p = WorkloadProcess(self.clock, float(args[5]) + 0.1)
        self.processes.append(p)
        return p

    def close(self):
        self.closed = True
        super().close()


@pytest.mark.parametrize("failure", ["late", "crash", "bad_stop"])
def test_live_backend_failure_is_not_marked_complete(failure, tmp_path, monkeypatch):
    import experiments.docker_lab as module
    from experiments.runner import run_trial

    clock = FakeClock()
    monkeypatch.setattr(module.time, "time", clock.time)
    monkeypatch.setattr(module.time, "sleep", clock.sleep)
    lab = SimulatedDocker(clock, **{failure: True})
    config = load_config(Path("experiments/configs/A.json"))
    with pytest.raises(
        (ValueError, RuntimeError),
        match={
            "late": "late observation",
            "crash": "packet capture",
            "bad_stop": "capture.*status",
        }[failure],
    ):
        run_trial(config, "W1", tmp_path, trial_id=failure, backend=lab)
    assert lab.closed
    metadata = json.loads((tmp_path / failure / "metadata.json").read_text())
    assert metadata["status"] == "failed"


def test_trial_provenance_includes_actual_source_fingerprint(tmp_path):
    from experiments.runner import run_trial
    from test_trial_runner import FakeLab

    config = load_config(Path("experiments/configs/A.json"))
    path = run_trial(config, "W1", tmp_path, backend=FakeLab())
    result = json.loads((path / "metadata.json").read_text())
    assert len(result.get("source_fingerprint_sha256", "")) == 64
    assert result["source_revision"] is None or len(result["source_revision"]) == 40
    assert result["upstream_base_commit"] == "4f216a776a700c39d7d3d58c8c2b5a4ac21a3cca"


def test_controller_waits_for_trial_start_without_finalizing_future_window():
    from experiments.controller import Controller

    config = load_config(Path("experiments/configs/A.json"))
    c = Controller(config, ["10.0.0.2"], 103)
    assert c.advance(103, 100.2) == []
    assert c.detections == []
    assert c.next_window == 103


def test_live_backend_success_has_complete_window_grid_and_cleanup(
    tmp_path, monkeypatch
):
    import experiments.docker_lab as module
    from experiments.runner import run_trial

    clock = FakeClock()
    monkeypatch.setattr(module.time, "time", clock.time)
    monkeypatch.setattr(module.time, "sleep", clock.sleep)
    lab = SimulatedDocker(clock)
    config = load_config(Path("experiments/configs/A.json"))
    path = run_trial(config, "W1", tmp_path, trial_id="completed", backend=lab)
    metadata = json.loads((path / "metadata.json").read_text())
    records = [
        json.loads(x) for x in (path / "detections.jsonl").read_text().splitlines()
    ]
    assert metadata["status"] == "complete" and lab.closed
    assert metadata["image_ids"] == lab.image_ids()
    assert set(metadata["package_versions"]) == {
        "flask",
        "gunicorn",
        "requests",
        "httpx",
        "pandas",
        "matplotlib",
    }
    assert len(records) == config["duration_seconds"] * 2
    assert all(not x["flagged"] for x in records)


def test_trial_entry_logs_actual_first_request_and_honors_end(tmp_path, monkeypatch):
    from datetime import datetime
    from workload import client, trial_entry

    original_client = httpx.AsyncClient
    dispatched = []

    async def handler(request):
        dispatched.append(time.time())
        return httpx.Response(200)

    class DelayedClient(original_client):
        async def __aenter__(self):
            await asyncio.sleep(0.03)
            return await super().__aenter__()

    monkeypatch.setattr(client, "DATA_DIR", tmp_path)
    monkeypatch.setattr(client, "resolve_output_path", lambda name: tmp_path / name)
    monkeypatch.setattr(
        client.httpx,
        "AsyncClient",
        lambda **kwargs: DelayedClient(
            transport=httpx.MockTransport(handler), **kwargs
        ),
    )
    start = time.time() + 0.01
    end = start + 0.12
    code = trial_entry.main(
        [
            "legitimate",
            str(start),
            str(end),
            "--target",
            "http://server/work",
            "--concurrency",
            "1",
            "--output",
            "requests.jsonl",
            "--profile",
            "steady",
            "--rate-rps",
            "100",
        ]
    )
    rows = [
        json.loads(x) for x in (tmp_path / "requests.jsonl").read_text().splitlines()
    ]
    timestamps = [
        datetime.fromisoformat(x["timestamp_utc"].replace("Z", "+00:00")).timestamp()
        for x in rows
    ]
    event = json.loads((tmp_path / "legitimate.events.json").read_text())
    assert code == 0 and timestamps
    assert all(t < end for t in timestamps)
    assert event["start_epoch"] == min(timestamps)
    assert event["end_epoch"] == end


def test_provenance_works_for_downloaded_zip_without_git(monkeypatch):
    import experiments.runner as module

    def no_git(*args, **kwargs):
        raise FileNotFoundError("git unavailable")

    monkeypatch.setattr(module.subprocess, "check_output", no_git)
    result = module.source_provenance()
    assert result["source_revision"] is None
    assert len(result["source_fingerprint_sha256"]) == 64
