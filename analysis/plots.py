"""Phase 8: report figures and a repeat-level summary from the phase 7 CSV.

Reads one row per trial. Bars are the mean across repeats, whiskers are the
sample standard deviation, and points are the individual trials. Empty metric
cells stay missing; they are not treated as zero. Detection delay is plotted
for W3 only, because A never flags and W1/W2 have no flood to detect.

This stage is pure reporting. It reads the CSV only and never runs Docker or traffic.
"""
from __future__ import annotations

import argparse
import csv
from pathlib import Path
import sys
import textwrap

import matplotlib

matplotlib.use("Agg", force=True)
from matplotlib.patches import Patch
import matplotlib.pyplot as plt
import pandas as pd


METRIC_FIELDS = (
    "success_rate",
    "median_latency_ms",
    "p95_latency_ms",
    "false_positive_rate",
    "false_negative_rate",
    "detection_delay_seconds",
)
CONFIG_ORDER = ("A", "B", "C")
CONFIG_LABELS = {"A": "A  No defense", "B": "B  Fixed", "C": "C  Adaptive"}
CONFIG_COLORS = {"A": "#8a93a5", "B": "#4f9dde", "C": "#43c59e"}
WORKLOAD_ORDER = ("W1", "W2", "W3")
WORKLOAD_LABELS = {
    "W1": "W1\nSteady normal",
    "W2": "W2\nLegit spike",
    "W3": "W3\nNormal + flood",
}
SUMMARY_FIELDS = ("configuration", "workload", "metric", "trials", "n", "mean", "std")

# metric, axis title, display scale
PANELS = {
    "success_rate.png": (
        "Legitimate success rate",
        (("Share of legitimate requests that returned HTTP 2xx", "success_rate", "proportion"),),
        None,
    ),
    "latency.png": (
        "Legitimate response time",
        (
            ("Median", "median_latency_ms", "milliseconds"),
            ("95th percentile", "p95_latency_ms", "milliseconds"),
        ),
        None,
    ),
    "error_rates.png": (
        "Detection mistakes",
        (
            ("False-positive rate", "false_positive_rate", "proportion"),
            ("False-negative rate", "false_negative_rate", "proportion"),
        ),
        None,
    ),
    "detection_delay.png": (
        "Detection delay",
        (
            (
                "Flood start to the first correct flag",
                "detection_delay_seconds",
                "seconds",
            ),
        ),
        "W3",
    ),
}


def _ordered(present, preferred):
    found = set(present)
    return [name for name in preferred if name in found] + sorted(found - set(preferred))


def _numeric(series, name):
    blank = series.str.strip() == ""
    converted = pd.to_numeric(series.where(~blank), errors="coerce")
    bad = ~blank & converted.isna()
    if bad.any():
        raise ValueError(f"{name} has a non-numeric value")
    return converted


def _prepare_trials(frame):
    """Check a string table of one row per trial. Blank metric cells become missing."""
    if frame.empty:
        raise ValueError("results CSV has no trials")
    required = ("configuration", "workload", *METRIC_FIELDS)
    missing = [column for column in required if column not in frame.columns]
    if missing:
        raise ValueError(f"results CSV is missing columns: {', '.join(missing)}")
    frame = frame.copy()
    for column in ("configuration", "workload", *METRIC_FIELDS):
        frame[column] = frame[column].astype(str)
    frame["configuration"] = frame["configuration"].str.strip()
    frame["workload"] = frame["workload"].str.strip()
    if frame["configuration"].eq("").any() or frame["workload"].eq("").any():
        raise ValueError("every trial needs a configuration and a workload")
    for metric in METRIC_FIELDS:
        frame[metric] = _numeric(frame[metric], metric)
    return frame


def read_trials_from_rows(rows):
    """Parse in-memory trial rows. Shared by the CSV reader and the tests."""
    return _prepare_trials(pd.DataFrame(list(rows)))


def read_trials(path):
    """Load one phase 7 summary row per trial. Blank metric cells become missing."""
    return _prepare_trials(pd.read_csv(path, dtype=str, keep_default_na=False))


def summarize(frame):
    """Mean and sample standard deviation for each configuration, workload, and metric."""
    rows = []
    configs = _ordered(frame["configuration"], CONFIG_ORDER)
    workloads = _ordered(frame["workload"], WORKLOAD_ORDER)
    for workload in workloads:
        for configuration in configs:
            cell = frame[
                (frame["configuration"] == configuration) & (frame["workload"] == workload)
            ]
            if cell.empty:
                continue
            for metric in METRIC_FIELDS:
                values = cell[metric].dropna()
                count = int(values.shape[0])
                rows.append(
                    {
                        "configuration": configuration,
                        "workload": workload,
                        "metric": metric,
                        "trials": int(cell.shape[0]),
                        "n": count,
                        "mean": None if count == 0 else float(values.mean()),
                        "std": None if count < 2 else float(values.std(ddof=1)),
                    }
                )
    return pd.DataFrame(rows, columns=list(SUMMARY_FIELDS))


def _scale(value, scale):
    if value is None or pd.isna(value):
        return None
    return float(value) * 100 if scale == "proportion" else float(value)


