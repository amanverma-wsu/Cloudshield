from pathlib import Path
import json
import subprocess
import pytest


def api():
    try:
        from experiments.runner import run_trial, run_matrix
        from experiments.docker_lab import DockerLab
    except ImportError:
        pytest.fail("phase 6 trial lifecycle not implemented")
    return run_trial, run_matrix, DockerLab


class FakeLab:
    def __init__(self, fail=False):
        self.closed = False
        self.fail = fail

    def run(self, config, workload, directory):
        if self.fail:
            raise RuntimeError("workload exited unexpectedly")
        (directory / "requests.jsonl").write_text("")
        (directory / "flood.jsonl").write_text("")
        (directory / "counts.jsonl").write_text("")
        (directory / "detections.jsonl").write_text("")
        return dict(
            start_epoch=100,
            end_epoch=130,
            sources={"legitimate": "10.0.0.2", "flood": "10.0.0.3"},
            flood_intervals=[],
        )

    def close(self):
        self.closed = True


def test_success_and_failure_both_clean_up_and_record_status(tmp_path):
    run, _, _ = api()
    from experiments.config import load_config

    c = load_config(Path("experiments/configs/A.json"))
    ok = FakeLab()
    p = run(c, "W1", tmp_path, trial_id="ok", backend=ok)
    assert json.loads((p / "metadata.json").read_text())["status"] == "complete"
    assert ok.closed
    bad = FakeLab(True)
    with pytest.raises(RuntimeError):
        run(c, "W3", tmp_path, trial_id="bad", backend=bad)
    assert bad.closed
    assert (
        json.loads((tmp_path / "bad/metadata.json").read_text())["status"] == "failed"
    )
    with pytest.raises(FileExistsError):
        run(c, "W1", tmp_path, trial_id="ok", backend=FakeLab())


def test_matrix_covers_every_pair_and_repetition(tmp_path):
    _, matrix, _ = api()
    seen = []

    def run(config, workload, output, **kwargs):
        seen.append((config["name"], workload))
        return output

    result = matrix(tmp_path, repeats=2, trial_runner=run)
    assert len(result) == 18
    assert all(seen.count((c, w)) == 2 for c in "ABC" for w in ["W1", "W2", "W3"])


def test_nft_commands_are_per_source_and_only_run_in_container(tmp_path):
    _, _, cls = api()
    from experiments.config import load_config

    c = load_config(Path("experiments/configs/B.json"))
    lab = cls()
    commands = []
    lab.command = lambda *args, **kwargs: commands.append(args) or ""
    lab.setup_limiter(c)
    assert any("meter" in " ".join(x) and "ip saddr" in " ".join(x) for x in commands)
    assert all(x[:3] == ("exec", "-T", "server") for x in commands)


def test_cli_plan_is_offline_and_does_not_need_docker(tmp_path):
    api()
    r = subprocess.run(
        [
            __import__("sys").executable,
            "-m",
            "experiments.runner",
            "--plan",
            "--repeats",
            "1",
        ],
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0, r.stderr
    assert len(json.loads(r.stdout)["trials"]) == 9
