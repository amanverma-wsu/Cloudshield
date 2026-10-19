"""Phase 2 (day 2): static checks on the Nginx config and the server wiring.

No Docker needed in CI -- these read the config and compose files and assert the server is
put together the way the experiments need: Nginx serves the static page and reverse-proxies
the two dynamic endpoints to the Flask app, and the server is still isolated (no host ports).
"""
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
NGINX = ROOT / "server" / "nginx.conf"
COMPOSE = ROOT / "lab" / "docker-compose.yml"
STATIC = ROOT / "server" / "static" / "index.html"


def nginx_text():
    return NGINX.read_text()


def test_static_index_exists():
    assert STATIC.is_file()
    assert "CloudShield" in STATIC.read_text()


def test_nginx_proxies_dynamic_endpoints():
    text = nginx_text()
    assert "location = /healthz" in text
    assert "location = /work" in text
    assert text.count("proxy_pass http://flask_app") >= 2


def test_nginx_upstream_points_at_flask():
    text = nginx_text()
    assert "upstream flask_app" in text
    assert "127.0.0.1:8000" in text


def test_nginx_serves_static_root():
    text = nginx_text()
    assert "root /usr/share/nginx/html;" in text
    assert "location / {" in text


def test_compose_server_builds_from_dockerfile():
    compose = yaml.safe_load(COMPOSE.read_text())
    server = compose["services"]["server"]
    assert "build" in server, "server should build the Nginx+Flask image, not use a base image"
    assert server["build"]["dockerfile"] == "server/Dockerfile"


def test_server_still_has_no_host_ports():
    compose = yaml.safe_load(COMPOSE.read_text())
    assert "ports" not in compose["services"]["server"]
