"""Phase 4: Nginx request-observation input for the traffic monitor."""
from pathlib import Path


NGINX = Path(__file__).resolve().parents[1] / "server" / "nginx.conf"


def test_nginx_logs_work_requests_as_structured_observations():
    text = NGINX.read_text(encoding="utf-8")

    assert "log_format cloudshield_json escape=json" in text
    assert '"schema_version":1' in text
    assert '"completed_at_epoch":$msec' in text
    assert '"request_time_seconds":$request_time' in text
    assert '"source_ip":"$remote_addr"' in text
    assert '"method":"$request_method"' in text
    assert '"uri":"$uri"' in text
    assert '"status":$status' in text
    assert "access_log off;" in text
    assert (
        "location = /work {\n"
        "            access_log /dev/stdout cloudshield_json;"
    ) in text


def test_nginx_uses_observed_address_instead_of_trusting_forwarded_headers():
    text = NGINX.read_text(encoding="utf-8")

    assert text.count("proxy_set_header X-Forwarded-For $remote_addr;") == 2
    assert "real_ip_header" not in text
