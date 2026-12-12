#!/usr/bin/env python3
"""
Bar charts comparing how new servers get ready in the autoscale testbed
(--expt=4): storage, k_peers and single, with fixed as the baseline.

Reads a results folder made by the mode comparison (one log per mode and seed,
plus runs.csv from autoscale_analyze.py --row) and writes four PNG files:

  degradation.png   user slowdown after the surge (degradation_ms)
  startup.png       time for a new server to become ready
  cost.png          server-seconds used
  overview.png      the three charts side by side

Each bar is the median over seeds (for start-up: the median over every
server booted in those runs).

Start-up times come from the raw logs, which git does not keep. They are
cached in <results_dir>/startup.csv, so the plots can be redrawn later
without the logs.

Usage (from the htsim directory, after scripts/run_autoscale.sh modes or
kpeers_path):
  python3 scripts/plot_modes.py [results_dir]      default: results_modes_ecmp
  python3 scripts/plot_modes.py results_kpeers_path \\
      --runs "user_conga-chunk_csig=User CONGA\\nchunks CSIG" ... \\
             "user_ecmp-chunk_ecmp=User ECMP\\nchunks ECMP\\n(baseline)" \\
      --note "All runs: k_peers, ..."
"""
import argparse
import csv
import os
import re
import statistics
import sys
from collections import defaultdict

import matplotlib
matplotlib.use("Agg")   # draw to files, no window
import matplotlib.pyplot as plt

# Bar colours: the categorical slots of the dataviz reference palette, in
# fixed order. The baseline is a neutral grey so it reads as "reference".
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17"]
BASELINE = "#b3b3b3"

# Default runs to draw, in order: (log tag, axis label). The last is the
# baseline. Override with --runs; "\n" in a label breaks the line.
DEFAULT_RUNS = [
    ("storage", "storage"),
    ("k_peers", "k_peers"),
    ("single",  "single"),
    ("fixed",   "fixed\n(baseline)"),
]
DEFAULT_NOTE = "All runs: ECMP paths, target autoscaler, p2c server LB, " \
               "24 -> 72 Gbps surge, 5 MB weights per new server."

MODES = []   # (tag, label, colour), filled in by main()

TEXT = "#191919"
TEXT_2 = "#666666"
GRID = "#e6e6e6"

# Columns written by autoscale_analyze.py --row (same as autoscale_aggregate.py).
RUN_COLS = ["tag", "seed", "base_p99_us", "peak_p99_us", "ratio",
            "degradation_ms", "recovery_ms", "peak_fleet", "final_fleet",
            "server_seconds"]

# "transfer-src<N> <start_us> <flow id> <bytes> <src node> <dst node>"
START_RE = re.compile(r"^transfer-src\d+ ([\d.]+) (\d+) \d+ \d+ (\d+)")
# "Flow transfer-src<N> <flow id> size ... end <end_us> ..."
END_RE = re.compile(r"^Flow transfer-src\d+ (\d+) size \d+ start \d+ end (\d+)")
BOOT_RE = re.compile(r"boot=([\d.]+)ms")


def read_runs(path):
    """Per mode: list of (seed, degradation_ms, server_seconds)."""
    runs = defaultdict(list)
    with open(path) as fh:
        for row in csv.reader(fh):
            if len(row) < len(RUN_COLS):
                continue
            r = dict(zip(RUN_COLS, row))
            runs[r["tag"]].append((r["seed"], float(r["degradation_ms"]),
                                   float(r["server_seconds"])))
    return runs


def startup_from_logs(logdir, tag, seed):
    """Start-up time (ms) of every server booted in one run.

    A boot is all weight flows to one server that started at the same instant;
    it ends when the last of them finishes. fixed mode moves no data, so every
    boot takes exactly --bootdelay, read from the run's banner."""
    log = os.path.join(logdir, "%s-s%s.log" % (tag, seed))
    err = open(log[:-len(".log")] + ".err").read()
    mode = re.search(r"^scale_mode : (\S+)", err, re.M)
    if mode is None or mode.group(1) == "fixed":
        boot_ms = float(BOOT_RE.search(err).group(1))
        for line in open(log):
            if line.startswith("RunStats"):
                toks = line.split()
                n_boots = int(toks[toks.index("starts") + 1]) - int(INIT_SERVERS)
                return [boot_ms] * n_boots
        return []

    starts, ends = {}, {}
    for line in open(log):
        m = START_RE.match(line)
        if m:
            starts[m.group(2)] = (float(m.group(1)), m.group(3))
            continue
        m = END_RE.match(line)
        if m:
            ends[m.group(1)] = float(m.group(2))

    boots = defaultdict(list)
    for fid, (t0, dst) in starts.items():
        boots[(dst, round(t0))].append((t0, ends.get(fid)))
    out = []
    for flows in boots.values():
        if any(e is None for _, e in flows):
            continue            # still copying when the run ended
        out.append((max(e for _, e in flows) - min(t for t, _ in flows)) / 1000.0)
    return out


