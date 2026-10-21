"""Phase 3: Tests for Compose topology.
"""
from pathlib import Path

import yaml

COMPOSE = Path(__file__).resolve().parents[1] / "lab" / "docker-compose.yml"


def test_generators_run_in_separate_containers_on_isolated_lab_network():
    with COMPOSE.open(encoding="utf-8") as source:
        services = yaml.safe_load(source)["services"]

    for name in ("client", "flood"):
        service = services[name]
        assert service["build"]["context"] == "../workload"
        assert service["build"]["dockerfile"] == "Dockerfile"
        assert service["container_name"] == f"cs-{name}"
        assert "labnet" in service["networks"]
        assert "../data:/data" in service["volumes"]


def test_server_is_not_published_to_host():
    with COMPOSE.open(encoding="utf-8") as source:
        server = yaml.safe_load(source)["services"]["server"]

    assert "ports" not in server
