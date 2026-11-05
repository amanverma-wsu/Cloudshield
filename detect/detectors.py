"""Phase 5: fixed- and adaptive-threshold detectors over per-source window counts.

Input is the traffic monitor's output (one JSON object per source IP per one-second
window, with a request_count). Each detector decides, for every window, whether that
source is sending unusually high traffic and should be flagged. Detection and the actual
rate limiting are kept separate: these functions only decide *whether* a window is a flood,
never *how much* to restrict it.

Both detectors are pure and deterministic (no clock, no randomness), so a given input always
produces the same flags and trials are reproducible.

Fixed threshold
    One constant cutoff for every source and window. A window is flagged when its count is
    strictly greater than the cutoff. Simple; the cutoff is chosen from pilot measurements.

Adaptive threshold
    The cutoff follows each source's own recent rate. Per source, in time order, we keep an
    exponentially weighted mean and variance of the count and flag a window when its count is
    more than `k` standard deviations above that mean (with a floor so a near-silent source
    cannot be tripped by one extra request). Two safeguards matter:

      * Warmup: the first `warmup` windows of a source set the baseline and are never flagged,
        because there is not yet enough history to judge them.
      * Baseline-contamination guard: a flagged window does NOT update the baseline. Without
        this, a sustained flood would be slowly learned as "normal" and stop being flagged.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import ipaddress
import json
import math
import os
import sys
from typing import Iterable, Iterator, TextIO, TypeAlias


IPAddress: TypeAlias = ipaddress.IPv4Address | ipaddress.IPv6Address
DETECTION_SCHEMA_VERSION = 1


@dataclass(frozen=True)
class SourceWindow:
    source_ip: IPAddress
    window_start_epoch: int
    request_count: int


@dataclass(frozen=True)
class Detection:
    detector: str
    source_ip: IPAddress
    window_start_epoch: int
    request_count: int
    threshold: float | None
    flagged: bool


@dataclass(frozen=True)
class AdaptiveParams:
    alpha: float = 0.3
    k: float = 4.0
    warmup: int = 5
    min_threshold: float = 10.0


class CountRecordError(ValueError):
    """A malformed window-count record with its input line number."""


def _sort_key(detection: Detection) -> tuple[int, int, int]:
    return (
        detection.window_start_epoch,
        detection.source_ip.version,
        int(detection.source_ip),
    )


def detect_fixed(counts: Iterable[SourceWindow], threshold: float) -> list[Detection]:
    """Flag any window whose count is strictly above the constant threshold."""
    detections = [
        Detection(
            detector="fixed",
            source_ip=count.source_ip,
            window_start_epoch=count.window_start_epoch,
            request_count=count.request_count,
            threshold=float(threshold),
            flagged=count.request_count > threshold,
        )
        for count in counts
    ]
    return sorted(detections, key=_sort_key)


def detect_adaptive(
    counts: Iterable[SourceWindow], params: AdaptiveParams | None = None
) -> list[Detection]:
    """Flag windows that rise far above each source's own recent baseline."""
    if params is None:
        params = AdaptiveParams()

    by_source: dict[IPAddress, list[SourceWindow]] = defaultdict(list)
    for count in counts:
        by_source[count.source_ip].append(count)

    detections: list[Detection] = []
    for source_ip, windows in by_source.items():
        mean = 0.0
        variance = 0.0
        settled = 0  # windows that have updated the baseline
        for window in sorted(windows, key=lambda item: item.window_start_epoch):
            value = float(window.request_count)

            if settled < params.warmup:
                threshold: float | None = None
                flagged = False
                update_baseline = True
            else:
                threshold = max(
                    mean + params.k * math.sqrt(variance), params.min_threshold
                )
                flagged = value > threshold
                update_baseline = not flagged  # contamination guard

            if update_baseline:
                diff = value - mean
                increment = params.alpha * diff
                mean += increment
                variance = (1.0 - params.alpha) * (variance + diff * increment)
                settled += 1

            detections.append(
                Detection(
                    detector="adaptive",
                    source_ip=source_ip,
                    window_start_epoch=window.window_start_epoch,
                    request_count=window.request_count,
                    threshold=threshold,
                    flagged=flagged,
                )
            )

    return sorted(detections, key=_sort_key)


