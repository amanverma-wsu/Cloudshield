"""Opt-in real lab smoke test: CS_RUN_DOCKER_TESTS=1 python -m pytest tests/test_phase67_docker.py -q -s."""

import os
from pathlib import Path
import pytest
from experiments.config import ROOT, load_config
from experiments.runner import run_trial
from analysis.metrics import summarize_trial


@pytest.mark.skipif(
    os.environ.get("CS_RUN_DOCKER_TESTS") != "1",
    reason="requires Docker daemon; opt in with CS_RUN_DOCKER_TESTS=1",
)
@pytest.mark.parametrize("name", "ABC")
def test_real_lab_trial(name):
    config = load_config(ROOT / "experiments/configs" / f"{name}.json")
    config.update(duration_seconds=12, flood_start_seconds=6, flood_duration_seconds=4)
    path = run_trial(config, "W3", ROOT / "data/docker-smoke")
    result = summarize_trial(path)
    assert result["legitimate_requests"] > 0
    assert result["flood_source_windows"] > 0
    assert (path / "traffic.pcap0").exists() or any(path.glob("traffic.pcap*"))
