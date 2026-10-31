"""Phase 4: parse Nginx request records into monitor observations."""
import io
import json

import pytest

from detect.traffic_monitor import (
    AccessRecordError,
    count_by_source_window,
    main,
    parse_access_record,
    parse_access_records,
    write_window_counts,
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


def test_writes_stable_versioned_jsonl_window_count_records():
    counts = count_by_source_window(
        [
            work_observation(
                source_ip="192.0.2.18",
                completed_at_epoch=100.5,
                request_time_seconds=0,
            ),
            work_observation(completed_at_epoch=100.25, request_time_seconds=0),
            work_observation(completed_at_epoch=100.75, request_time_seconds=0),
        ]
    )
    output = io.StringIO()

    write_window_counts(counts, output)

    lines = output.getvalue().splitlines()
    assert len(lines) == 2
    assert [json.loads(line) for line in lines] == [
        {
            "schema_version": 1,
            "source_ip": "192.0.2.17",
            "window_start_epoch": 100,
            "window_end_epoch": 101,
            "request_count": 2,
        },
        {
            "schema_version": 1,
            "source_ip": "192.0.2.18",
            "window_start_epoch": 100,
            "window_end_epoch": 101,
            "request_count": 1,
        },
    ]


@pytest.mark.parametrize("uri", ["/healthz", "/", "/work/"])
def test_ignores_records_outside_exact_work_endpoint(uri):
    assert parse_access_record(access_record(uri=uri)) is None


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"source_ip": "not-an-ip"}, "valid IP address"),
        ({"source_ip": None}, "valid IP address"),
        ({"completed_at_epoch": "100.25"}, "completed_at_epoch must be a number"),
        ({"completed_at_epoch": float("inf")}, "completed_at_epoch must be finite"),
        ({"request_time_seconds": -0.1}, "cannot be negative"),
        ({"method": ""}, "method must be a non-empty string"),
        ({"status": "200"}, "status must be an integer"),
        ({"schema_version": True}, "unsupported access-record schema version"),
    ],
)
def test_rejects_invalid_observation_fields(overrides, message):
    with pytest.raises(ValueError, match=message):
        parse_access_record(access_record(**overrides))


def test_jsonl_parser_reports_line_number_and_stops_on_malformed_record():
    lines = [
        access_record(),
        '{"schema_version":1,"uri":"/work","source_ip":"not-an-ip"}',
        access_record(completed_at_epoch=101),
    ]

    with pytest.raises(AccessRecordError, match="line 2: source_ip must be a valid IP address"):
        list(parse_access_records(lines))


def test_jsonl_parser_reports_malformed_json_line_number():
    with pytest.raises(AccessRecordError, match="line 1: access record is not valid JSON"):
        list(parse_access_records(["not-json"]))


def test_monitor_cli_writes_counts_after_successful_input():
    input_stream = io.StringIO(
        access_record(completed_at_epoch=100.25, request_time_seconds=0) + "\n"
        + access_record(completed_at_epoch=100.75, request_time_seconds=0)
        + "\n"
    )
    output_stream = io.StringIO()
    error_stream = io.StringIO()

    exit_code = main(input_stream, output_stream, error_stream)

    assert exit_code == 0
    assert json.loads(output_stream.getvalue()) == {
        "schema_version": 1,
        "source_ip": "192.0.2.17",
        "window_start_epoch": 100,
        "window_end_epoch": 101,
        "request_count": 2,
    }
    assert error_stream.getvalue() == ""


def test_monitor_cli_does_not_emit_partial_counts_on_invalid_input():
    input_stream = io.StringIO(
        access_record(completed_at_epoch=100.25, request_time_seconds=0) + "\n"
        + "not-json\n"
    )
    output_stream = io.StringIO()
    error_stream = io.StringIO()

    exit_code = main(input_stream, output_stream, error_stream)

    assert exit_code == 2
    assert output_stream.getvalue() == ""
    assert "line 2: access record is not valid JSON" in error_stream.getvalue()
