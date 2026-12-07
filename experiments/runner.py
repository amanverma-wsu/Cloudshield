"""Phase 6: python -m experiments.runner --help."""

from __future__ import annotations
import argparse
import hashlib
import subprocess
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import re
import sys
import time
import uuid
from importlib.metadata import PackageNotFoundError, version

from experiments.config import ROOT, load_config, validate_config
from experiments.docker_lab import DockerLab

WORKLOADS = ("W1", "W2", "W3")
# Host packages the trial controller and the report depend on. Names match requirements.txt.
TRACKED_PACKAGES = ("flask", "gunicorn", "requests", "httpx", "pandas", "matplotlib")


def package_versions(names=TRACKED_PACKAGES):
    """Installed distribution versions, or None when a requirement is not installed."""
    found = {}
    for name in names:
        try:
            found[name] = version(name)
        except PackageNotFoundError:
            found[name] = None
    return found


def source_provenance():
    digest = hashlib.sha256()
    for folder in (
        "experiments",
        "analysis",
        "detect",
        "limiter",
        "workload",
        "server",
        "lab",
    ):
        for path in sorted((ROOT / folder).rglob("*")):
            if not path.is_file() or "__pycache__" in path.parts:
                continue
            digest.update(
                str(path.relative_to(ROOT)).encode() + b"\0" + path.read_bytes() + b"\0"
            )
    result = dict(
        upstream_base_commit="4f216a776a700c39d7d3d58c8c2b5a4ac21a3cca",
        implementation_version="phase9-v1",
        source_fingerprint_sha256=digest.hexdigest(),
        source_revision=None,
        source_dirty=None,
        package_versions=package_versions(),
    )
    try:
        top = subprocess.check_output(
            ["git", "-C", str(ROOT), "rev-parse", "--show-toplevel"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        if Path(top).resolve() == ROOT.resolve():
            result["source_revision"] = subprocess.check_output(
                ["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True
            ).strip()
            result["source_dirty"] = bool(
                subprocess.check_output(
                    ["git", "-C", str(ROOT), "status", "--porcelain"], text=True
                ).strip()
            )
    except (OSError, subprocess.SubprocessError):
        pass
    return result


def write_metadata(directory, metadata):
    temporary = directory / "metadata.tmp"
    temporary.write_text(
        json.dumps(metadata, indent=2, sort_keys=True, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    temporary.replace(directory / "metadata.json")


def run_trial(config, workload, output, *, trial_id=None, backend=None):
    validate_config(config)
    if workload not in WORKLOADS:
        raise ValueError("unknown workload")
    trial_id = (
        trial_id
        or f"{datetime.now(timezone.utc):%Y%m%dT%H%M%S}-{config['name']}-{workload}-{uuid.uuid4().hex[:8]}"
    )
    if not re.fullmatch(r"[A-Za-z0-9_-]+", trial_id):
        raise ValueError("invalid trial id")
    directory = Path(output) / trial_id
    directory.mkdir(parents=True, exist_ok=False)
    metadata = dict(
        schema_version=1,
        trial_id=trial_id,
        configuration=config["name"],
        workload=workload,
        status="running",
        effective_config=config,
        created_epoch=time.time(),
        python_version=sys.version,
        platform=platform.platform(),
        **source_provenance(),
    )
    write_metadata(directory, metadata)
    lab = backend if backend is not None else DockerLab()
    try:
        metadata.update(lab.run(config, workload, directory))
        metadata["status"] = "complete"
    except BaseException as exc:
        metadata.update(
            status="interrupted" if isinstance(exc, KeyboardInterrupt) else "failed",
            error=f"{type(exc).__name__}: {exc}",
        )
        raise
    finally:
        try:
            lab.close()
        except Exception as exc:
            metadata.update(status="failed", cleanup_error=str(exc))
            raise
        finally:
            recorded = getattr(lab, "image_ids_recorded", None)
            if recorded:
                metadata["image_ids"] = recorded
            metadata["finished_epoch"] = time.time()
            write_metadata(directory, metadata)
    return directory


def run_matrix(
    output,
    *,
    repeats=5,
    configurations="ABC",
    workloads=WORKLOADS,
    config_dir=None,
    trial_runner=run_trial,
):
    if isinstance(repeats, bool) or not isinstance(repeats, int) or repeats < 1:
        raise ValueError("repeats must be >= 1")
    config_dir = Path(config_dir or ROOT / "experiments/configs")
    configs = [load_config(config_dir / f"{x}.json") for x in configurations]
    controls = [
        {k: v for k, v in c.items() if k not in ("name", "detector", "enforce")}
        for c in configs
    ]
    if any(x != controls[0] for x in controls):
        raise ValueError("A/B/C shared controls differ")
    completed = []
    # Rotate order across repeats to reduce confounding by host warmup or drift.
    for repeat in range(repeats):
        for workload in workloads:
            for c in (
                configs[repeat % len(configs) :] + configs[: repeat % len(configs)]
            ):
                completed.append(trial_runner(c, workload, Path(output)))
    return completed


def main(argv=None):
    p = argparse.ArgumentParser(
        description="Run isolated CloudShield A/B/C trials and preserve raw evidence."
    )
    p.add_argument("--output", type=Path, default=ROOT / "data/trials")
    p.add_argument(
        "--configurations", nargs="+", choices=list("ABC"), default=list("ABC")
    )
    p.add_argument("--workloads", nargs="+", choices=WORKLOADS, default=list(WORKLOADS))
    p.add_argument("--repeats", type=int, default=5)
    p.add_argument("--config-dir", type=Path, default=ROOT / "experiments/configs")
    p.add_argument(
        "--plan", action="store_true", help="print the matrix without Docker or traffic"
    )
    a = p.parse_args(argv)
    if a.repeats < 1:
        p.error("--repeats must be >= 1")
    if a.plan:
        print(
            json.dumps(
                dict(
                    trials=[
                        dict(configuration=c, workload=w, repeat=r + 1)
                        for r in range(a.repeats)
                        for w in a.workloads
                        for c in a.configurations
                    ]
                ),
                indent=2,
            )
        )
        return 0
    a.output.mkdir(parents=True, exist_ok=True)
    lock = ROOT / "data/.phase67.lock"
    acquired = False
    try:
        with lock.open("x") as f:
            f.write(str(os.getpid()))
        acquired = True
        paths = run_matrix(
            a.output,
            repeats=a.repeats,
            configurations=a.configurations,
            workloads=a.workloads,
            config_dir=a.config_dir,
        )
        for path in paths:
            print(path)
        return 0
    except KeyboardInterrupt:
        print(
            "Trial interrupted; cleanup attempted and metadata saved.", file=sys.stderr
        )
        return 130
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"trial-runner: {exc}", file=sys.stderr)
        return 2
    finally:
        if acquired:
            lock.unlink(missing_ok=True)


if __name__ == "__main__":
    raise SystemExit(main())
