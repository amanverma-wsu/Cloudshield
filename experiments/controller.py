"""Causal window controller reusing phase 4 observations and phase 5 policies."""

from __future__ import annotations
from collections import Counter
import ipaddress
import math
from detect.detectors import SourceWindow, AdaptiveParams, detect_fixed, detect_adaptive
from limiter.rate_limiter import Detection as LimitDetection, plan_limit_actions


class Controller:
    def __init__(self, config, sources, start_epoch):
        self.config = config
        self.sources = sorted({ipaddress.IPv4Address(s) for s in sources}, key=int)
        self.start = int(start_epoch)
        self.next_window = self.start
        self.observed = Counter()
        self.history = []
        self.counts = []
        self.detections = []
        self.actions = []
        self._actions_seen = set()

    def observe(self, source_ip, timestamp):
        source = ipaddress.IPv4Address(source_ip)
        if source not in self.sources:
            raise ValueError(f"unknown trial source {source}")
        if not math.isfinite(timestamp):
            raise ValueError("nonfinite observation timestamp")
        if timestamp < self.start:
            return
        window = math.floor(timestamp)
        if window < self.next_window:
            raise ValueError(f"late observation for finalized window {window}")
        self.observed[source, window] += 1

    def advance(self, end_exclusive, decision_time):
        if not math.isfinite(decision_time):
            raise ValueError("decision time must be finite")
        if end_exclusive <= self.next_window:
            return []
        if decision_time < end_exclusive:
            raise ValueError("cannot finalize future windows")
        records = []
        for epoch in range(self.next_window, int(end_exclusive)):
            for source in self.sources:
                count = self.observed.pop((source, epoch), 0)
                self.history.append(SourceWindow(source, epoch, count))
                self.counts.append(
                    dict(
                        schema_version=1,
                        source_ip=str(source),
                        window_start_epoch=epoch,
                        window_end_epoch=epoch + 1,
                        request_count=count,
                    )
                )
            if self.config["detector"] == "fixed":
                results = detect_fixed(self.history, self.config["fixed_threshold"])
            elif self.config["detector"] == "adaptive":
                results = detect_adaptive(
                    self.history, AdaptiveParams(**self.config["adaptive"])
                )
            else:
                results = []
            by_ip = {x.source_ip: x for x in results if x.window_start_epoch == epoch}
            for source in self.sources:
                item = by_ip.get(source)
                record = dict(
                    schema_version=1,
                    detector=self.config["detector"],
                    source_ip=str(source),
                    window_start_epoch=epoch,
                    request_count=self.history[
                        -len(self.sources) + self.sources.index(source)
                    ].request_count,
                    threshold=item.threshold if item else None,
                    flagged=item.flagged if item else False,
                    decision_time_epoch=decision_time,
                )
                self.detections.append(record)
                records.append(record)
            planned = plan_limit_actions(
                [
                    LimitDetection(
                        ipaddress.ip_address(x["source_ip"]),
                        x["window_start_epoch"],
                        x["flagged"],
                    )
                    for x in self.detections
                ],
                release_after=self.config["limiter"]["release_after"],
                enforce=self.config["enforce"],
            )
            for action in planned:
                key = (action.action, str(action.source_ip), action.window_start_epoch)
                if key not in self._actions_seen:
                    self.actions.append(
                        dict(
                            schema_version=1,
                            action=action.action,
                            source_ip=str(action.source_ip),
                            window_start_epoch=action.window_start_epoch,
                            decision_time_epoch=decision_time,
                        )
                    )
                    self._actions_seen.add(key)
        self.next_window = max(self.next_window, int(end_exclusive))
        return records
