"""Phase 5: per-source rate limiting driven by detector output."""
import io
import ipaddress
import json

import pytest

from limiter.rate_limiter import (
    Detection,
    DetectionRecordError,
    RateLimit,
    main,
    nft_apply_command,
    nft_remove_command,
    nft_setup_commands,
    parse_detection_record,
    parse_detection_records,
    plan_limit_actions,
    write_limit_actions,
)


def det(ip="192.0.2.17", start=100, flagged=False):
    return Detection(ipaddress.ip_address(ip), start, flagged)


def pairs(actions):
    return [(a.action, str(a.source_ip), a.window_start_epoch) for a in actions]


def test_applies_a_limit_on_the_first_flagged_window():
    detections = [det(start=100, flagged=False), det(start=101, flagged=True)]

    actions = plan_limit_actions(detections, release_after=2)

    assert pairs(actions) == [("apply", "192.0.2.17", 101)]


def test_releases_only_after_enough_consecutive_clean_windows():
    detections = [
        det(start=100, flagged=True),
        det(start=101, flagged=False),
        det(start=102, flagged=False),
    ]

    actions = plan_limit_actions(detections, release_after=2)

    assert pairs(actions) == [("apply", "192.0.2.17", 100), ("remove", "192.0.2.17", 102)]


def test_does_not_release_before_the_clean_streak_is_met():
    detections = [
        det(start=100, flagged=True),
        det(start=101, flagged=False),
        det(start=102, flagged=True),
        det(start=103, flagged=False),
    ]

    actions = plan_limit_actions(detections, release_after=2)

    assert pairs(actions) == [("apply", "192.0.2.17", 100)]


def test_can_re_apply_after_a_release():
    detections = [
        det(start=100, flagged=True),
        det(start=101, flagged=False),
        det(start=102, flagged=False),
        det(start=103, flagged=True),
    ]

    actions = plan_limit_actions(detections, release_after=2)

    assert pairs(actions) == [
        ("apply", "192.0.2.17", 100),
        ("remove", "192.0.2.17", 102),
        ("apply", "192.0.2.17", 103),
    ]


def test_disabled_limiter_emits_no_actions():
    detections = [det(start=100, flagged=True), det(start=101, flagged=True)]

    assert plan_limit_actions(detections, enforce=False) == []


def test_sources_are_limited_independently():
    detections = [
        det(ip="192.0.2.1", start=100, flagged=True),
        det(ip="192.0.2.2", start=100, flagged=False),
        det(ip="192.0.2.2", start=101, flagged=True),
    ]

    actions = plan_limit_actions(detections, release_after=2)

    assert pairs(actions) == [
        ("apply", "192.0.2.1", 100),
        ("apply", "192.0.2.2", 101),
    ]


def test_nft_commands_toggle_set_membership():
    ip = ipaddress.ip_address("192.0.2.17")

    assert nft_apply_command(ip) == "nft add element inet cloudshield cs_limited { 192.0.2.17 }"
    assert (
        nft_remove_command(ip)
        == "nft delete element inet cloudshield cs_limited { 192.0.2.17 }"
    )


def test_nft_setup_encodes_the_rate_and_burst_policy():
    commands = nft_setup_commands(RateLimit(rate_per_second=50, burst=20))

    joined = "\n".join(commands)
    assert "cs_limited" in joined
    assert "limit rate over 50/second burst 20 packets drop" in joined


def test_write_actions_includes_the_concrete_nft_command():
    output = io.StringIO()

    write_limit_actions(plan_limit_actions([det(start=100, flagged=True)]), output)

    assert json.loads(output.getvalue()) == {
        "schema_version": 1,
        "action": "apply",
        "source_ip": "192.0.2.17",
        "window_start_epoch": 100,
        "command": "nft add element inet cloudshield cs_limited { 192.0.2.17 }",
    }


def detection_record(**overrides):
    record = {
        "schema_version": 1,
        "detector": "adaptive",
        "source_ip": "192.0.2.17",
        "window_start_epoch": 100,
        "request_count": 500,
        "threshold": 42.0,
        "flagged": True,
    }
    record.update(overrides)
    return json.dumps(record)


def test_parses_a_detector_detection_record():
    parsed = parse_detection_record(detection_record())

    assert str(parsed.source_ip) == "192.0.2.17"
    assert parsed.window_start_epoch == 100
    assert parsed.flagged is True


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"source_ip": "nope"}, "valid IP address"),
        ({"window_start_epoch": "100"}, "window_start_epoch must be an integer"),
        ({"flagged": "yes"}, "flagged must be a boolean"),
        ({"schema_version": 2}, "unsupported detection-record schema version"),
    ],
)
def test_rejects_invalid_detection_fields(overrides, message):
    with pytest.raises(ValueError, match=message):
        parse_detection_record(detection_record(**overrides))


def test_detection_parser_reports_line_number():
    lines = [detection_record(), '{"schema_version":1,"source_ip":"x"}']

    with pytest.raises(DetectionRecordError, match="line 2: source_ip must be a valid IP address"):
        list(parse_detection_records(lines))


def test_cli_plans_actions_from_detection_jsonl():
    input_stream = io.StringIO(
        detection_record(window_start_epoch=100, flagged=True) + "\n"
    )
    output_stream = io.StringIO()

    code = main([], input_stream, output_stream, io.StringIO(), environ={"CS_ENFORCE": "1"})

    assert code == 0
    assert json.loads(output_stream.getvalue())["action"] == "apply"


def test_cli_disabled_emits_nothing():
    input_stream = io.StringIO(detection_record(flagged=True) + "\n")
    output_stream = io.StringIO()

    code = main([], input_stream, output_stream, io.StringIO(), environ={"CS_ENFORCE": "0"})

    assert code == 0
    assert output_stream.getvalue() == ""


def test_cli_reports_bad_input_without_emitting_actions():
    output_stream = io.StringIO()
    error_stream = io.StringIO()

    code = main([], io.StringIO("not-json\n"), output_stream, error_stream, environ={})

    assert code == 2
    assert output_stream.getvalue() == ""
    assert "line 1" in error_stream.getvalue()
