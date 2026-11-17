"""Epoch barrier and absolute dispatch deadline for the existing phase 3 generator."""

from __future__ import annotations
import asyncio
from datetime import datetime
import json
import math
import sys
import time
from workload import client, flood


def main(argv=None):
    role, start, end, *args = sys.argv[1:] if argv is None else argv
    start, end = float(start), float(end)
    if (
        role not in ("legitimate", "flood")
        or not all(map(math.isfinite, (start, end)))
        or end <= start
    ):
        raise ValueError("expected legitimate/flood and increasing finite epoch bounds")
    parser = flood._parser() if role == "flood" else client._parser()
    parsed = parser.parse_args(["--duration-seconds", str(end - start), *args])
    config = client.WorkloadConfig(
        target=parsed.target,
        duration_seconds=end - start,
        concurrency=parsed.concurrency,
        profile="steady" if role == "flood" else parsed.profile,
        output=parsed.output,
        rate_rps=parsed.rate_rps,
        baseline_rps=getattr(parsed, "baseline_rps", None),
        peak_rps=getattr(parsed, "peak_rps", None),
        ramp_up_seconds=getattr(parsed, "ramp_up_seconds", None),
        ramp_down_seconds=getattr(parsed, "ramp_down_seconds", None),
    )
    (flood.validate_flood_config if role == "flood" else client.validate_config)(config)
    output_path = client.resolve_output_path(config.output)
    event_path = client.DATA_DIR / f"{role}.events.json"
    record = dict(scheduled_start_epoch=start, start_epoch=None, end_epoch=end)
    with output_path.open("x", encoding="utf-8", newline="\n") as output:

        async def execute():
            limits = client.httpx.Limits(
                max_connections=config.concurrency,
                max_keepalive_connections=config.concurrency,
            )
            async with client.httpx.AsyncClient(
                limits=limits,
                timeout=client.httpx.Timeout(client.REQUEST_TIMEOUT_SECONDS),
                trust_env=False,
            ) as http:
                await asyncio.sleep(max(0, start - time.time()))
                if time.time() >= end:
                    raise RuntimeError("workload missed its start barrier")
                event_path.write_text(json.dumps(record), encoding="utf-8")
                await client.run_workload(
                    config,
                    output,
                    http,
                    workload=role,
                    profile="constant_rate" if role == "flood" else config.profile,
                    stop_at_epoch=end,
                )

        try:
            asyncio.run(execute())
        finally:
            record["finished_epoch"] = time.time()
            # The log stores request-start timestamps even if requests finish out of order.
            output.flush()
            records = [
                json.loads(line)
                for line in output_path.read_text().splitlines()
                if line.strip()
            ]
            if records:
                record["start_epoch"] = min(
                    datetime.fromisoformat(
                        r["timestamp_utc"].replace("Z", "+00:00")
                    ).timestamp()
                    for r in records
                )
            event_path.write_text(json.dumps(record), encoding="utf-8")
    if record["start_epoch"] is None:
        raise RuntimeError("workload sent no requests")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
