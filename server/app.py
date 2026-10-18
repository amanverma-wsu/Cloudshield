"""The CloudShield web server's dynamic side (Phase 2).

Nginx serves the static page and reverse-proxies the two endpoints below to this Flask
app (that wiring lands in Day 2). The app is deliberately tiny:

  GET /healthz  -> liveness check, no real work. Used by the lab to know the server is up.
  GET /work     -> does a FIXED amount of server-side work, the same every request, so a
                   flood of these requests actually costs the server CPU in a repeatable way.
                   This is the endpoint the experiments hammer.

The work is a fixed number of SHA-256 iterations. It's deterministic (no clock, no random),
so the cost per request is stable across trials and the response is reproducible.
"""
from __future__ import annotations

import hashlib
import os

from flask import Flask, jsonify

WORK_ITERATIONS = int(os.environ.get("CS_WORK_ITERATIONS", "20000"))


def do_fixed_work(iterations: int) -> str:
    """Hash a seed `iterations` times and return the final digest. Pure and deterministic."""
    digest = b"cloudshield"
    for _ in range(iterations):
        digest = hashlib.sha256(digest).digest()
    return digest.hex()


def create_app() -> Flask:
    app = Flask(__name__)

    @app.get("/healthz")
    def healthz():
        return jsonify(status="ok"), 200

    @app.get("/work")
    def work():
        digest = do_fixed_work(WORK_ITERATIONS)
        return jsonify(status="ok", iterations=WORK_ITERATIONS, digest=digest), 200

    return app


app = create_app()
