"""Parse Nginx access records into request observations for the traffic monitor."""
from __future__ import annotations

from dataclasses import dataclass
import ipaddress
import json
import math
from typing import TypeAlias


IPAddress: TypeAlias = ipaddress.IPv4Address | ipaddress.IPv6Address


@dataclass(frozen=True)
class RequestObservation:
    source_ip: IPAddress
    observed_at_epoch: float


def _finite_number(record: dict[str, object], field: str) -> float:
    value = record.get(field)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be a number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{field} must be finite")
    return number


def parse_access_record(line: str) -> RequestObservation | None:
    """Parse one Nginx JSON access record; return None for non-/work requests."""
    try:
        record = json.loads(line)
    except json.JSONDecodeError as exc:
        raise ValueError("access record is not valid JSON") from exc
    if not isinstance(record, dict):
        raise ValueError("access record must be a JSON object")
    if record.get("schema_version") != 1:
        raise ValueError("unsupported access-record schema version")

    uri = record.get("uri")
    if not isinstance(uri, str):
        raise ValueError("uri must be a string")
    if uri != "/work":
        return None

    try:
        source_ip = ipaddress.ip_address(record["source_ip"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("source_ip must be a valid IP address") from exc

    completed_at = _finite_number(record, "completed_at_epoch")
    request_time = _finite_number(record, "request_time_seconds")
    if request_time < 0:
        raise ValueError("request_time_seconds cannot be negative")

    return RequestObservation(
        source_ip=source_ip,
        observed_at_epoch=completed_at - request_time,
    )
