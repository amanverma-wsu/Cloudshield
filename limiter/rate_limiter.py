"""Phase 5: per-source rate limiting driven by detector output.

The detectors decide *whether* a source is flooding; this module decides *how much* to
restrict a flagged source and turns that into nftables actions. Detection and protection are
deliberately separate, and the rate-limit policy is the same in both defended configurations
(B and C), so any difference in results comes from the detector, not the limiter.

Mechanism (handle-free, so apply/remove are simple and reversible):

  * At lab bring-up, one static nftables rule rate-limits any packet whose source address is
    in the set ``cs_limited`` (the rate and burst come from the RateLimit policy).
  * To limit a source we add its IP to that set; to release it we remove the IP. The planner
    here reads the detector's per-window flags and emits those apply/remove actions.

A source is limited from its first flagged window and released only after it stays clean for
``release_after`` consecutive windows, which stops a source from flapping in and out of the
set on a single quiet second. With ``enforce=False`` the limiter is in the path but does
nothing, which is configuration A (no defense): the planner emits no actions.

Everything here is pure and deterministic. The nftables commands are produced as strings; the
lab scripts run them with the privileges that needs.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import ipaddress
import json
import os
import sys
from typing import Iterable, Iterator, TextIO, TypeAlias


IPAddress: TypeAlias = ipaddress.IPv4Address | ipaddress.IPv6Address
ACTION_SCHEMA_VERSION = 1
LIMITED_SET = "cs_limited"
NFT_TABLE = "inet cloudshield"


@dataclass(frozen=True)
class RateLimit:
    rate_per_second: int = 50
    burst: int = 20


@dataclass(frozen=True)
class Detection:
    source_ip: IPAddress
    window_start_epoch: int
    flagged: bool


@dataclass(frozen=True)
class LimitAction:
    action: str  # "apply" or "remove"
    source_ip: IPAddress
    window_start_epoch: int


class DetectionRecordError(ValueError):
    """A malformed detection record with its input line number."""


def _sort_key(action: LimitAction) -> tuple[int, int, int]:
    return (
        action.window_start_epoch,
        action.source_ip.version,
        int(action.source_ip),
    )


def plan_limit_actions(
    detections: Iterable[Detection],
    release_after: int = 2,
    enforce: bool = True,
) -> list[LimitAction]:
    """Turn per-window detector flags into apply/remove actions per source.

    A source is limited on its first flagged window and released only after ``release_after``
    consecutive unflagged windows. With ``enforce=False`` no actions are produced.
    """
    if not enforce:
        return []

    by_source: dict[IPAddress, list[Detection]] = defaultdict(list)
    for detection in detections:
        by_source[detection.source_ip].append(detection)

    actions: list[LimitAction] = []
    for source_ip, items in by_source.items():
        limited = False
        clean_streak = 0
        for detection in sorted(items, key=lambda item: item.window_start_epoch):
            if not limited:
                if detection.flagged:
                    limited = True
                    clean_streak = 0
                    actions.append(
                        LimitAction("apply", source_ip, detection.window_start_epoch)
                    )
            else:
                if detection.flagged:
                    clean_streak = 0
                else:
                    clean_streak += 1
                    if clean_streak >= release_after:
                        limited = False
                        clean_streak = 0
                        actions.append(
                            LimitAction(
                                "remove", source_ip, detection.window_start_epoch
                            )
                        )

    return sorted(actions, key=_sort_key)


def nft_setup_commands(limit: RateLimit) -> list[str]:
    """The one-time rules that create the limited set and the static rate-limit rule."""
    return [
        f"nft add table {NFT_TABLE}",
        f"nft add set {NFT_TABLE} {LIMITED_SET} {{ type ipv4_addr ; }}",
        f"nft add chain {NFT_TABLE} ratelimit {{ type filter hook prerouting priority 0 ; }}",
        (
            f"nft add rule {NFT_TABLE} ratelimit ip saddr @{LIMITED_SET} "
            f"limit rate over {limit.rate_per_second}/second burst {limit.burst} packets drop"
        ),
    ]


def nft_apply_command(source_ip: IPAddress) -> str:
    """Add a source to the limited set (start restricting it)."""
    return f"nft add element {NFT_TABLE} {LIMITED_SET} {{ {source_ip} }}"


def nft_remove_command(source_ip: IPAddress) -> str:
    """Remove a source from the limited set (release it)."""
    return f"nft delete element {NFT_TABLE} {LIMITED_SET} {{ {source_ip} }}"


def write_limit_actions(actions: Iterable[LimitAction], output: TextIO) -> None:
    """Write versioned JSONL action records in the provided order."""
    for item in actions:
        record = {
            "schema_version": ACTION_SCHEMA_VERSION,
            "action": item.action,
            "source_ip": str(item.source_ip),
            "window_start_epoch": item.window_start_epoch,
            "command": (
                nft_apply_command(item.source_ip)
                if item.action == "apply"
                else nft_remove_command(item.source_ip)
            ),
        }
        output.write(json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n")


def parse_detection_records(lines: Iterable[str]) -> Iterator[Detection]:
    """Parse the detectors' detection JSONL, stopping with line context on a bad record."""
    for line_number, line in enumerate(lines, start=1):
        stripped = line.strip()
        if not stripped:
            continue
        try:
            yield parse_detection_record(stripped)
        except ValueError as exc:
            raise DetectionRecordError(
                f"invalid detection record on line {line_number}: {exc}"
            ) from exc