def _draw_panel(ax, frame, metric, scale, ylabel):
    workloads = _ordered(frame["workload"], WORKLOAD_ORDER)
    configs = _ordered(frame["configuration"], CONFIG_ORDER)
    if not workloads or not configs:
        ax.set_axis_off()
        ax.text(0.5, 0.5, "No trials", ha="center", va="center", transform=ax.transAxes)
        return
    width = 0.8 / len(configs)
    for index, configuration in enumerate(configs):
        offset = (index - (len(configs) - 1) / 2) * width
        centers = []
        means = []
        errors_x = []
        errors_y = []
        errors = []
        for place, workload in enumerate(workloads):
            cell = frame[
                (frame["configuration"] == configuration) & (frame["workload"] == workload)
            ]
            center = place + offset
            # A config that was never run for this workload is left blank.
            # A config that ran, but whose metric is empty, is labeled n/a rather than zero.
            if cell.empty:
                continue
            values = cell[metric].dropna()
            if values.empty:
                ax.text(
                    center,
                    0,
                    "n/a",
                    ha="center",
                    va="bottom",
                    color="#6b7a8d",
                    fontsize=8,
                    clip_on=True,
                )
                continue
            plotted = [_scale(value, scale) for value in values.tolist()]
            mean = sum(plotted) / len(plotted)
            centers.append(center)
            means.append(mean)
            count = len(plotted)
            for point, plotted_value in enumerate(plotted):
                shift = 0 if count == 1 else ((point - (count - 1) / 2) / count) * width * 0.45
                ax.scatter(
                    center + shift,
                    plotted_value,
                    s=16,
                    color="#1c2430",
                    zorder=3,
                )
            if count >= 2:
                deviation = pd.Series(plotted).std(ddof=1)
                errors_x.append(center)
                errors_y.append(mean)
                errors.append(float(deviation))
        if means:
            ax.bar(
                centers,
                means,
                width * 0.92,
                color=CONFIG_COLORS.get(configuration, "#4f9dde"),
                label=CONFIG_LABELS.get(configuration, configuration),
                zorder=2,
            )
        if errors:
            ax.errorbar(
                errors_x,
                errors_y,
                yerr=errors,
                fmt="none",
                ecolor="#1c2430",
                elinewidth=1,
                capsize=3,
                zorder=4,
            )
    ax.set_xticks(range(len(workloads)))
    ax.set_xticklabels([WORKLOAD_LABELS.get(name, name) for name in workloads])
    ax.set_xlim(-0.5, len(workloads) - 0.5)
    ax.set_ylabel(ylabel)
    ax.set_axisbelow(True)
    ax.yaxis.grid(True, color="#d5dde6")
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    if scale == "proportion":
        ax.set_ylim(0, 112)
    else:
        _, top = ax.get_ylim()
        ax.set_ylim(0, top * 1.15 if top else 1)


def _ylabel(scale):
    return {
        "proportion": "Percent",
        "milliseconds": "Milliseconds",
        "seconds": "Seconds",
    }[scale]


def write_figures(frame, directory):
    """Write the report PNGs. Returns the paths in a stable order."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    written = []
    for filename, title, panels, only_workload in (
        (name, *spec) for name, spec in PANELS.items()
    ):
        plotted = frame if only_workload is None else frame[frame["workload"] == only_workload]
        fig, axes = plt.subplots(
            1,
            len(panels),
            figsize=(5.2 * len(panels) + 1.4, 4.6),
            squeeze=False,
        )
        for ax, (subtitle, metric, scale) in zip(axes[0], panels):
            _draw_panel(ax, plotted, metric, scale, _ylabel(scale))
            ax.set_title(subtitle)
        fig.suptitle(title, fontsize=14, y=0.98)
        configs = _ordered(plotted["configuration"], CONFIG_ORDER)
        if len(configs):
            fig.legend(
                handles=[
                    Patch(
                        facecolor=CONFIG_COLORS.get(name, "#4f9dde"),
                        label=CONFIG_LABELS.get(name, name),
                    )
                    for name in configs
                ],
                loc="upper center",
                ncol=len(configs),
                frameon=False,
                bbox_to_anchor=(0.5, 0.90),
            )
        note = (
            "Bars are means across repeats. Whiskers are the sample standard deviation. "
            "Points are individual trials. n/a means the trials ran but every value was empty, not zero."
        )
        if only_workload == "W3":
            note += " A does not flag, so its delay stays empty."
        fig.tight_layout(rect=(0.01, 0.10, 0.99, 0.82))
        fig.text(
            0.5,
            0.01,
            "\n".join(textwrap.wrap(note, width=int(fig.get_size_inches()[0] * 13))),
            ha="center",
            va="bottom",
            color="#5c6b7a",
            fontsize=8,
        )
        path = directory / filename
        fig.savefig(path, dpi=140)
        plt.close(fig)
        written.append(path)
    return written


def write_summary(summary, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(SUMMARY_FIELDS))
        writer.writeheader()
        for record in summary.to_dict(orient="records"):
            row = {}
            for field in SUMMARY_FIELDS:
                value = record[field]
                row[field] = "" if value is None or pd.isna(value) else value
            writer.writerow(row)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Plot CloudShield trial results and write a mean/spread table; no Docker needed."
    )
    parser.add_argument("--input", type=Path, required=True, help="combined results CSV from analysis.metrics")
    parser.add_argument("--output", type=Path, required=True, help="directory for PNG figures and summary.csv")
    args = parser.parse_args(argv)
    try:
        frame = read_trials(args.input)
        summary = summarize(frame)
        args.output.mkdir(parents=True, exist_ok=True)
        figures = write_figures(frame, args.output)
        table = args.output / "summary.csv"
        write_summary(summary, table)
        for path in (*figures, table):
            print(path)
        return 0
    except (OSError, ValueError, KeyError) as exc:
        print(f"plots: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
