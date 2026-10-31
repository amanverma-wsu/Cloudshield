"""Parse Nginx access records into request observations for the traffic monitor."""
from __future__ import annotations

from dataclasses import dataclass
import ipaddress
import json
import math
from typing import Iterable, Iterator, TextIO, TypeAlias


IPAddress: TypeAlias = ipaddress.IPv4Address | ipaddress.IPv6Address
COUNT_SCHEMA_VERSION = 1


@dataclass(frozen=True)
class RequestObservation:
    source_ip: IPAddress
    observed_at_epoch: float


@dataclass(frozen=True)
class WindowCount:
    source_ip: IPAddress
    window_start_epoch: int
    request_count: int


class AccessRecordError(ValueError):
    """A malformed Nginx access record with its input line number."""


def count_by_source_window(
    observations: Iterable[RequestObservation],
) -> list[WindowCount]:
    """Count observations in epoch-aligned one-second windows, in stable order."""
    counts: dict[tuple[IPAddress, int], int] = {}
    for observation in observations:
        window_start = math.floor(observation.observed_at_epoch)
        key = (observation.source_ip, window_start)
        counts[key] = counts.get(key, 0) + 1

    return [
        WindowCount(source_ip, window_start, count)
        for (source_ip, window_start), count in sorted(
            counts.items(),
            key=lambda item: (
                item[0][1],
                item[0][0].version,
                int(item[0][0]),
            ),
        )
    ]


def write_window_counts(counts: Iterable[WindowCount], output: TextIO) -> None:
    """Write versioned JSONL count records in the provided order."""
    for item in counts:
        record = {
            "schema_version": COUNT_SCHEMA_VERSION,
            "source_ip": str(item.source_ip),
            "window_start_epoch": item.window_start_epoch,
            "window_end_epoch": item.window_start_epoch + 1,
            "request_count": item.request_count,
        }
        output.write(json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n")


def parse_access_records(lines: Iterable[str]) -> Iterator[RequestObservation]:
    """Parse JSONL records, stopping with line context on the first malformed record."""
    for line_number, line in enumerate(lines, start=1):
        try:
            observation = parse_access_record(line)
        except ValueError as exc:
            raise AccessRecordError(
                f"invalid access record on line {line_number}: {exc}"
            ) from exc
        if observation is not None:
            yield observation


def _finite_number(record: dict[str, object], field: str) -> float:
    value = record.get(field)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be a number")
    try:
        number = float(value)
    except OverflowError as exc:
        raise ValueError(f"{field} must be finite") from exc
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
    schema_version = record.get("schema_version")
    if isinstance(schema_version, bool) or schema_version != 1:
        raise ValueError("unsupported access-record schema version")

    uri = record.get("uri")
    if not isinstance(uri, str):
        raise ValueError("uri must be a string")
    if uri != "/work":
        return None

    raw_source_ip = record.get("source_ip")
    if not isinstance(raw_source_ip, str):
        raise ValueError("source_ip must be a valid IP address")
    try:
        source_ip = ipaddress.ip_address(raw_source_ip)
    except ValueError as exc:
        raise ValueError("source_ip must be a valid IP address") from exc

    completed_at = _finite_number(record, "completed_at_epoch")
    request_time = _finite_number(record, "request_time_seconds")
    if request_time < 0:
        raise ValueError("request_time_seconds cannot be negative")
    method = record.get("method")
    if not isinstance(method, str) or not method:
        raise ValueError("method must be a non-empty string")
    status = record.get("status")
    if isinstance(status, bool) or not isinstance(status, int) or not 0 <= status <= 999:
        raise ValueError("status must be an integer from 0 to 999")

    return RequestObservation(
        source_ip=source_ip,
        observed_at_epoch=completed_at - request_time,
    )
