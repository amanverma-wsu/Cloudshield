"""Validated shared controls for the three comparable experiment configurations."""

from __future__ import annotations
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def number(value, name, minimum=0, integer=False):
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
    ):
        raise ValueError(f"{name} must be a finite number")
    if value < minimum or (integer and not isinstance(value, int)):
        raise ValueError(
            f'{name} must be {"an integer " if integer else ""}>= {minimum}'
        )
    return value


def object_keys(value, keys, name):
    if not isinstance(value, dict) or set(value) != set(keys):
        raise ValueError(f'{name} must contain exactly: {", ".join(sorted(keys))}')


def validate_config(c):
    object_keys(
        c,
        {
            "schema_version",
            "name",
            "detector",
            "enforce",
            "target",
            "duration_seconds",
            "flood_start_seconds",
            "flood_duration_seconds",
            "lateness_seconds",
            "legitimate_rps",
            "spike_rps",
            "flood_rps",
            "client_concurrency",
            "flood_concurrency",
            "server_cpus",
            "work_iterations",
            "fixed_threshold",
            "adaptive",
            "limiter",
        },
        "configuration",
    )
    object_keys(c["adaptive"], {"alpha", "k", "warmup", "min_threshold"}, "adaptive")
    object_keys(c["limiter"], {"rate_per_second", "burst", "release_after"}, "limiter")
    expected = {"A": ("none", False), "B": ("fixed", True), "C": ("adaptive", True)}
    if (
        type(c["schema_version"]) is not int
        or c["schema_version"] != 1
        or not isinstance(c["name"], str)
        or c["name"] not in expected
    ):
        raise ValueError("expected configuration A, B or C, schema_version 1")
    if (c.get("detector"), c.get("enforce")) != expected[c["name"]] or not isinstance(
        c["enforce"], bool
    ):
        raise ValueError("A must be undefended, B fixed, C adaptive")
    if c.get("target") != "http://server/work":
        raise ValueError("target must remain http://server/work")
    for k in (
        "duration_seconds",
        "flood_start_seconds",
        "flood_duration_seconds",
        "lateness_seconds",
    ):
        number(c[k], k, 1, True)
    if c["flood_start_seconds"] + c["flood_duration_seconds"] > c["duration_seconds"]:
        raise ValueError("flood must fit inside trial")
    if c["flood_duration_seconds"] > 60:
        raise ValueError("flood duration exceeds existing 60-second bound")
    for k in ("legitimate_rps", "spike_rps", "flood_rps", "server_cpus"):
        number(c[k], k, 0.001)
    if c["flood_rps"] > 20:
        raise ValueError("flood rate exceeds existing 20-rps bound")
    if c["spike_rps"] <= c["legitimate_rps"]:
        raise ValueError("spike must exceed baseline")
    number(c["fixed_threshold"], "fixed_threshold")
    for k in ("client_concurrency", "flood_concurrency", "work_iterations"):
        number(c[k], k, 1, True)
    if c["flood_concurrency"] > 8:
        raise ValueError("flood concurrency exceeds existing bound of 8")
    for k in ("rate_per_second", "burst", "release_after"):
        number(c["limiter"][k], k, 1, True)
    a = c["adaptive"]
    number(a["alpha"], "alpha", 0.000001)
    if a["alpha"] > 1:
        raise ValueError("alpha must be <= 1")
    number(a["k"], "k", 0.000001)
    number(a["warmup"], "warmup", 1, True)
    number(a["min_threshold"], "min_threshold")
    if c["flood_start_seconds"] < a["warmup"]:
        raise ValueError("allow adaptive warmup before starting flood")
    return c


def load_config(path):
    return validate_config(json.loads(Path(path).read_text(encoding="utf-8")))
