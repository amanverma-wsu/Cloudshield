"""Phase 1: static checks on the lab topology.

These run in CI without Docker. They encode the two things that matter about the lab:
the three hosts exist on one network, and that network is isolated (internal: true), so a
misconfig that would let the flood reach the real internet fails here instead of in a trial.
"""
from pathlib import Path

import yaml

COMPOSE = Path(__file__).resolve().parents[1] / "lab" / "docker-compose.yml"


def load():
    with open(COMPOSE) as f:
        return yaml.safe_load(f)


def test_compose_parses():
    assert load(), "docker-compose.yml is empty or invalid"


def test_three_lab_hosts_exist():
    services = load()["services"]
    for host in ("server", "client", "flood"):
        assert host in services, f"missing lab host: {host}"


def test_all_hosts_on_labnet():
    services = load()["services"]
    for host, spec in services.items():
        assert "labnet" in spec.get("networks", []), f"{host} is not on labnet"


def test_labnet_is_internal():
    net = load()["networks"]["labnet"]
    assert net.get("internal") is True, "labnet must be internal (no internet/campus route)"


def test_server_exposes_no_host_ports():
    # the server must not be published to the host; it's reached only from inside the lab
    assert "ports" not in load()["services"]["server"], "server must not publish host ports"