def write_detections(detections: Iterable[Detection], output: TextIO) -> None:
    """Write versioned JSONL detection records in the provided order."""
    for item in detections:
        record = {
            "schema_version": DETECTION_SCHEMA_VERSION,
            "detector": item.detector,
            "source_ip": str(item.source_ip),
            "window_start_epoch": item.window_start_epoch,
            "request_count": item.request_count,
            "threshold": item.threshold,
            "flagged": item.flagged,
        }
        output.write(json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n")


def parse_count_records(lines: Iterable[str]) -> Iterator[SourceWindow]:
    """Parse the monitor's count JSONL, stopping with line context on a bad record."""
    for line_number, line in enumerate(lines, start=1):
        stripped = line.strip()
        if not stripped:
            continue
        try:
            yield parse_count_record(stripped)
        except ValueError as exc:
            raise CountRecordError(
                f"invalid count record on line {line_number}: {exc}"
            ) from exc


def parse_count_record(line: str) -> SourceWindow:
    """Parse one window-count record emitted by the traffic monitor."""
    try:
        record = json.loads(line)
    except json.JSONDecodeError as exc:
        raise ValueError("count record is not valid JSON") from exc
    if not isinstance(record, dict):
        raise ValueError("count record must be a JSON object")

    schema_version = record.get("schema_version")
    if isinstance(schema_version, bool) or schema_version != 1:
        raise ValueError("unsupported count-record schema version")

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

    request_count = record.get("request_count")
    if isinstance(request_count, bool) or not isinstance(request_count, int):
        raise ValueError("request_count must be an integer")
    if request_count < 0:
        raise ValueError("request_count cannot be negative")

    return SourceWindow(
        source_ip=source_ip,
        window_start_epoch=window_start,
        request_count=request_count,
    )


def _adaptive_params_from_env(environ: dict[str, str]) -> AdaptiveParams:
    defaults = AdaptiveParams()
    return AdaptiveParams(
        alpha=float(environ.get("CS_ADAPTIVE_ALPHA", defaults.alpha)),
        k=float(environ.get("CS_ADAPTIVE_K", defaults.k)),
        warmup=int(environ.get("CS_ADAPTIVE_WARMUP", defaults.warmup)),
        min_threshold=float(
            environ.get("CS_ADAPTIVE_MIN_THRESHOLD", defaults.min_threshold)
        ),
    )


def main(
    argv: list[str] | None = None,
    input_stream: TextIO | None = None,
    output_stream: TextIO | None = None,
    error_stream: TextIO | None = None,
    environ: dict[str, str] | None = None,
) -> int:
    """Read count JSONL from stdin, run the chosen detector, write detection JSONL."""
    argv = sys.argv[1:] if argv is None else argv
    input_stream = sys.stdin if input_stream is None else input_stream
    output_stream = sys.stdout if output_stream is None else output_stream
    error_stream = sys.stderr if error_stream is None else error_stream
    environ = dict(os.environ) if environ is None else environ

    detector = argv[0] if argv else environ.get("CS_DETECTOR", "")
    if detector not in ("fixed", "adaptive"):
        print(
            "detectors: first argument must be 'fixed' or 'adaptive'",
            file=error_stream,
        )
        return 2

    try:
        counts = list(parse_count_records(input_stream))
    except CountRecordError as exc:
        print(f"detectors: {exc}", file=error_stream)
        return 2

    if detector == "fixed":
        raw_threshold = environ.get("CS_FIXED_THRESHOLD")
        if raw_threshold is None:
            print(
                "detectors: fixed detector needs CS_FIXED_THRESHOLD",
                file=error_stream,
            )
            return 2
        detections = detect_fixed(counts, float(raw_threshold))
    else:
        detections = detect_adaptive(counts, _adaptive_params_from_env(environ))

    write_detections(detections, output_stream)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
