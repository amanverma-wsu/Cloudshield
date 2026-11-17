from pathlib import Path
import math
import pytest


def api():
    try:
        from analysis.metrics import request_metrics, classify_windows, summarize_trial
    except ImportError:
        pytest.fail("phase 7 metrics/classifier not implemented")
    return request_metrics, classify_windows, summarize_trial


def request(status=200, latency=10, role="legitimate", error=None):
    return dict(
        schema_version=1,
        workload=role,
        status_code=status,
        duration_ms=latency,
        error=error,
    )


def metadata():
    return dict(
        schema_version=1,
        status="complete",
        trial_id="test",
        configuration="B",
        workload="W3",
        start_epoch=100,
        end_epoch=104,
        sources={"legitimate": "10.0.0.2", "flood": "10.0.0.3"},
        flood_intervals=[dict(source_ip="10.0.0.3", start_epoch=101.5, end_epoch=103)],
    )


def decisions():
    return [
        dict(
            schema_version=1,
            source_ip=ip,
            window_start_epoch=t,
            flagged=(ip == "10.0.0.3" and t == 102) or (ip == "10.0.0.2" and t == 100),
            decision_time_epoch=t + 3.2,
        )
        for t in range(100, 104)
        for ip in ["10.0.0.2", "10.0.0.3"]
    ]


def test_legitimate_success_latency_and_timeouts_exclude_flood():
    fn, _, _ = api()
    rows = [
        request(latency=10),
        request(latency=30),
        request(500, 1),
        request(None, 900, error={"type": "ReadTimeout"}),
        request(200, 0, role="flood"),
    ]
    m = fn(rows)
    assert m["legitimate_requests"] == 4 and m["successful_requests"] == 2
    assert (
        m["success_rate"] == 0.5
        and m["median_latency_ms"] == 20
        and m["p95_latency_ms"] == 29
    )
    assert m["http_failures"] == 1 and m["timeouts"] == 1 and m["transport_errors"] == 1


def test_empty_latency_and_undefined_rates_are_null():
    fn, cl, _ = api()
    m = fn([])
    assert m["success_rate"] is None and m["p95_latency_ms"] is None
    meta = metadata()
    meta["flood_intervals"] = []
    _, summary = cl(decisions(), meta)
    assert summary["false_negative_rate"] is None
    assert summary["detection_delay_seconds"] is None


def test_complete_grid_overlap_labels_and_actual_decision_delay():
    _, cl, _ = api()
    rows, m = cl(decisions(), metadata())
    assert len(rows) == 8
    assert m["true_positive"] == 1 and m["false_negative"] == 1
    assert m["false_positive"] == 1 and m["true_negative"] == 5
    assert m["false_positive_rate"] == pytest.approx(1 / 6)
    assert m["false_negative_rate"] == 0.5
    assert m["detection_delay_seconds"] == pytest.approx(105.2 - 101.5)
    assert {r["window_start_epoch"] for r in rows if r["ground_truth"] == "flood"} == {
        101,
        102,
    }


def test_missing_duplicate_and_early_decisions_are_rejected():
    _, cl, _ = api()
    with pytest.raises(ValueError, match="missing"):
        cl(decisions()[:-1], metadata())
    with pytest.raises(ValueError, match="duplicate"):
        cl(decisions() + [decisions()[0]], metadata())
    bad = decisions()
    bad[0]["decision_time_epoch"] = 100.1
    with pytest.raises(ValueError, match="before"):
        cl(bad, metadata())


def test_bad_request_measurements_do_not_get_silently_averaged():
    fn, _, _ = api()
    for row in [
        request(latency=-1),
        request(latency=float("nan")),
        request(status=True),
        request(status=200, error={"type": "ReadTimeout"}),
    ]:
        with pytest.raises(ValueError):
            fn([row])


def test_failed_trials_rejected_even_with_files(tmp_path):
    import json

    _, _, fn = api()
    meta = metadata()
    meta["status"] = "failed"
    (tmp_path / "metadata.json").write_text(json.dumps(meta))
    with pytest.raises(ValueError, match="complete"):
        fn(tmp_path)