def parse_detection_record(line: str) -> Detection:
    """Parse one detection record emitted by a detector."""
    try:
        record = json.loads(line)
    except json.JSONDecodeError as exc:
        raise ValueError("detection record is not valid JSON") from exc
    if not isinstance(record, dict):
        raise ValueError("detection record must be a JSON object")

    schema_version = record.get("schema_version")
    if isinstance(schema_version, bool) or schema_version != 1:
        raise ValueError("unsupported detection-record schema version")

    raw_source_ip = record.get("source_ip")
    if not isinstance(raw_source_ip, str):
        raise ValueError("source_ip must be a valid IP address")
    try:
        source_ip = ipaddress.ip_address(raw_source_ip)
    except ValueError as exc:
        raise ValueError("source_ip must be a valid IP address") from exc

    window_start = record.get("window_start_epoch")
    if isinstance(window_start, bool) or not isinstance(window_start, int):
        raise ValueError("window_start_epoch must be an integer")

    flagged = record.get("flagged")
    if not isinstance(flagged, bool):
        raise ValueError("flagged must be a boolean")

    return Detection(
        source_ip=source_ip,
        window_start_epoch=window_start,
        flagged=flagged,
    )


def _limit_from_env(environ: dict[str, str]) -> RateLimit:
    defaults = RateLimit()
    return RateLimit(
        rate_per_second=int(environ.get("CS_LIMIT_RATE", defaults.rate_per_second)),
        burst=int(environ.get("CS_LIMIT_BURST", defaults.burst)),
    )


def main(
    argv: list[str] | None = None,
    input_stream: TextIO | None = None,
    output_stream: TextIO | None = None,
    error_stream: TextIO | None = None,
    environ: dict[str, str] | None = None,
) -> int:
    """Read detection JSONL from stdin, plan rate-limit actions, write action JSONL.

    With CS_ENFORCE unset or "0" the limiter is disabled (configuration A) and emits nothing.
    """
    input_stream = sys.stdin if input_stream is None else input_stream
    output_stream = sys.stdout if output_stream is None else output_stream
    error_stream = sys.stderr if error_stream is None else error_stream
    environ = dict(os.environ) if environ is None else environ

    enforce = environ.get("CS_ENFORCE", "1") not in ("", "0", "false", "False")
    release_after = int(environ.get("CS_RELEASE_AFTER", "2"))

    try:
        detections = list(parse_detection_records(input_stream))
    except DetectionRecordError as exc:
        print(f"rate-limiter: {exc}", file=error_stream)
        return 2

    actions = plan_limit_actions(detections, release_after=release_after, enforce=enforce)
    write_limit_actions(actions, output_stream)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
