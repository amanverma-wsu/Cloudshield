"""Docker-only backend: traffic and nft changes stay inside the internal lab."""

from __future__ import annotations
import json
import math
import os
from pathlib import Path
import shlex
import subprocess
import time
from detect.traffic_monitor import parse_access_record
from limiter.rate_limiter import (
    RateLimit,
    nft_setup_commands,
    nft_apply_command,
    nft_remove_command,
)
from experiments.config import ROOT
from experiments.controller import Controller


def parse_image_id(text):
    """Accept a Docker content id and reject tags or empty inspect output."""
    image = text.strip()
    digest = image.removeprefix("sha256:")
    if (
        digest == image
        or len(digest) != 64
        or any(character not in "0123456789abcdef" for character in digest)
    ):
        raise RuntimeError(f"unexpected image id {image!r}")
    return image


def dump_jsonl(path, records):
    with Path(path).open("w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, sort_keys=True, allow_nan=False) + "\n")


class AccessTail:
    """Read only complete records; a final read runs after Nginx has stopped."""

    def __init__(self, path, end_epoch):
        self.path = Path(path)
        self.end_epoch = end_epoch
        self.offset = 0
        self.pending = ""

    def read_into(self, controller, *, final=False):
        if self.path.exists():
            if self.path.stat().st_size < self.offset:
                raise ValueError("access log was unexpectedly truncated")
            with self.path.open(encoding="utf-8") as source:
                source.seek(self.offset)
                self.pending += source.read()
                self.offset = source.tell()
            *lines, self.pending = self.pending.split("\n")
            for line in lines:
                if not line.strip():
                    continue
                obs = parse_access_record(line)
                if obs and obs.observed_at_epoch < self.end_epoch:
                    controller.observe(str(obs.source_ip), obs.observed_at_epoch)
        if final and self.pending.strip():
            raise ValueError("incomplete access log record after Nginx shutdown")


class DockerLab:
    def __init__(self):
        self.env = dict(os.environ)
        self.processes = []
        self.handles = []
        self.initialized = False
        self.prefix = [
            "docker",
            "compose",
            "--project-name",
            "cs-phase67",
            "-f",
            str(ROOT / "lab/docker-compose.yml"),
            "-f",
            str(ROOT / "experiments/compose.trial.yml"),
        ]

    def command(self, *args, check=True, timeout=120):
        result = subprocess.run(
            [*self.prefix, *args],
            env=self.env,
            cwd=ROOT,
            text=True,
            capture_output=True,
            timeout=timeout,
        )
        if check and result.returncode:
            raise RuntimeError(
                f"Docker command failed ({args[0]}): {result.stderr.strip() or result.stdout.strip()}"
            )
        return result.stdout

    def spawn(self, service, args, directory, name):
        handle = (directory / f"{name}.stderr.log").open("w", encoding="utf-8")
        self.handles.append(handle)
        p = subprocess.Popen(
            [*self.prefix, "exec", "-T", service, *args],
            env=self.env,
            cwd=ROOT,
            stdout=handle,
            stderr=handle,
            text=True,
        )
        self.processes.append(p)
        return p

    @staticmethod
    def capture_command():
        # The capture user must be able to create and rotate files in the bind mount.
        return [
            "tcpdump",
            "-Z",
            "root",
            "-U",
            "-i",
            "eth0",
            "-n",
            "-s",
            "96",
            "-C",
            "5",
            "-W",
            "2",
            "-w",
            "/data/traffic.pcap",
            "tcp",
            "port",
            "80",
        ]

    @staticmethod
    def check_capture(process):
        if process.poll() is not None:
            raise RuntimeError(
                "packet capture exited before shutdown; see capture.stderr.log"
            )

    def setup_limiter(self, c):
        rules = nft_setup_commands(
            RateLimit(c["limiter"]["rate_per_second"], c["limiter"]["burst"])
        )[:3]
        # The phase 5 scaffold has a shared bucket; key the actual live bucket by source IP.
        rules.append(
            f"nft add rule inet cloudshield ratelimit tcp dport 80 ip saddr @cs_limited meter cs_by_source {{ ip saddr limit rate over {c['limiter']['rate_per_second']}/second burst {c['limiter']['burst']} packets }} drop"
        )
        for rule in rules:
            self.command("exec", "-T", "server", *shlex.split(rule))

    def _source_ip(self, service):
        container = self.command("ps", "-q", service).strip()
        r = subprocess.run(
            ["docker", "inspect", container],
            capture_output=True,
            text=True,
            check=True,
            timeout=15,
        )
        networks = json.loads(r.stdout)[0]["NetworkSettings"]["Networks"]
        if len(networks) != 1:
            raise RuntimeError("trial host must have exactly one lab network")
        network = next(iter(networks))
        inspect = subprocess.run(
            ["docker", "network", "inspect", network],
            capture_output=True,
            text=True,
            check=True,
            timeout=15,
        )
        if not json.loads(inspect.stdout)[0]["Internal"]:
            raise RuntimeError("refusing noninternal network")
        return next(iter(networks.values()))["IPAddress"]

    def image_ids(self):
        """Image ids of the server, client, and flood containers that are running."""
        ids = {}
        for service in ("server", "client", "flood"):
            lines = [
                line.strip()
                for line in self.command("ps", "-q", service).splitlines()
                if line.strip()
            ]
            if len(lines) != 1:
                raise RuntimeError(f"expected one container for {service}")
            ids[service] = self._container_image_id(lines[0])
        return ids

    @staticmethod
    def _container_image_id(container):
        result = subprocess.run(
            ["docker", "inspect", "--format", "{{.Image}}", container],
            capture_output=True,
            text=True,
            check=True,
            timeout=15,
        )
        return parse_image_id(result.stdout)

    def run(self, c, workload, directory):
        directory = directory.resolve()
        self.env.update(
            CS_TRIAL_DIRECTORY=str(directory),
            CS_SERVER_CPUS=str(c["server_cpus"]),
            CS_WORK_ITERATIONS=str(c["work_iterations"]),
        )
        nginx = (
            (ROOT / "server/nginx.conf")
            .read_text()
            .replace(
                "access_log /dev/stdout cloudshield_json;",
                "access_log /data/access.jsonl cloudshield_json;",
            )
        )
        # Inactivity timeouts reduce log delay; final log reconciliation enforces completeness.
        nginx = nginx.replace(
            "location = /work {",
            "location = /work {\n            proxy_connect_timeout 1s;\n            proxy_send_timeout 1s;\n            proxy_read_timeout 1s;",
        )
        (directory / "nginx.conf").write_text(nginx)
        self.initialized = True
        self.command("down", "--remove-orphans")
        self.command("up", "-d", "--build", "--force-recreate", timeout=600)
        deadline = time.monotonic() + 45
        while True:
            if self.command(
                "exec",
                "-T",
                "client",
                "curl",
                "--fail",
                "--silent",
                "--max-time",
                "2",
                "http://server/healthz",
                check=False,
            ).strip():
                break
            if time.monotonic() > deadline:
                raise RuntimeError("server did not become healthy")
            time.sleep(0.25)
        self.image_ids_recorded = self.image_ids()
        sources = {
            role: self._source_ip(service)
            for role, service in [("legitimate", "client"), ("flood", "flood")]
        }
        self.setup_limiter(c)
        capture = self.spawn("server", self.capture_command(), directory, "capture")
        time.sleep(0.2)
        self.check_capture(capture)
        start = math.ceil(time.time()) + 2
        end = start + c["duration_seconds"]
        ctrl = Controller(c, list(sources.values()), start)
        common = [
            "--target",
            c["target"],
            "--concurrency",
            str(c["client_concurrency"]),
            "--output",
            "requests.jsonl",
        ]
        if workload == "W2":
            ramp = min(5, c["duration_seconds"] / 3)
            common += [
                "--profile",
                "spike",
                "--baseline-rps",
                str(c["legitimate_rps"]),
                "--peak-rps",
                str(c["spike_rps"]),
                "--ramp-up-seconds",
                str(ramp),
                "--ramp-down-seconds",
                str(ramp),
            ]
        else:
            common += ["--profile", "steady", "--rate-rps", str(c["legitimate_rps"])]
        jobs = [
            self.spawn(
                "client",
                [
                    "python",
                    "-m",
                    "workload.trial_entry",
                    "legitimate",
                    str(start),
                    str(end),
                    *common,
                ],
                directory,
                "client",
            )
        ]
        if workload == "W3":
            fs = start + c["flood_start_seconds"]
            fe = fs + c["flood_duration_seconds"]
            jobs.append(
                self.spawn(
                    "flood",
                    [
                        "python",
                        "-m",
                        "workload.trial_entry",
                        "flood",
                        str(fs),
                        str(fe),
                        "--target",
                        c["target"],
                        "--concurrency",
                        str(c["flood_concurrency"]),
                        "--rate-rps",
                        str(c["flood_rps"]),
                        "--output",
                        "flood.jsonl",
                    ],
                    directory,
                    "flood",
                )
            )
        else:
            (directory / "flood.jsonl").write_text("")
        access = AccessTail(directory / "access.jsonl", end)
        applied = 0
        stats_at = 0
        try:
            with (directory / "resources.jsonl").open(
                "w", encoding="utf-8"
            ) as resources:
                while True:
                    self.check_capture(capture)
                    access.read_into(ctrl)
                    now = time.time()
                    ctrl.advance(
                        max(start, min(end, math.floor(now - c["lateness_seconds"]))),
                        now,
                    )
                    for action in ctrl.actions[applied:]:
                        command = (
                            nft_apply_command
                            if action["action"] == "apply"
                            else nft_remove_command
                        )
                        self.command(
                            "exec",
                            "-T",
                            "server",
                            *shlex.split(
                                command(
                                    __import__("ipaddress").ip_address(
                                        action["source_ip"]
                                    )
                                )
                            ),
                        )
                        action["applied_at_epoch"] = time.time()
                    applied = len(ctrl.actions)
                    for job in jobs:
                        if job.poll() not in (None, 0):
                            raise RuntimeError(
                                "workload failed; see generator stderr logs"
                            )
                    if now >= stats_at:
                        raw = self.command(
                            "stats", "--no-stream", "--format", "json", timeout=15
                        )
                        for line in raw.splitlines():
                            if line.strip():
                                resources.write(
                                    json.dumps(
                                        dict(
                                            observed_at_epoch=time.time(),
                                            stats=json.loads(line),
                                        )
                                    )
                                    + "\n"
                                )
                        resources.flush()
                        stats_at = time.time() + 1
                    if ctrl.next_window >= end and all(job.poll() == 0 for job in jobs):
                        break
                    if now > end + 15:
                        raise RuntimeError("workloads did not drain before deadline")
                    time.sleep(0.1)
            self.check_capture(capture)
            self.command(
                "exec", "-T", "server", "pkill", "-INT", "tcpdump", check=False
            )
            returncode = capture.wait(timeout=10)
            if returncode != 0:
                raise RuntimeError(
                    f"packet capture shutdown status {returncode}; see capture.stderr.log"
                )
            if not any(p.stat().st_size > 24 for p in directory.glob("traffic.pcap*")):
                raise RuntimeError("packet capture contains no packets")
            # A stopped Nginx cannot append another late observation after our final read.
            self.command("stop", "--timeout", "15", "server")
            access.read_into(ctrl, final=True)
        finally:
            dump_jsonl(directory / "counts.jsonl", ctrl.counts)
            dump_jsonl(directory / "detections.jsonl", ctrl.detections)
            dump_jsonl(directory / "actions.jsonl", ctrl.actions)
        intervals = []
        if workload == "W3":
            event = json.loads((directory / "flood.events.json").read_text())
            intervals = [
                dict(
                    source_ip=sources["flood"],
                    start_epoch=event["start_epoch"],
                    end_epoch=event["end_epoch"],
                )
            ]
        return dict(
            start_epoch=start,
            end_epoch=end,
            sources=sources,
            flood_intervals=intervals,
            decision_lateness_seconds=c["lateness_seconds"],
            capture_snaplen=96,
            resource_stats="Docker stats sampled approximately every second",
            image_ids=self.image_ids_recorded,
        )

    def close(self):
        try:
            if self.initialized:
                self.command("down", "--remove-orphans", timeout=60)
        finally:
            for p in self.processes:
                if p.poll() is None:
                    p.terminate()
                    try:
                        p.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        p.kill()
                        p.wait()
            for h in self.handles:
                h.close()
