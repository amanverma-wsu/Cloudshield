"""Phase reporting: dashboard aggregation and HTML generation over synthetic results.

These tests use hand-written result rows, so they run without Docker or traffic.
"""
from __future__ import annotations

import csv
from pathlib import Path

from analysis import dashboard


def write_csv(path, rows):
    fields = list(rows[0].keys())
    with Path(path).open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def sample_rows():
    return [
        {
            "trial_id": "t1", "configuration": "A", "workload": "W3",
            "success_rate": "0.40", "median_latency_ms": "200.0", "p95_latency_ms": "900.0",
            "false_positive_rate": "0.0", "false_negative_rate": "1.0",
            "detection_delay_seconds": "",
        },
        {
            "trial_id": "t2", "configuration": "A", "workload": "W3",
            "success_rate": "0.60", "median_latency_ms": "100.0", "p95_latency_ms": "700.0",
            "false_positive_rate": "0.0", "false_negative_rate": "1.0",
            "detection_delay_seconds": "",
        },
        {
            "trial_id": "t3", "configuration": "C", "workload": "W3",
            "success_rate": "0.95", "median_latency_ms": "45.0", "p95_latency_ms": "70.0",
            "false_positive_rate": "0.0", "false_negative_rate": "0.1",
            "detection_delay_seconds": "2.0",
        },
    ]


def test_parse_number_handles_blanks():
    assert dashboard.parse_number("") is None
    assert dashboard.parse_number(None) is None
    assert dashboard.parse_number("1.5") == 1.5


def test_aggregate_averages_repeats():
    rows = dashboard.read_results_from_rows(sample_rows())
    cells = dashboard.aggregate(rows)
    a_w3 = next(c for c in cells if c["configuration"] == "A" and c["workload"] == "W3")
    assert a_w3["repeats"] == 2
    assert a_w3["success_rate"] == 0.5
    assert a_w3["median_latency_ms"] == 150.0
    # Both repeats left detection delay empty, so the mean stays empty.
    assert a_w3["detection_delay_seconds"] is None


def test_aggregate_keeps_cells_separate():
    rows = dashboard.read_results_from_rows(sample_rows())
    cells = dashboard.aggregate(rows)
    c_w3 = next(c for c in cells if c["configuration"] == "C")
    assert c_w3["success_rate"] == 0.95
    assert c_w3["detection_delay_seconds"] == 2.0


def test_read_results_reads_csv(tmp_path):
    csv_path = tmp_path / "results.csv"
    write_csv(csv_path, sample_rows())
    rows = dashboard.read_results(csv_path)
    assert len(rows) == 3
    assert rows[0]["configuration"] == "A"


def test_read_results_rejects_empty(tmp_path):
    csv_path = tmp_path / "empty.csv"
    csv_path.write_text("configuration,workload\n", encoding="utf-8")
    try:
        dashboard.read_results(csv_path)
    except ValueError:
        return
    raise AssertionError("expected ValueError on empty CSV")


def test_render_html_embeds_valid_json(tmp_path):
    rows = dashboard.read_results_from_rows(sample_rows())
    html = dashboard.render_html(dashboard.build_payload(rows))
    assert "CloudShield Results" in html
    assert "__DATA__" not in html
    # The embedded payload round-trips and names the configurations.
    assert '"configuration": "C"' in html


def test_main_writes_file(tmp_path):
    csv_path = tmp_path / "results.csv"
    write_csv(csv_path, sample_rows())
    out = tmp_path / "sub" / "dashboard.html"
    code = dashboard.main(["--input", str(csv_path), "--output", str(out)])
    assert code == 0
    assert out.exists()
    assert out.read_text(encoding="utf-8").startswith("<!doctype html>")