def read_startup(results_dir, runs):
    """Start-up times per mode, from the logs if present, else the cache."""
    cache = os.path.join(results_dir, "startup.csv")
    logdir = os.path.join(results_dir, "logs")
    times = defaultdict(list)

    if os.path.isdir(logdir):
        with open(cache, "w") as fh:
            fh.write("mode,seed,startup_ms\n")
            for tag, _, _ in MODES:
                for seed, _, _ in runs.get(tag, []):
                    for t in startup_from_logs(logdir, tag, seed):
                        times[tag].append(t)
                        fh.write("%s,%s,%.3f\n" % (tag, seed, t))
        return times

    if not os.path.exists(cache):
        sys.exit("no logs/ and no startup.csv in %s" % results_dir)
    with open(cache) as fh:
        for r in csv.DictReader(fh):
            times[r["mode"]].append(float(r["startup_ms"]))
    return times


def bar_panel(ax, values, title, unit, fmt):
    """Horizontal bars, one per mode, each the median of its values.

    values: {tag: list of numbers}"""
    tags = [m for m in MODES if values.get(m[0])]
    ys = list(range(len(tags)))[::-1]          # first mode at the top
    meds = {t: statistics.median(values[t]) for t, _, _ in tags}
    top = max(meds.values())

    for y, (tag, _, colour) in zip(ys, tags):
        med = meds[tag]
        ax.barh(y, med, height=0.5, color=colour, zorder=2)
        # Value in text ink at the bar end: identity is the axis label.
        ax.text(med + top * 0.02, y, fmt % med + " " + unit,
                va="center", ha="left", color=TEXT, fontsize=9)

    ax.set_yticks(ys)
    ax.set_yticklabels([label for _, label, _ in tags], color=TEXT, fontsize=9.5)
    ax.set_xlim(0, top * 1.25)
    ax.set_title(title, loc="left", color=TEXT, fontsize=11, pad=10)
    ax.tick_params(axis="x", colors=TEXT_2, labelsize=8.5, length=0)
    ax.tick_params(axis="y", length=0)
    ax.grid(axis="x", color=GRID, linewidth=0.8, zorder=0)
    ax.set_axisbelow(True)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color("#bdbdbd")


PANELS = [
    # file name, title, unit, number format, data key
    ("degradation", "User slowdown after the surge\n(degradation_ms, lower is better)",
     "ms", "%.0f", "degradation"),
    ("startup", "Time for a new server to become ready\n(lower is faster)",
     "ms", "%.1f", "startup"),
    ("cost", "Cost: server-seconds used\n(lower is cheaper)",
     "s", "%.2f", "cost"),
]

FOOTNOTE = ("Bars: median over %d seeds (start-up: median over every server "
            "booted in those runs).\n%s")

INIT_SERVERS = 4


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("results_dir", nargs="?", default="results_modes_ecmp")
    ap.add_argument("--runs", nargs="+", metavar="TAG=LABEL",
                    help="runs to draw, in order, the last being the baseline "
                         "(default: storage k_peers single fixed)")
    ap.add_argument("--note", default=DEFAULT_NOTE,
                    help="second footnote line: what all runs have in common")
    args = ap.parse_args()

    chosen = DEFAULT_RUNS
    if args.runs:
        chosen = [(r.split("=", 1)[0], r.split("=", 1)[-1].replace("\\n", "\n"))
                  for r in args.runs]
    MODES[:] = [(tag, label, SERIES[i % len(SERIES)])
                for i, (tag, label) in enumerate(chosen[:-1])]
    MODES.append((chosen[-1][0], chosen[-1][1], BASELINE))

    runs = read_runs(os.path.join(args.results_dir, "runs.csv"))
    data = {
        "degradation": {t: [d for _, d, _ in rows] for t, rows in runs.items()},
        "cost": {t: [c for _, _, c in rows] for t, rows in runs.items()},
        "startup": read_startup(args.results_dir, runs),
    }
    n_seeds = max(len(rows) for rows in runs.values())
    note = FOOTNOTE % (n_seeds, args.note)

    outdir = os.path.join(args.results_dir, "plots")
    os.makedirs(outdir, exist_ok=True)

    # One file per chart.
    for name, title, unit, fmt, key in PANELS:
        fig, ax = plt.subplots(figsize=(6.4, 3.4))
        bar_panel(ax, data[key], title, unit, fmt)
        fig.text(0.01, 0.01, note, fontsize=7, color=TEXT_2, va="bottom")
        fig.subplots_adjust(left=0.17, right=0.97, top=0.80, bottom=0.26)
        fig.savefig(os.path.join(outdir, name + ".png"), dpi=200,
                    bbox_inches="tight", pad_inches=0.15)
        plt.close(fig)

    # All three side by side, for a slide or a report page.
    fig, axes = plt.subplots(1, 3, figsize=(15, 3.8))
    for ax, (_, title, unit, fmt, key) in zip(axes, PANELS):
        bar_panel(ax, data[key], title, unit, fmt)
    fig.text(0.01, 0.01, note, fontsize=8, color=TEXT_2, va="bottom")
    fig.subplots_adjust(left=0.08, right=0.99, top=0.80, bottom=0.22, wspace=0.62)
    fig.savefig(os.path.join(outdir, "overview.png"), dpi=200,
                bbox_inches="tight", pad_inches=0.15)
    plt.close(fig)

    print("wrote degradation.png, startup.png, cost.png, overview.png to %s" % outdir)


if __name__ == "__main__":
    main()
