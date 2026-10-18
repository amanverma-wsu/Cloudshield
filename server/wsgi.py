"""Gunicorn entrypoint: `gunicorn -b 0.0.0.0:8000 server.wsgi:app`."""
from server.app import app

__all__ = ["app"]
