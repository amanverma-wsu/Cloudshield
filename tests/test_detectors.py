"""Phase 5: fixed- and adaptive-threshold detectors over per-source window counts."""
import io
import json

import pytest

from detect.detectors import (
    AdaptiveParams,
    CountRecordError,
    SourceWindow,
    detect_adaptive,
    detect_fixed,
    main,
    parse_count_record,
    parse_count_records,
    write_detections,
)


def window(ip="192.0.2.17", start=100, count=1):
    import ipaddress

    return SourceWindow(ipaddress.ip_address(ip), start, count)


def flags(detections):
    return [(str(d.source_ip), d.window_start_epoch, d.flagged) for d in detections]


def test_fixed_flags_only_counts_strictly_above_threshold():
    counts = [window(count=99), window(start=101, count=100), window(start=102, count=101)]

    result = detect_fixed(counts, threshold=100)

    assert [d.flagged for d in result] == [False, False, True]


def test_fixed_records_the_threshold_it_used():
    result = detect_fixed([window(count=150)], threshold=100)

    assert result[0].threshold == 100.0
    assert result[0].detector == "fixed"


def test_adaptive_does_not_flag_during_warmup():
    counts = [window(start=100 + i, count=1000) for i in range(5)]

    result = detect_adaptive(counts, AdaptiveParams(warmup=5))

    assert all(d.flagged is False for d in result)
    assert all(d.threshold is None for d in result)


def test_adaptive_flags_a_spike_far_above_a_steady_baseline():
    steady = [window(start=100 + i, count=10) for i in range(6)]
    spike = [window(start=106, count=500)]

    result = detect_adaptive(steady + spike, AdaptiveParams(warmup=5))

    flagged = {d.window_start_epoch: d.flagged for d in result}
    assert flagged[106] is True
    assert all(flagged[100 + i] is False for i in range(6))


def test_adaptive_does_not_flag_a_gradual_rise():
    counts = [window(start=100 + i, count=10 + i) for i in range(20)]

    result = detect_adaptive(counts, AdaptiveParams(warmup=5, k=4.0))

    assert all(d.flagged is False for d in result)


def test_adaptive_keeps_flagging_a_sustained_flood_without_learning_it():
    # Baseline is low, then a flood holds a high rate for many windows. The contamination
    # guard means the flood never updates the baseline, so it stays flagged throughout.
    baseline = [window(start=100 + i, count=10) for i in range(6)]
    flood = [window(start=106 + i, count=800) for i in range(15)]

    result = detect_adaptive(baseline + flood, AdaptiveParams(warmup=5))

    flood_flags = [d.flagged for d in result if d.window_start_epoch >= 106]
    assert all(flood_flags), "a sustained flood should stay flagged, not be learned as normal"


def test_adaptive_floor_keeps_a_near_silent_source_from_tripping():
    quiet = [window(start=100 + i, count=0) for i in range(6)]
    blip = [window(start=106, count=3)]

    result = detect_adaptive(quiet + blip, AdaptiveParams(warmup=5, min_threshold=10.0))

    assert {d.window_start_epoch: d.flagged for d in result}[106] is False


def test_adaptive_tracks_each_source_independently():
    a = [window(ip="192.0.2.1", start=100 + i, count=10) for i in range(6)]
    b = [window(ip="192.0.2.2", start=100 + i, count=10) for i in range(5)]
    b_spike = [window(ip="192.0.2.2", start=105, count=600)]

    result = detect_adaptive(a + b + b_spike, AdaptiveParams(warmup=5))

    by_key = {(str(d.source_ip), d.window_start_epoch): d.flagged for d in result}
    assert by_key[("192.0.2.2", 105)] is True
    assert all(not by_key[("192.0.2.1", 100 + i)] for i in range(6))


def test_detections_are_ordered_by_window_then_source():
    counts = [
        window(ip="192.0.2.9", start=101, count=1),
        window(ip="192.0.2.2", start=100, count=1),
        window(ip="192.0.2.1", start=100, count=1),
    ]

    result = detect_fixed(counts, threshold=1000)

    assert [(str(d.source_ip), d.window_start_epoch) for d in result] == [
        ("192.0.2.1", 100),
        ("192.0.2.2", 100),
        ("192.0.2.9", 101),
    ]


def count_record(**overrides):
    record = {
        "schema_version": 1,
        "source_ip": "192.0.2.17",
        "window_start_epoch": 100,
        "window_end_epoch": 101,
        "request_count": 5,
    }
    record.update(overrides)
    return json.dumps(record)


def test_parses_a_monitor_count_record():
    parsed = parse_count_record(count_record())

    assert str(parsed.source_ip) == "192.0.2.17"
    assert parsed.window_start_epoch == 100
    assert parsed.request_count == 5


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"source_ip": "not-an-ip"}, "valid IP address"),
        ({"window_start_epoch": "100"}, "window_start_epoch must be an integer"),
        ({"request_count": 1.5}, "request_count must be an integer"),
        ({"request_count": -1}, "cannot be negative"),
        ({"schema_version": 2}, "unsupported count-record schema version"),
    ],
)
def test_rejects_invalid_count_fields(overrides, message):
    with pytest.raises(ValueError, match=message):
        parse_count_record(count_record(**overrides))


def test_count_parser_reports_line_number_on_bad_record():
    lines = [count_record(), '{"schema_version":1,"source_ip":"nope"}']

    with pytest.raises(CountRecordError, match="line 2: source_ip must be a valid IP address"):
        list(parse_count_records(lines))


def test_write_detections_emits_stable_versioned_jsonl():
    output = io.StringIO()

    write_detections(detect_fixed([window(count=150)], threshold=100), output)

    assert json.loads(output.getvalue()) == {
        "schema_version": 1,
        "detector": "fixed",
        "source_ip": "192.0.2.17",
        "window_start_epoch": 100,
        "request_count": 150,
        "threshold": 100.0,
        "flagged": True,
    }


def test_cli_runs_fixed_detector_from_threshold_env():
    input_stream = io.StringIO(count_record(request_count=150) + "\n")
    output_stream = io.StringIO()
    error_stream = io.StringIO()

    code = main(
        ["fixed"],
        input_stream,
        output_stream,
        error_stream,
        environ={"CS_FIXED_THRESHOLD": "100"},
    )

    assert code == 0
    assert json.loads(output_stream.getvalue())["flagged"] is True


def test_cli_rejects_unknown_detector():
    code = main(["bogus"], io.StringIO(), io.StringIO(), io.StringIO(), environ={})
    assert code == 2


def test_cli_fixed_detector_requires_threshold():
    code = main(["fixed"], io.StringIO(count_record()), io.StringIO(), io.StringIO(), environ={})
    assert code == 2


def test_cli_reports_bad_input_without_emitting_detections():
    output_stream = io.StringIO()
    error_stream = io.StringIO()

    code = main(
        ["adaptive"],
        io.StringIO("not-json\n"),
        output_stream,
        error_stream,
        environ={},
    )

    assert code == 2
    assert output_stream.getvalue() == ""
    assert "line 1" in error_stream.getvalue()
