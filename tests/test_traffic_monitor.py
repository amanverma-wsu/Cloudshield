"""Phase 4: parse Nginx request records into monitor observations."""
import json

import pytest

from detect.traffic_monitor import parse_access_record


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


def test_parses_work_record_into_source_ip_and_request_start_time():
    observation = parse_access_record(access_record())

    assert str(observation.source_ip) == "192.0.2.17"
    assert observation.observed_at_epoch == 100.125


def test_parses_ipv6_source_address():
    observation = parse_access_record(access_record(source_ip="2001:db8::17"))

    assert str(observation.source_ip) == "2001:db8::17"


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
