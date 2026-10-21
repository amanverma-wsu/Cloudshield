"""Phase 3: tests target and rate validation, spike rate calculation,
logging both HTTP responses and transport errors, and the overall workload runner.

Also includes tests for invalid targets/rates/profiles, flood safety limits, 
spike schedules, concurrency, HTTP and transport outcomes, and the JSONL schema.
"""

import asyncio
import io
import json

import httpx
import pytest

from workload.client import (
    GENERATOR_VERSION,
    WorkloadConfig,
    rate_at,
    resolve_output_path,
    run_workload,
    validate_config,
)


def steady_config(**overrides):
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


def test_rejects_target_outside_lab_work_endpoint():
    with pytest.raises(ValueError, match="exactly http://server/work"):
        validate_config(steady_config(target="http://example.com/work"))


def test_rejects_non_positive_rate():
    with pytest.raises(ValueError, match="rate-rps"):
        validate_config(steady_config(rate_rps=0))


def test_output_filename_is_confined_to_data_directory(tmp_path):
    assert resolve_output_path("requests.jsonl", tmp_path) == tmp_path / "requests.jsonl"


@pytest.mark.parametrize("filename", ["../outside.jsonl", "nested/requests.jsonl", "requests.csv"])
def test_rejects_output_path_outside_data_filename_contract(filename, tmp_path):
    with pytest.raises(ValueError, match="inside the ignored data directory"):
        resolve_output_path(filename, tmp_path)


def test_spike_rate_is_linear_with_peak_hold():
    config = steady_config(
        profile="spike",
        rate_rps=None,
        baseline_rps=2.0,
        peak_rps=10.0,
        ramp_up_seconds=2.0,
        ramp_down_seconds=2.0,
        duration_seconds=8.0,
    )
    validate_config(config)

    assert rate_at(config, 0) == 2.0
    assert rate_at(config, 1) == 6.0
    assert rate_at(config, 2) == 10.0
    assert rate_at(config, 5) == 10.0
    assert rate_at(config, 7) == 6.0


def test_spike_schedule_is_reproducible_for_same_configuration():
    config = steady_config(
        profile="spike",
        rate_rps=None,
        baseline_rps=2.0,
        peak_rps=10.0,
        ramp_up_seconds=2.0,
        ramp_down_seconds=2.0,
        duration_seconds=8.0,
    )
    sample_times = [0, 0.5, 1, 2, 4, 6, 7, 7.5]

    first_run = [rate_at(config, elapsed) for elapsed in sample_times]
    second_run = [rate_at(config, elapsed) for elapsed in sample_times]

    assert first_run == second_run


def test_rejects_spike_ramps_longer_than_duration():
    config = steady_config(
        profile="spike",
        rate_rps=None,
        baseline_rps=2.0,
        peak_rps=10.0,
        ramp_up_seconds=4.0,
        ramp_down_seconds=4.0,
        duration_seconds=7.0,
    )
    with pytest.raises(ValueError, match="cannot exceed"):
        validate_config(config)


def test_records_raw_jsonl_for_http_response_and_transport_error():
    request_count = 0

    async def handler(request):
        nonlocal request_count
        request_count += 1
        if request_count == 2:
            raise httpx.ConnectError("connection unavailable", request=request)
        return httpx.Response(503, request=request)

    async def scenario():
        config = steady_config(duration_seconds=0.05, rate_rps=40)
        output = io.StringIO()
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            await run_workload(config, output, client)
        return [json.loads(line) for line in output.getvalue().splitlines()]

    records = asyncio.run(scenario())
    assert records
    first_record = records[0]
    assert first_record["schema_version"] == 1
    assert first_record["generator_version"] == GENERATOR_VERSION
    assert first_record["timestamp_utc"].endswith("Z")
    assert first_record["duration_ms"] >= 0
    assert first_record["request_index"] == 1
    assert first_record["workload"] == "legitimate"
    assert first_record["profile"] == "steady"
    assert first_record["config"] == {
        "target": "http://server/work",
        "duration_seconds": 0.05,
        "concurrency": 2,
        "profile": "steady",
        "rate_rps": 40.0,
        "baseline_rps": None,
        "peak_rps": None,
        "ramp_up_seconds": None,
        "ramp_down_seconds": None,
    }
    assert first_record["method"] == "GET"
    assert first_record["path"] == "/work"
    assert first_record["status_code"] == 503
    assert first_record["error"] is None
    assert any(record["error"] and record["error"]["type"] == "ConnectError" for record in records)
    assert all(record["status_code"] is None for record in records if record["error"])


def test_runner_respects_concurrency_limit_and_emits_ordered_indices():
    active_requests = 0
    maximum_active_requests = 0

    async def handler(request):
        nonlocal active_requests, maximum_active_requests
        active_requests += 1
        maximum_active_requests = max(maximum_active_requests, active_requests)
        await asyncio.sleep(0.02)
        active_requests -= 1
        return httpx.Response(200, request=request)

    async def scenario():
        config = steady_config(duration_seconds=0.08, concurrency=2, rate_rps=200)
        output = io.StringIO()
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await run_workload(config, output, client)
        return [json.loads(line) for line in output.getvalue().splitlines()]

    records = asyncio.run(scenario())
    indices = [record["request_index"] for record in records]
    assert 1 < maximum_active_requests <= 2
    assert indices == list(range(1, len(indices) + 1))
    assert all(record["status_code"] == 200 for record in records)
