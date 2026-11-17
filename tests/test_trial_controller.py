import ipaddress
from pathlib import Path
import pytest


def api():
    try:
        from experiments.config import load_config
        from experiments.controller import Controller
    except ImportError:
        pytest.fail("phase 6 configuration/controller not implemented")
    return load_config, Controller


def test_configs_keep_shared_controls_and_change_only_defense():
    load, _ = api()
    configs = [load(Path("experiments/configs") / f"{x}.json") for x in "ABC"]
    assert [x["detector"] for x in configs] == ["none", "fixed", "adaptive"]
    assert [x["enforce"] for x in configs] == [False, True, True]
    assert all(
        {k: v for k, v in c.items() if k not in ("name", "detector", "enforce")}
        == {
            k: v
            for k, v in configs[0].items()
            if k not in ("name", "detector", "enforce")
        }
        for c in configs
    )


def test_controller_decides_causally_zero_fills_and_releases():
    load, cls = api()
    config = load(Path("experiments/configs/B.json"))
    config["fixed_threshold"] = 2
    ctrl = cls(config, ["10.0.0.2", "10.0.0.3"], 100)
    for t in [100.1, 100.2, 100.3]:
        ctrl.observe("10.0.0.3", t)
    first = ctrl.advance(101, 103.2)
    assert len(first) == 2
    assert all(x["decision_time_epoch"] == 103.2 for x in first)
    assert ctrl.actions[0]["action"] == "apply"
    assert ctrl.actions[0]["source_ip"] == "10.0.0.3"
    ctrl.advance(103, 105.1)
    assert ctrl.actions[-1]["action"] == "remove"
    assert len(ctrl.detections) == 6
    with pytest.raises(ValueError, match="late"):
        ctrl.observe("10.0.0.3", 100.9)


def test_adaptive_cold_source_warms_up_on_zero_windows():
    load, cls = api()
    config = load(Path("experiments/configs/C.json"))
    config["adaptive"]["warmup"] = 2
    ctrl = cls(config, ["10.0.0.2", "10.0.0.3"], 100)
    ctrl.advance(102, 104)
    for _ in range(20):
        ctrl.observe("10.0.0.3", 102.1)
    result = ctrl.advance(103, 105)
    assert next(x for x in result if x["source_ip"] == "10.0.0.3")["flagged"]


def test_baseline_never_enforces():
    load, cls = api()
    config = load(Path("experiments/configs/A.json"))
    ctrl = cls(config, ["10.0.0.2"], 100)
    for _ in range(30):
        ctrl.observe("10.0.0.2", 100.1)
    assert not ctrl.advance(101, 103)[0]["flagged"]
    assert ctrl.actions == []


def test_rejects_nonfinite_config(tmp_path):
    import json

    load, _ = api()
    c = load(Path("experiments/configs/B.json"))
    c["fixed_threshold"] = float("nan")
    p = tmp_path / "invalid.json"
    p.write_text(json.dumps(c))
    with pytest.raises(ValueError):
        load(p)
