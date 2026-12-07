"""Phase 9: package versions and Docker image ids recorded with a trial."""
from __future__ import annotations

import json
from pathlib import Path
import re

from importlib.metadata import PackageNotFoundError

import pytest

from experiments.docker_lab import DockerLab, parse_image_id
from experiments.runner import TRACKED_PACKAGES, package_versions, run_trial


def requirement_names(path):
    names = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        names.append(re.split(r"[<>=!~\[]", line, maxsplit=1)[0].strip())
    return tuple(names)


def test_tracked_packages_match_requirements():
    assert requirement_names("requirements.txt") == TRACKED_PACKAGES


def test_missing_package_is_recorded_as_null(monkeypatch):
    def missing(name):
        raise PackageNotFoundError(name)

    monkeypatch.setattr("experiments.runner.version", missing)
    assert package_versions(("flask",)) == {"flask": None}


def test_parse_image_id_accepts_only_a_digest():
    digest = "sha256:" + "ab" * 32
    assert parse_image_id(digest + "\n") == digest
    with pytest.raises(RuntimeError, match="unexpected image id"):
        parse_image_id("cs-trial-server:latest")


def test_image_ids_use_the_running_container(monkeypatch):
    lab = DockerLab()

    def command(*args, **kwargs):
        service = args[2]
        return f"ctr-{service}\n"

    lab.command = command
    monkeypatch.setattr(
        DockerLab,
        "_container_image_id",
        staticmethod(lambda container: "sha256:" + container.encode().hex().ljust(64, "0")[:64]),
    )
    ids = lab.image_ids()
    assert set(ids) == {"server", "client", "flood"}
    assert ids["server"].startswith("sha256:")


def test_image_ids_reject_a_missing_container():
    lab = DockerLab()
    lab.command = lambda *args, **kwargs: ""
    with pytest.raises(RuntimeError, match="expected one container for server"):
        lab.image_ids()


def test_failed_trial_keeps_image_ids_captured_before_the_error(tmp_path):
    class Lab:
        def __init__(self):
            self.closed = False
            self.image_ids_recorded = {
                "server": "sha256:" + "a" * 64,
                "client": "sha256:" + "b" * 64,
                "flood": "sha256:" + "c" * 64,
            }

        def run(self, config, workload, directory):
            raise RuntimeError("workload failed")

        def close(self):
            self.closed = True

    from experiments.config import load_config

    lab = Lab()
    config = load_config(Path("experiments/configs/A.json"))
    with pytest.raises(RuntimeError, match="workload failed"):
        run_trial(config, "W1", tmp_path, trial_id="failed-images", backend=lab)
    metadata = json.loads((tmp_path / "failed-images" / "metadata.json").read_text())
    assert lab.closed
    assert metadata["status"] == "failed"
    assert metadata["image_ids"] == lab.image_ids_recorded
    assert metadata["implementation_version"] == "phase9-v1"
    assert set(metadata["package_versions"]) == set(TRACKED_PACKAGES)
