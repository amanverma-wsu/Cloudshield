"""Async legitimate-client workload generator for the isolated CloudShield lab."""
from __future__ import annotations

import argparse
import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import sys
import time
from typing import TextIO
from urllib.parse import urlsplit

import httpx

SCHEMA_VERSION = 1
GENERATOR_VERSION = "0.1.0"
REQUEST_TIMEOUT_SECONDS = 10.0
DATA_DIR = Path(
    os.environ.get("CLOUDSHIELD_DATA_DIR", Path(__file__).resolve().parents[1] / "data")
).resolve()


@dataclass(frozen=True)
class WorkloadConfig:
    target: str
    duration_seconds: float
    concurrency: int
    profile: str
    output: str
    rate_rps: float | None = None
    baseline_rps: float | None = None
    peak_rps: float | None = None
    ramp_up_seconds: float | None = None
    ramp_down_seconds: float | None = None


def validate_config(config: WorkloadConfig) -> None:
    parsed = urlsplit(config.target)
    if (
        parsed.scheme != "http"
        or parsed.hostname != "server"
        or parsed.port is not None
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path != "/work"
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("target must be exactly http://server/work on the isolated lab network")
    if not math.isfinite(config.duration_seconds) or config.duration_seconds <= 0:
        raise ValueError("duration must be a finite number greater than zero")
    if config.concurrency <= 0:
        raise ValueError("concurrency must be greater than zero")
    if not config.output:
        raise ValueError("output path is required")

    if config.profile == "steady":
        if not _positive_finite(config.rate_rps):
            raise ValueError("steady profile requires a finite --rate-rps greater than zero")
    elif config.profile == "spike":
        if not _positive_finite(config.baseline_rps):
            raise ValueError("spike profile requires a finite --baseline-rps greater than zero")
        if not _positive_finite(config.peak_rps):
            raise ValueError("spike profile requires a finite --peak-rps greater than zero")
        if config.peak_rps <= config.baseline_rps:
            raise ValueError("peak rate must be greater than baseline rate")
        if not _positive_finite(config.ramp_up_seconds):
            raise ValueError("spike profile requires a finite --ramp-up-seconds greater than zero")
        if not _positive_finite(config.ramp_down_seconds):
            raise ValueError("spike profile requires a finite --ramp-down-seconds greater than zero")
        if config.ramp_up_seconds + config.ramp_down_seconds > config.duration_seconds:
            raise ValueError("ramp-up and ramp-down durations cannot exceed the total duration")
    else:
        raise ValueError("profile must be 'steady' or 'spike'")


def _positive_finite(value: float | None) -> bool:
    return value is not None and math.isfinite(value) and value > 0


def resolve_output_path(filename: str, data_dir: Path = DATA_DIR) -> Path:
    path = Path(filename)
    if path.is_absolute() or path.name != filename or path.suffix.lower() != ".jsonl":
        raise ValueError("output must be a .jsonl filename inside the ignored data directory")
    return data_dir / path


def rate_at(config: WorkloadConfig, elapsed_seconds: float) -> float:
    """Return the configured paced rate at elapsed time in a workload."""
    if config.profile == "steady":
        assert config.rate_rps is not None
        return config.rate_rps

    assert config.baseline_rps is not None
    assert config.peak_rps is not None
    assert config.ramp_up_seconds is not None
    assert config.ramp_down_seconds is not None

    if elapsed_seconds < config.ramp_up_seconds:
        fraction = elapsed_seconds / config.ramp_up_seconds
        return config.baseline_rps + (config.peak_rps - config.baseline_rps) * fraction

    ramp_down_start = config.duration_seconds - config.ramp_down_seconds
    if elapsed_seconds < ramp_down_start:
        return config.peak_rps

    fraction = (elapsed_seconds - ramp_down_start) / config.ramp_down_seconds
    return config.peak_rps + (config.baseline_rps - config.peak_rps) * fraction


def _utc_timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _request_config(config: WorkloadConfig, profile: str) -> dict[str, float | int | str | None]:
    return {
        "target": config.target,
        "duration_seconds": config.duration_seconds,
        "concurrency": config.concurrency,
        "profile": profile,
        "rate_rps": config.rate_rps,
        "baseline_rps": config.baseline_rps,
        "peak_rps": config.peak_rps,
        "ramp_up_seconds": config.ramp_up_seconds,
        "ramp_down_seconds": config.ramp_down_seconds,
    }


async def _record_request(
    client: httpx.AsyncClient,
    config: WorkloadConfig,
    output: TextIO,
    request_index: int,
    workload: str,
    profile: str,
    stop_at_epoch: float | None = None,
) -> None:
    if stop_at_epoch is not None and time.time() >= stop_at_epoch:
        return
    started_at = asyncio.get_running_loop().time()
    timestamp_utc = _utc_timestamp()
    status_code: int | None = None
    error: dict[str, str] | None = None
    try:
        response = await client.get(config.target)
        status_code = response.status_code
    except httpx.RequestError as exc:
        error = {
            "type": type(exc).__name__,
            "message": str(exc)[:500],
        }
    duration_ms = (asyncio.get_running_loop().time() - started_at) * 1000
    record = {
        "schema_version": SCHEMA_VERSION,
        "generator_version": GENERATOR_VERSION,
        "timestamp_utc": timestamp_utc,
        "duration_ms": round(duration_ms, 3),
        "request_index": request_index,
        "workload": workload,
        "profile": profile,
        "config": _request_config(config, profile),
        "method": "GET",
        "path": "/work",
        "status_code": status_code,
        "error": error,
    }
    output.write(json.dumps(record, separators=(",", ":")) + "\n")
    output.flush()


async def run_workload(
    config: WorkloadConfig,
    output: TextIO,
    client: httpx.AsyncClient,
    *,
    workload: str = "legitimate",
    profile: str | None = None,
    stop_at_epoch: float | None = None,
) -> None:
    validate_config(config)
    if stop_at_epoch is not None and not math.isfinite(stop_at_epoch):
        raise ValueError("stop_at_epoch must be finite")
    loop = asyncio.get_running_loop()
    started_at = loop.time()
    next_request_at = started_at
    request_index = 0
    in_flight: set[asyncio.Task[None]] = set()

    while True:
        now = loop.time()
        elapsed = now - started_at
        if elapsed >= config.duration_seconds or (stop_at_epoch is not None and time.time() >= stop_at_epoch):
            break

        if len(in_flight) >= config.concurrency:
            completed, in_flight = await asyncio.wait(
                in_flight,
                return_when=asyncio.FIRST_COMPLETED,
            )
            await asyncio.gather(*completed)
            continue

        if now < next_request_at:
            delay = next_request_at - now
            if stop_at_epoch is not None:
                delay = min(delay, max(0, stop_at_epoch - time.time()))
            await asyncio.sleep(delay)
            now = loop.time()
            elapsed = now - started_at
            if elapsed >= config.duration_seconds or (stop_at_epoch is not None and time.time() >= stop_at_epoch):
                break

        request_index += 1
        task = asyncio.create_task(
            _record_request(
                client,
                config,
                output,
                request_index,
                workload,
                profile or config.profile,
                stop_at_epoch,
            )
        )
        in_flight.add(task)

        interval = 1.0 / rate_at(config, elapsed)
        next_request_at = max(next_request_at, now) + interval

    if in_flight:
        await asyncio.gather(*in_flight)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Generate legitimate HTTP traffic inside the CloudShield lab.")
    parser.add_argument("--target", required=True, help="must be exactly http://server/work")
    parser.add_argument("--duration-seconds", required=True, type=float)
    parser.add_argument("--concurrency", required=True, type=int, help="maximum in-flight requests")
    parser.add_argument("--profile", required=True, choices=("steady", "spike"))
    parser.add_argument("--rate-rps", type=float, help="steady profile's paced target rate")
    parser.add_argument("--baseline-rps", type=float, help="spike profile baseline rate")
    parser.add_argument("--peak-rps", type=float, help="spike profile peak rate")
    parser.add_argument("--ramp-up-seconds", type=float, help="spike profile ramp-up duration")
    parser.add_argument("--ramp-down-seconds", type=float, help="spike profile ramp-down duration")
    parser.add_argument(
        "--output",
        required=True,
        help="new .jsonl filename under the ignored data directory; existing files are not overwritten",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    config = WorkloadConfig(
        target=args.target,
        duration_seconds=args.duration_seconds,
        concurrency=args.concurrency,
        profile=args.profile,
        output=args.output,
        rate_rps=args.rate_rps,
        baseline_rps=args.baseline_rps,
        peak_rps=args.peak_rps,
        ramp_up_seconds=args.ramp_up_seconds,
        ramp_down_seconds=args.ramp_down_seconds,
    )
    try:
        validate_config(config)
        output_path = resolve_output_path(config.output)
        with output_path.open("x", encoding="utf-8", newline="\n") as output:
            limits = httpx.Limits(
                max_connections=config.concurrency,
                max_keepalive_connections=config.concurrency,
            )
            timeout = httpx.Timeout(REQUEST_TIMEOUT_SECONDS)
            async def execute() -> None:
                async with httpx.AsyncClient(
                    limits=limits,
                    timeout=timeout,
                    trust_env=False,
                ) as client:
                    await run_workload(config, output, client)

            asyncio.run(execute())
    except (OSError, ValueError) as exc:
        print(f"client: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
