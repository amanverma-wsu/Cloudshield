"""Phase 7: legitimate-user metrics and source-window confusion classification."""

from __future__ import annotations
import argparse
import csv
import ipaddress
import json
import math
from pathlib import Path
import sys


def finite(value, name, minimum=0):
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value < minimum
    ):
        raise ValueError(f"{name} must be finite and >= {minimum}")
    return float(value)


def percentile(values, p):
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * p
    lo = math.floor(position)
    hi = math.ceil(position)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (position - lo)


def request_metrics(records):
    latencies = []
    total = success = http_failures = transport = timeouts = 0
    for r in records:
        if (
            not isinstance(r, dict)
            or type(r.get("schema_version")) is not int
            or r["schema_version"] != 1
        ):
            raise ValueError("unsupported request schema")
        if r.get("workload") not in ("legitimate", "flood"):
            raise ValueError("unknown request workload")
        latency = finite(r.get("duration_ms"), "duration_ms")
        status = r.get("status_code")
        error = r.get("error")
        if status is not None and (type(status) is not int or not 100 <= status <= 599):
            raise ValueError("invalid HTTP status")
        if (status is None) != (error is not None):
            raise ValueError("status/error fields are inconsistent")
        if error is not None and (
            not isinstance(error, dict) or not isinstance(error.get("type"), str)
        ):
            raise ValueError("invalid transport error")
        if r["workload"] != "legitimate":
            continue
        total += 1
        if error is not None:
            transport += 1
            if "timeout" in error["type"].lower():
                timeouts += 1
        elif 200 <= status < 300:
            success += 1
            latencies.append(latency)
        else:
            http_failures += 1
    return dict(
        legitimate_requests=total,
        successful_requests=success,
        failed_requests=total - success,
        http_failures=http_failures,
        transport_errors=transport,
        timeouts=timeouts,
        success_rate=success / total if total else None,
        median_latency_ms=percentile(latencies, 0.5),
        p95_latency_ms=percentile(latencies, 0.95),
    )


def classify_windows(detections, metadata):
    if metadata.get("status") != "complete":
        raise ValueError("metrics require a complete trial")
    start, end = metadata["start_epoch"], metadata["end_epoch"]
    if type(start) is not int or type(end) is not int or end <= start:
        raise ValueError("invalid trial epoch bounds")
    sources = {str(ipaddress.ip_address(x)) for x in metadata["sources"].values()}
    if len(sources) != len(metadata["sources"]):
        raise ValueError("trial roles must use distinct source IPs")
    attacks = []
    for attack in metadata.get("flood_intervals", []):
        a, b = finite(attack["start_epoch"], "attack start"), finite(
            attack["end_epoch"], "attack end"
        )
        ip = str(ipaddress.ip_address(attack["source_ip"]))
        if ip not in sources or a < start or b > end or b <= a:
            raise ValueError("invalid flood interval")
        attacks.append((ip, a, b))
    grid = {}
    for d in detections:
        if type(d.get("schema_version")) is not int or d["schema_version"] != 1:
            raise ValueError("unsupported detection schema")
        ip = str(ipaddress.ip_address(d["source_ip"]))
        epoch = d["window_start_epoch"]
        if type(epoch) is not int or ip not in sources or not start <= epoch < end:
            raise ValueError("unexpected detection interval")
        if not isinstance(d["flagged"], bool):
            raise ValueError("flagged must be boolean")
        when = finite(d["decision_time_epoch"], "decision time")
        if when < epoch + 1:
            raise ValueError("decision recorded before its window ended")
        key = ip, epoch
        if key in grid:
            raise ValueError("duplicate detection interval")
        grid[key] = d
    expected = len(sources) * (end - start)
    if len(grid) != expected:
        raise ValueError(
            f"missing detection intervals: expected {expected}, received {len(grid)}"
        )
    counts = dict(true_positive=0, false_positive=0, true_negative=0, false_negative=0)
    rows = []
    delays = []
    for (ip, epoch), d in sorted(
        grid.items(), key=lambda x: (x[0][1], int(ipaddress.ip_address(x[0][0])))
    ):
        matched = [
            a
            for source, a, b in attacks
            if source == ip and epoch < b and epoch + 1 > a
        ]
        actual = bool(matched)
        flag = d["flagged"]
        category = (
            ("true_positive" if flag else "false_negative")
            if actual
            else ("false_positive" if flag else "true_negative")
        )
        counts[category] += 1
        rows.append(
            dict(
                source_ip=ip,
                window_start_epoch=epoch,
                ground_truth="flood" if actual else "normal",
                flagged=flag,
                classification=category,
                decision_time_epoch=d["decision_time_epoch"],
            )
        )
        if actual and flag:
            delays.append(max(0, d["decision_time_epoch"] - min(matched)))
    normals = counts["false_positive"] + counts["true_negative"]
    floods = counts["false_negative"] + counts["true_positive"]
    counts.update(
        normal_source_windows=normals,
        flood_source_windows=floods,
        false_positive_rate=counts["false_positive"] / normals if normals else None,
        false_negative_rate=counts["false_negative"] / floods if floods else None,
        detection_delay_seconds=min(delays) if delays else None,
    )
    return rows, counts


def read_jsonl(path):
    with Path(path).open(encoding="utf-8") as f:
        for line_no, line in enumerate(f, 1):
            if not line.strip():
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{line_no}: invalid JSON") from exc


def write_csv(path, records, fields=None):
    records = list(records)
    if fields is None:
        fields = list(records[0]) if records else []
    with Path(path).open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(records)


def summarize_trial(directory, *, write_outputs=True):
    directory = Path(directory)
    metadata = json.loads((directory / "metadata.json").read_text(encoding="utf-8"))
    if metadata.get("status") != "complete":
        raise ValueError(f"{directory}: metrics require a complete trial")
    summary = {k: metadata[k] for k in ("trial_id", "configuration", "workload")}
    summary.update(request_metrics(read_jsonl(directory / "requests.jsonl")))
    classified, detection_metrics = classify_windows(
        read_jsonl(directory / "detections.jsonl"), metadata
    )
    summary.update(detection_metrics)
    if write_outputs:
        (directory / "metrics.json").write_text(
            json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8"
        )
        write_csv(directory / "classification.csv", classified)
    return summary


def main(argv=None):
    p = argparse.ArgumentParser(
        description="Calculate per-trial metrics and source-window labels; no Docker needed."
    )
    p.add_argument(
        "--input",
        type=Path,
        required=True,
        help="one trial directory or root containing trials",
    )
    p.add_argument(
        "--output",
        type=Path,
        required=True,
        help="combined summary CSV (one row per trial)",
    )
    a = p.parse_args(argv)
    try:
        if (a.input / "metadata.json").exists():
            directories = [a.input]
        else:
            directories = sorted(x.parent for x in a.input.rglob("metadata.json"))
        if not directories:
            raise ValueError("no trials found")
        results = []
        for directory in directories:
            m = json.loads((directory / "metadata.json").read_text())
            if m.get("status") != "complete":
                print(f'Skipping {directory}: {m.get("status")}', file=sys.stderr)
                continue
            results.append(summarize_trial(directory))
        if not results:
            raise ValueError("no complete trials found")
        a.output.parent.mkdir(parents=True, exist_ok=True)
        write_csv(a.output, results)
        print(f"Wrote {len(results)} trial summaries to {a.output}")
        return 0
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"metrics: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
