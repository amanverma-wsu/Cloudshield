"""Phase 4: parse Nginx request records into monitor observations."""
import json

import pytest

from detect.traffic_monitor import (
    count_by_source_window,
    parse_access_record,
)


def access_record(**overrides):
    record = {
        "schema_version": 1,
        "completed_at_epoch": 100.25,
        "request_time_seconds": 0.125,
        "source_ip": "192.0.2.17",
        "method": "GET",
        "uri": "/work",
        "status": 200,
    }
    record.update(overrides)
    return json.dumps(record)


def work_observation(**overrides):
    observation = parse_access_record(access_record(**overrides))
    assert observation is not None
    return observation


def test_parses_work_record_into_source_ip_and_request_start_time():
    observation = parse_access_record(access_record())

    assert str(observation.source_ip) == "192.0.2.17"
    assert observation.observed_at_epoch == 100.125


def test_parses_ipv6_source_address():
    observation = parse_access_record(access_record(source_ip="2001:db8::17"))

    assert str(observation.source_ip) == "2001:db8::17"


def test_counts_requests_per_source_and_epoch_aligned_window():
    observations = [
        work_observation(completed_at_epoch=100.25, request_time_seconds=0),
        work_observation(completed_at_epoch=100.75, request_time_seconds=0),
        work_observation(completed_at_epoch=101.0, request_time_seconds=0),
        work_observation(
            completed_at_epoch=100.5,
            request_time_seconds=0,
            source_ip="192.0.2.18",
        ),
    ]

    counts = count_by_source_window(observations)

    assert [
        (str(item.source_ip), item.window_start_epoch, item.request_count)
        for item in counts
    ] == [
        ("192.0.2.17", 100, 2),
        ("192.0.2.18", 100, 1),
        ("192.0.2.17", 101, 1),
    ]


def test_counts_boundary_timestamp_in_window_starting_at_boundary():
    observation = work_observation(completed_at_epoch=101.0, request_time_seconds=0)

    counts = count_by_source_window([observation])

    assert counts[0].window_start_epoch == 101
    assert counts[0].request_count == 1


def test_empty_observations_produce_no_window_counts():
    assert count_by_source_window([]) == []


@pytest.mark.parametrize("uri", ["/healthz", "/", "/work/"])
def test_ignores_records_outside_exact_work_endpoint(uri):
    assert parse_access_record(access_record(uri=uri)) is None


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"source_ip": "not-an-ip"}, "valid IP address"),
        ({"completed_at_epoch": float("inf")}, "completed_at_epoch must be finite"),
        ({"request_time_seconds": -0.1}, "cannot be negative"),
    ],
)
def test_rejects_invalid_observation_fields(overrides, message):
    with pytest.raises(ValueError, match=message):
        parse_access_record(access_record(**overrides))
