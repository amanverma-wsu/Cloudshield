"""Phase 8: report figures from synthetic per-trial rows. No Docker and no traffic."""
from __future__ import annotations

import csv
from pathlib import Path

import pytest

from analysis import plots


FIELDS = (
    "trial_id",
    "configuration",
    "workload",
    "success_rate",
    "median_latency_ms",
    "p95_latency_ms",
    "false_positive_rate",
    "false_negative_rate",
    "detection_delay_seconds",
)


def write_csv(path, rows):
    with Path(path).open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(FIELDS))
        writer.writeheader()
        writer.writerows(rows)


def row(**overrides):
    record = {field: "" for field in FIELDS}
    record.update(overrides)
    return record


def sample_rows():
    return [
        row(
            trial_id="a1",
            configuration="A",
            workload="W3",
            success_rate="0.40",
            median_latency_ms="200",
            p95_latency_ms="900",
            false_positive_rate="0",
            false_negative_rate="1",
        ),
        row(
            trial_id="a2",
            configuration="A",
            workload="W3",
            success_rate="0.60",
            median_latency_ms="100",
            p95_latency_ms="700",
            false_positive_rate="0",
            false_negative_rate="1",
        ),
        row(
            trial_id="a-w1",
            configuration="A",
            workload="W1",
            success_rate="1",
            median_latency_ms="20",
            p95_latency_ms="30",
            false_positive_rate="0",
            false_negative_rate="",
            detection_delay_seconds="",
        ),
        row(
            trial_id="a-w1b",
            configuration="A",
            workload="W1",
            success_rate="1",
            median_latency_ms="20",
            p95_latency_ms="30",
            false_positive_rate="0",
            false_negative_rate="",
            detection_delay_seconds="",
        ),
        row(
            trial_id="c1",
            configuration="C",
            workload="W3",
            success_rate="0.90",
            median_latency_ms="40",
            p95_latency_ms="70",
            false_positive_rate="0.1",
            false_negative_rate="0.2",
            detection_delay_seconds="2",
        ),
        row(
            trial_id="c2",
            configuration="C",
            workload="W3",
            success_rate="1",
            median_latency_ms="50",
            p95_latency_ms="80",
            false_positive_rate="0.1",
            false_negative_rate="0.0",
            detection_delay_seconds="4",
        ),
        row(
            trial_id="b-once",
            configuration="B",
            workload="W2",
            success_rate="0.9",
            median_latency_ms="15",
            p95_latency_ms="25",
            false_positive_rate="0.05",
            false_negative_rate="",
        ),
    ]


def cell(summary, configuration, workload, metric):
    matched = summary[
        (summary["configuration"] == configuration)
        & (summary["workload"] == workload)
        & (summary["metric"] == metric)
    ]
    assert len(matched) == 1
    return matched.iloc[0]


def test_summary_keeps_repeats_separate_and_blank_delays_empty():
    summary = plots.summarize(plots.read_trials_from_rows(sample_rows()))
    finished = cell(summary, "A", "W3", "success_rate")
    assert finished["trials"] == 2
    assert finished["n"] == 2
    assert finished["mean"] == pytest.approx(0.5)
    assert finished["std"] == pytest.approx(0.14142135623730953)
    # Both A/W3 delays were left blank, so the mean is empty rather than zero.
    delay = cell(summary, "A", "W3", "detection_delay_seconds")
    assert delay["trials"] == 2
    assert delay["n"] == 0
    assert delay["mean"] is None or delay["mean"] != delay["mean"]
    adaptive = cell(summary, "C", "W3", "detection_delay_seconds")
    assert adaptive["mean"] == pytest.approx(3)
    once = cell(summary, "B", "W2", "success_rate")
    assert once["n"] == 1
    assert once["mean"] == pytest.approx(0.9)
    assert once["std"] is None or once["std"] != once["std"]
    steady = cell(summary, "A", "W1", "success_rate")
    assert steady["mean"] == pytest.approx(1)
    assert steady["std"] == pytest.approx(0)


def test_read_trials_rejects_non_numeric_metrics():
    rows = sample_rows()
    rows[0]["success_rate"] = "fast"
    with pytest.raises(ValueError, match="non-numeric"):
        plots.read_trials_from_rows(rows)


def test_detection_delay_figure_uses_only_w3(tmp_path, monkeypatch):
    seen = []
    original = plots._draw_panel

    def spy(ax, frame, metric, scale, ylabel):
        seen.append((metric, sorted(set(frame["workload"]))))
        return original(ax, frame, metric, scale, ylabel)

    monkeypatch.setattr(plots, "_draw_panel", spy)
    plots.write_figures(plots.read_trials_from_rows(sample_rows()), tmp_path)
    assert ("detection_delay_seconds", ["W3"]) in seen
    assert any(metric == "success_rate" and "W1" in workloads for metric, workloads in seen)


def test_main_writes_figures_and_summary(tmp_path):
    csv_path = tmp_path / "results.csv"
    write_csv(csv_path, sample_rows())
    output = tmp_path / "figures"
    code = plots.main(["--input", str(csv_path), "--output", str(output)])
    assert code == 0
    for name in (
        "success_rate.png",
        "latency.png",
        "error_rates.png",
        "detection_delay.png",
        "summary.csv",
    ):
        path = output / name
        assert path.is_file() and path.stat().st_size > 0
        if name.endswith(".png"):
            assert path.read_bytes().startswith(b"\x89PNG")
    with (output / "summary.csv").open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    delay = next(
        row
        for row in rows
        if row["configuration"] == "A"
        and row["workload"] == "W3"
        and row["metric"] == "detection_delay_seconds"
    )
    assert delay["mean"] == ""
    assert delay["std"] == ""
    success = next(
        row
        for row in rows
        if row["configuration"] == "A"
        and row["workload"] == "W3"
        and row["metric"] == "success_rate"
    )
    assert float(success["mean"]) == pytest.approx(0.5)


def test_main_rejects_an_empty_table(tmp_path):
    csv_path = tmp_path / "empty.csv"
    csv_path.write_text(",".join(FIELDS) + "\n", encoding="utf-8")
    code = plots.main(["--input", str(csv_path), "--output", str(tmp_path / "out")])
    assert code == 2
