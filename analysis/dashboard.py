"""Results dashboard: turn the combined trial CSV into one self-contained HTML page.

Reads the metrics output (one row per trial, written by analysis/metrics.py) and
writes a single HTML file that needs no web server and no external libraries. It
opens straight from disk in any browser, so it travels well for a demo or a report.

The page groups trials by configuration (A/B/C) and workload (W1/W2/W3), averages
the repeats, and draws the comparisons that answer the project question: do the
defenses keep legitimate users served during a flood, and does the adaptive
threshold do it without blocking real users.

This stage is pure reporting. It reads the CSV only and never runs Docker or traffic.
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import statistics
import sys


NUMERIC_FIELDS = (
    "legitimate_requests",
    "successful_requests",
    "failed_requests",
    "http_failures",
    "transport_errors",
    "timeouts",
    "success_rate",
    "median_latency_ms",
    "p95_latency_ms",
    "true_positive",
    "false_positive",
    "true_negative",
    "false_negative",
    "normal_source_windows",
    "flood_source_windows",
    "false_positive_rate",
    "false_negative_rate",
    "detection_delay_seconds",
)

# Averaged across repeats for each (configuration, workload) cell.
MEAN_FIELDS = (
    "success_rate",
    "median_latency_ms",
    "p95_latency_ms",
    "false_positive_rate",
    "false_negative_rate",
    "detection_delay_seconds",
)


def parse_number(value):
    """Return a float for a populated cell, or None for an empty one."""
    if value is None or value == "":
        return None
    return float(value)


def read_results_from_rows(rows):
    """Parse raw CSV row dicts into typed records. Shared by the CSV reader and tests."""
    rows = list(rows)
    if not rows:
        raise ValueError("results CSV has no trials")
    parsed = []
    for row in rows:
        record = {
            "trial_id": row.get("trial_id", ""),
            "configuration": row["configuration"],
            "workload": row["workload"],
        }
        for field in NUMERIC_FIELDS:
            if field in row:
                record[field] = parse_number(row[field])
        parsed.append(record)
    return parsed


def read_results(path):
    with Path(path).open(encoding="utf-8", newline="") as f:
        return read_results_from_rows(csv.DictReader(f))


def mean_or_none(values):
    present = [v for v in values if v is not None]
    if not present:
        return None
    return statistics.fmean(present)


def aggregate(rows):
    """Average repeats into one summary per (configuration, workload) cell."""
    cells = {}
    for row in rows:
        key = (row["configuration"], row["workload"])
        cells.setdefault(key, []).append(row)
    summary = []
    for (configuration, workload), group in sorted(cells.items()):
        cell = {
            "configuration": configuration,
            "workload": workload,
            "repeats": len(group),
        }
        for field in MEAN_FIELDS:
            cell[field] = mean_or_none([g.get(field) for g in group])
        summary.append(cell)
    return summary


def build_payload(rows):
    return {
        "cells": aggregate(rows),
        "trials": rows,
        "configurations": sorted({r["configuration"] for r in rows}),
        "workloads": sorted({r["workload"] for r in rows}),
    }


def render_html(payload):
    data = json.dumps(payload, allow_nan=False, indent=2)
    return _TEMPLATE.replace("__DATA__", data)


def main(argv=None):
    p = argparse.ArgumentParser(
        description="Build a self-contained results dashboard from the combined trial CSV; no Docker needed."
    )
    p.add_argument("--input", type=Path, required=True, help="combined results CSV")
    p.add_argument("--output", type=Path, required=True, help="dashboard HTML to write")
    a = p.parse_args(argv)
    try:
        rows = read_results(a.input)
        payload = build_payload(rows)
        a.output.parent.mkdir(parents=True, exist_ok=True)
        a.output.write_text(render_html(payload), encoding="utf-8")
        print(f"Wrote dashboard for {len(rows)} trials to {a.output}")
        return 0
    except (OSError, ValueError, KeyError) as exc:
        print(f"dashboard: {exc}", file=sys.stderr)
        return 2


_TEMPLATE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>CloudShield Results</title>
<style>
  :root {
    color-scheme: light dark;
    --bg: #0f1419;
    --panel: #1a2230;
    --ink: #e7edf5;
    --muted: #9fb0c3;
    --grid: #2b3647;
    --a: #8a93a5;
    --b: #4f9dde;
    --c: #43c59e;
    --warn: #e2725b;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    background: var(--bg);
    color: var(--ink);
    font: 15px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    padding: 28px 20px 60px;
  }
  .wrap { max-width: 1000px; margin: 0 auto; }
  h1 { font-size: 24px; margin: 0 0 4px; }
  h2 { font-size: 17px; margin: 36px 0 10px; }
  p.lead { color: var(--muted); margin: 0 0 8px; max-width: 70ch; }
  .legend { display: flex; gap: 18px; flex-wrap: wrap; margin: 14px 0 4px; font-size: 13px; color: var(--muted); }
  .legend span { display: inline-flex; align-items: center; gap: 6px; }
  .swatch { width: 12px; height: 12px; border-radius: 3px; display: inline-block; }
  .panel { background: var(--panel); border: 1px solid var(--grid); border-radius: 10px; padding: 16px 18px; margin-top: 12px; }
  .chart { width: 100%; height: auto; }
  .note { color: var(--muted); font-size: 13px; margin: 8px 0 0; }
  table { border-collapse: collapse; width: 100%; font-size: 13px; margin-top: 6px; }
  th, td { text-align: right; padding: 6px 10px; border-bottom: 1px solid var(--grid); }
  th:first-child, td:first-child { text-align: left; }
  thead th { color: var(--muted); font-weight: 600; }
  .empty { color: var(--muted); font-style: italic; }
  footer { color: var(--muted); font-size: 12px; margin-top: 40px; }
</style>
</head>
<body>
<div class="wrap">
  <h1>CloudShield Results</h1>
  <p class="lead">Fixed vs adaptive threshold detection under HTTP request floods. The
  measure that matters is the experience of legitimate users, not the raw traffic.</p>
  <div class="legend">
    <span><i class="swatch" style="background:var(--a)"></i>A &middot; No defense</span>
    <span><i class="swatch" style="background:var(--b)"></i>B &middot; Fixed threshold</span>
    <span><i class="swatch" style="background:var(--c)"></i>C &middot; Adaptive threshold</span>
  </div>

  <div id="charts"></div>

  <h2>All cells</h2>
  <div class="panel"><div id="table"></div></div>

  <footer id="footer"></footer>
</div>

<script id="payload" type="application/json">__DATA__</script>
<script>
const DATA = JSON.parse(document.getElementById("payload").textContent);
const CONF = { A: {label: "No defense", color: "#8a93a5"},
               B: {label: "Fixed", color: "#4f9dde"},
               C: {label: "Adaptive", color: "#43c59e"} };
const WORK = { W1: "Steady normal", W2: "Legit spike", W3: "Normal + flood" };

function cell(conf, work) {
  return DATA.cells.find(c => c.configuration === conf && c.workload === work) || null;
}
function fmtPct(v) { return v == null ? null : (v * 100).toFixed(1) + "%"; }
function fmtMs(v) { return v == null ? null : v.toFixed(1) + " ms"; }
function fmtS(v) { return v == null ? null : v.toFixed(2) + " s"; }

// Grouped bar chart. series: [{conf, value}] per workload group.
function barChart(title, subtitle, groups, fmt, opts) {
  opts = opts || {};
  const W = 960, H = 300, padL = 56, padR = 16, padT = 16, padB = 54;
  const plotW = W - padL - padR, plotH = H - padT - padB;
  const confs = DATA.configurations;
  const groupW = plotW / groups.length;
  const barW = Math.min(46, (groupW - 24) / confs.length);
  let max = opts.max != null ? opts.max : 0;
  if (opts.max == null) {
    for (const g of groups) for (const c of confs) {
      const v = g.values[c];
      if (v != null && v > max) max = v;
    }
    max = max <= 0 ? 1 : max * 1.15;
  }
  const y = v => padT + plotH - (v / max) * plotH;
  let svg = `<svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="${title}">`;
  // gridlines
  for (let i = 0; i <= 4; i++) {
    const gv = max * i / 4, gy = y(gv);
    svg += `<line x1="${padL}" y1="${gy}" x2="${W - padR}" y2="${gy}" stroke="#2b3647"/>`;
    svg += `<text x="${padL - 8}" y="${gy + 4}" fill="#9fb0c3" font-size="11" text-anchor="end">${opts.tick ? opts.tick(gv) : gv.toFixed(0)}</text>`;
  }
  groups.forEach((g, gi) => {
    const gx = padL + gi * groupW;
    const inner = (groupW - barW * confs.length) / 2;
    confs.forEach((c, ci) => {
      const v = g.values[c];
      const x = gx + inner + ci * barW;
      if (v == null) {
        svg += `<text x="${x + barW / 2}" y="${padT + plotH - 6}" fill="#6b7a8d" font-size="10" text-anchor="middle">n/a</text>`;
        return;
      }
      const yy = y(v), hh = padT + plotH - yy;
      svg += `<rect x="${x + 3}" y="${yy}" width="${barW - 6}" height="${hh}" rx="2" fill="${CONF[c].color}"><title>${CONF[c].label}: ${fmt(v)}</title></rect>`;
      svg += `<text x="${x + barW / 2}" y="${yy - 5}" fill="#e7edf5" font-size="10" text-anchor="middle">${fmt(v)}</text>`;
    });
    svg += `<text x="${gx + groupW / 2}" y="${H - 30}" fill="#e7edf5" font-size="12" text-anchor="middle">${g.label}</text>`;
    svg += `<text x="${gx + groupW / 2}" y="${H - 14}" fill="#9fb0c3" font-size="11" text-anchor="middle">${g.sublabel || ""}</text>`;
  });
  svg += `</svg>`;
  return `<h2>${title}</h2><p class="lead">${subtitle}</p><div class="panel">${svg}</div>`;
}

function groupsFor(field) {
  return DATA.workloads.map(w => {
    const values = {};
    for (const c of DATA.configurations) {
      const cc = cell(c, w);
      values[c] = cc ? cc[field] : null;
    }
    return { label: w, sublabel: WORK[w] || "", values };
  });
}

const out = [];
out.push(barChart(
  "Legitimate success rate",
  "Share of real-user requests that succeeded. Higher is better. The gap shows up under W3, where a flood runs while real clients keep working.",
  groupsFor("success_rate"), fmtPct, { max: 1, tick: v => (v * 100).toFixed(0) + "%" }
));
out.push(barChart(
  "Median response time",
  "Typical latency seen by legitimate users. Lower is better.",
  groupsFor("median_latency_ms"), fmtMs, { tick: v => v.toFixed(0) }
));
out.push(barChart(
  "False-positive rate",
  "Normal source-windows wrongly flagged as a flood. Lower is better. This is the cost of over-eager detection: blocking real people. Watch W2, the legitimate spike.",
  groupsFor("false_positive_rate"), fmtPct, { max: 1, tick: v => (v * 100).toFixed(0) + "%" }
));
out.push(barChart(
  "Detection delay",
  "Time from the start of the flood to the first flag, under W3. Lower is faster. No defense (A) never flags, so it has no delay to show.",
  groupsFor("detection_delay_seconds"), fmtS, { tick: v => v.toFixed(1) }
));
document.getElementById("charts").innerHTML = out.join("");

// Table of every cell.
function tableHtml() {
  const cols = [
    ["Success", c => fmtPct(c.success_rate)],
    ["Median", c => fmtMs(c.median_latency_ms)],
    ["p95", c => fmtMs(c.p95_latency_ms)],
    ["FP rate", c => fmtPct(c.false_positive_rate)],
    ["FN rate", c => fmtPct(c.false_negative_rate)],
    ["Detect", c => fmtS(c.detection_delay_seconds)],
    ["Repeats", c => String(c.repeats)],
  ];
  let h = "<table><thead><tr><th>Config</th><th>Workload</th>";
  for (const [name] of cols) h += `<th>${name}</th>`;
  h += "</tr></thead><tbody>";
  for (const c of DATA.cells) {
    h += `<tr><td>${c.configuration} &middot; ${CONF[c.configuration] ? CONF[c.configuration].label : ""}</td>`;
    h += `<td>${c.workload} &middot; ${WORK[c.workload] || ""}</td>`;
    for (const [, fn] of cols) {
      const v = fn(c);
      h += v == null ? `<td class="empty">n/a</td>` : `<td>${v}</td>`;
    }
    h += "</tr>";
  }
  h += "</tbody></table>";
  return h;
}
document.getElementById("table").innerHTML = tableHtml();

const trials = DATA.trials.length;
document.getElementById("footer").textContent =
  `Built from ${trials} trial${trials === 1 ? "" : "s"} across ${DATA.cells.length} configuration-workload cells. Generated by analysis/dashboard.py.`;
</script>
</body>
</html>
"""


if __name__ == "__main__":
    raise SystemExit(main())
