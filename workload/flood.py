"""Bounded async HTTP request generator for the isolated CloudShield lab."""
from __future__ import annotations

import argparse
import asyncio
import sys

import httpx

from workload.client import (
    REQUEST_TIMEOUT_SECONDS,
    WorkloadConfig,
    resolve_output_path,
    run_workload,
    validate_config,
)

MAX_DURATION_SECONDS = 60.0
MAX_CONCURRENCY = 8
MAX_RATE_RPS = 20.0


def validate_flood_config(config: WorkloadConfig) -> None:
    validate_config(config)
    if config.profile != "steady":
        raise ValueError("flood profile must be steady")
    if config.duration_seconds > MAX_DURATION_SECONDS:
        raise ValueError(f"duration cannot exceed the safety limit of {MAX_DURATION_SECONDS:g} seconds")
    if config.concurrency > MAX_CONCURRENCY:
        raise ValueError(f"concurrency cannot exceed the safety limit of {MAX_CONCURRENCY}")
    assert config.rate_rps is not None
    if config.rate_rps > MAX_RATE_RPS:
        raise ValueError(f"rate cannot exceed the safety limit of {MAX_RATE_RPS:g} requests per second")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Generate a bounded HTTP request workload inside the CloudShield lab."
    )
    parser.add_argument("--target", required=True, help="must be exactly http://server/work")
    parser.add_argument("--duration-seconds", required=True, type=float, help="maximum 60 seconds")
    parser.add_argument("--concurrency", required=True, type=int, help="maximum 8 in-flight requests")
    parser.add_argument("--rate-rps", required=True, type=float, help="paced target rate; maximum 20 requests/second")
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
        profile="steady",
        output=args.output,
        rate_rps=args.rate_rps,
    )
    try:
        validate_flood_config(config)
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
                    await run_workload(
                        config,
                        output,
                        client,
                        workload="flood",
                        profile="constant_rate",
                    )

            asyncio.run(execute())
    except (OSError, ValueError) as exc:
        print(f"flood: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
