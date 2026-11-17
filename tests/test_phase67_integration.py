"""Offline real-module integration; fixtures are synthetic, never experimental evidence."""

from pathlib import Path
import json
import subprocess
import sys
import pytest
from detect.traffic_monitor import parse_access_record
from experiments.config import load_config
from experiments.controller import Controller
from experiments.docker_lab import dump_jsonl
from analysis.metrics import summarize_trial


@pytest.mark.parametrize("name", "ABC")
def test_access_log_to_decisions_to_metrics_cli(name, tmp_path):
    config = load_config(Path("experiments/configs") / f"{name}.json")
    config["fixed_threshold"] = 10
    sources = {"legitimate": "10.0.0.2", "flood": "10.0.0.3"}
    ctrl = Controller(config, sources.values(), 100)
    for epoch in range(100, 110):
        counts = {"legitimate": 2, "flood": 20 if 106 <= epoch < 109 else 0}
        for role, count in counts.items():
            for _ in range(count):
                observation = parse_access_record(
                    json.dumps(
                        dict(
                            schema_version=1,
                            source_ip=sources[role],
                            uri="/work",
                            method="GET",
                            status=200,
                            completed_at_epoch=epoch + 0.2,
                            request_time_seconds=0.1,
                        )
                    )
                )
                ctrl.observe(str(observation.source_ip), observation.observed_at_epoch)
        ctrl.advance(epoch + 1, epoch + 3)
    trial = tmp_path / "trial"
    trial.mkdir()
    metadata = dict(
        schema_version=1,
        status="complete",
        trial_id="synthetic-fixture",
        configuration=name,
        workload="W3",
        start_epoch=100,
        end_epoch=110,
        sources=sources,
        flood_intervals=[
            dict(source_ip=sources["flood"], start_epoch=106, end_epoch=109)
        ],
    )
    (trial / "metadata.json").write_text(json.dumps(metadata))
    dump_jsonl(trial / "detections.jsonl", ctrl.detections)
    dump_jsonl(
        trial / "requests.jsonl",
        [
            dict(
                schema_version=1,
                workload="legitimate",
                status_code=200,
                duration_ms=25,
                error=None,
            )
        ],
    )
    result = summarize_trial(trial)
    assert result["success_rate"] == 1
    assert result["normal_source_windows"] == 17 and result["flood_source_windows"] == 3
    assert result["false_negative_rate"] == (1 if name == "A" else 0)
    if name != "A":
        assert result["detection_delay_seconds"] == 3
    output = tmp_path / "summary.csv"
    done = subprocess.run(
        [
            sys.executable,
            "-m",
            "analysis.metrics",
            "--input",
            str(tmp_path),
            "--output",
            str(output),
        ],
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    assert "synthetic-fixture" in output.read_text()
    assert (trial / "classification.csv").exists()


def test_runtime_overlay_keeps_internal_lab_and_shared_limiter():
    import yaml

    base = yaml.safe_load(Path("lab/docker-compose.yml").read_text())
    overlay = yaml.safe_load(Path("experiments/compose.trial.yml").read_text())
    assert base["networks"]["labnet"]["internal"] is True
    for spec in overlay["services"].values():
        assert (
            "ports" not in spec
            and "network_mode" not in spec
            and "networks" not in spec
        )
    assert overlay["services"]["server"]["cap_add"] == ["NET_ADMIN", "NET_RAW"]
