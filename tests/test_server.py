"""Phase 2: unit tests for the Flask app, via the test client (no network, no Nginx)."""
from server.app import create_app, do_fixed_work


def client():
    app = create_app()
    app.testing = True
    return app.test_client()


def test_healthz_ok():
    r = client().get("/healthz")
    assert r.status_code == 200
    assert r.get_json()["status"] == "ok"


def test_work_returns_digest():
    r = client().get("/work")
    assert r.status_code == 200
    body = r.get_json()
    assert body["status"] == "ok"
    assert body["iterations"] > 0
    assert len(body["digest"]) == 64


def test_work_is_deterministic():
    assert do_fixed_work(1000) == do_fixed_work(1000)


def test_unknown_route_404():
    assert client().get("/nope").status_code == 404
