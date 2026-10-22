"""Phase 3: Tests for the workload flood runner, 
including validation of configuration limits and shared JSONL schema for request records.
"""
import asyncio
import io
import json

import httpx
import pytest

from workload.client import GENERATOR_VERSION, WorkloadConfig, run_workload
from workload.flood import (
    MAX_CONCURRENCY,
    MAX_DURATION_SECONDS,
    MAX_RATE_RPS,
    validate_flood_config,
)


def flood_config(**overrides):
    values = {
        "target": "http://server/work",
        "duration_seconds": 0.05,
        "concurrency": 2,
        "profile": "steady",
        "output": "unused.jsonl",
        "rate_rps": 40.0,
    }
    values.update(overrides)
    return WorkloadConfig(**values)


@pytest.mark.parametrize(
    ("override", "message"),
    [
        ({"duration_seconds": MAX_DURATION_SECONDS + 1}, "duration cannot exceed"),
        ({"concurrency": MAX_CONCURRENCY + 1}, "concurrency cannot exceed"),
        ({"rate_rps": MAX_RATE_RPS + 1}, "rate cannot exceed"),
        ({"target": "http://localhost/work"}, "exactly http://server/work"),
    ],
)
def test_rejects_unsafe_or_out_of_lab_configuration(override, message):
    with pytest.raises(ValueError, match=message):
        validate_flood_config(flood_config(**override))


def test_records_flood_request_with_shared_jsonl_schema():
    async def handler(request):
        return httpx.Response(200, request=request)

    async def scenario():
        config = flood_config(rate_rps=40)
        output = io.StringIO()
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await run_workload(
                config,
                output,
                client,
                workload="flood",
                profile="constant_rate",
            )
        return [json.loads(line) for line in output.getvalue().splitlines()]

    records = asyncio.run(scenario())
    assert records
    assert all(record["schema_version"] == 1 for record in records)
    assert all(record["generator_version"] == GENERATOR_VERSION for record in records)
    assert all(record["workload"] == "flood" for record in records)
    assert all(record["profile"] == "constant_rate" for record in records)
    assert all(record["config"]["rate_rps"] == 40 for record in records)
    assert all(record["config"]["concurrency"] == 2 for record in records)
    assert all(record["config"]["profile"] == "constant_rate" for record in records)
    assert all(record["path"] == "/work" and record["method"] == "GET" for record in records)
