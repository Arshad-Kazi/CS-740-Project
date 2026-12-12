#!/usr/bin/env python3
"""
Plot the storage-server sweep (scripts/run_storage_scaling.sh): boot time and
peak user latency against the number of storage servers (two panels), for load-from-storage
and for k_peers. k_peers does not read from storage, so it is a flat line.

Each point is the median over seeds.

Usage (from the htsim directory):
  python3 scripts/plot_storage_scaling.py [experiments_dir]    default: ../experiments

Output: <experiments_dir>/figs/fig8_storage_scaling.{png,pdf,jpg}
        <experiments_dir>/csv/storage_scaling_summary.csv
"""
import csv
import os
import statistics
import sys
from collections import defaultdict

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

TEXT = "#191919"
TEXT_2 = "#666666"
GRID = "#e6e6e6"
C_STORAGE = "#257de0"   # same colours as the architecture diagram
C_KPEERS = "#f47230"

# (csv column, y-axis title, panel title, divide by, number format)
PANELS = [
    ("boot_p50_ms", "Median boot time (ms)",
     "Time for a new node to become ready", 1.0, "%.0f"),
    ("peak_p99_us", "Peak p99 user latency (ms)",
     "Worst user latency during the surge", 1000.0, "%.0f"),
]


def main():
    exp = sys.argv[1] if len(sys.argv) > 1 else os.path.join("..", "experiments")
    rows = list(csv.DictReader(open(os.path.join(exp, "csv", "storage_scaling_runs.csv"))))

    sto = defaultdict(lambda: defaultdict(list))   # column -> n storage servers -> values
    kp = defaultdict(list)                         # column -> values
    seeds = set()
    for r in rows:
        seeds.add(r["seed"])
        for col, *_ in PANELS + [("boot_p99_ms",), ("degradation_ms",), ("done",), ("stuck",)]:
            if r["scheme"] == "storage":
                sto[col][int(r["storage_nodes"])].append(float(r[col]))
            else:
                kp[col].append(float(r[col]))
    ns = sorted(sto["boot_p50_ms"])
    med = statistics.median

    # Summary table: one row per configuration, medians over seeds.
    cols = ["boot_p50_ms", "boot_p99_ms", "peak_p99_us", "degradation_ms", "done", "stuck"]
    with open(os.path.join(exp, "csv", "storage_scaling_summary.csv"), "w") as fh:
        fh.write("scheme,storage_nodes,seeds," + ",".join("median_" + c for c in cols) + "\n")
        for n in ns:
            fh.write("storage,%d,%d,%s\n" % (n, len(sto[cols[0]][n]),
                     ",".join("%.3f" % med(sto[c][n]) for c in cols)))
        fh.write("k_peers (k=16),any,%d,%s\n" % (len(kp[cols[0]]),
                 ",".join("%.3f" % med(kp[c]) for c in cols)))

    fig, axes = plt.subplots(1, 2, figsize=(9.2, 3.9))
    xs = list(range(len(ns)))                      # evenly spaced: 1, 2, 4, 8

    for ax, (col, ylabel, title, div, fmt) in zip(axes, PANELS):
        ys = [med(sto[col][n]) / div for n in ns]
        yk = med(kp[col]) / div
        top = max(ys + [yk])

        ax.plot([xs[0] - 0.25, xs[-1] + 0.25], [yk, yk], color=C_KPEERS, linewidth=2,
                zorder=3, solid_capstyle="round")
        ax.plot(xs, ys, color=C_STORAGE, linewidth=2, zorder=4, marker="o", markersize=8,
                markeredgecolor="white", markeredgewidth=1.5)

        # Value labels in text ink; put each on the side away from the other line.
        for x, y in zip(xs, ys):
            above = y >= yk
            ax.text(x, y + (0.045 if above else -0.045) * top, fmt % y, ha="center",
                    va="bottom" if above else "top", fontsize=8.5, color=TEXT, zorder=5)
        k_above = yk > ys[0]
        ax.text(xs[0] - 0.22, yk + (0.03 if k_above else -0.03) * top,
                "k_peers: " + fmt % yk, ha="left", va="bottom" if k_above else "top",
                fontsize=8.5, color=TEXT, zorder=5)

        ax.set_xticks(xs)
        ax.set_xticklabels([str(n) for n in ns])
        ax.set_xlim(xs[0] - 0.35, xs[-1] + 0.35)
        ax.set_ylim(0, top * 1.2)
        ax.set_xlabel("Number of storage servers", color=TEXT_2, fontsize=9)
        ax.set_ylabel(ylabel, color=TEXT_2, fontsize=9)
        ax.set_title(title, loc="left", color=TEXT, fontsize=10.5, pad=8)
        ax.tick_params(colors=TEXT_2, labelsize=8.5, length=0)
        ax.grid(axis="y", color=GRID, linewidth=0.8, zorder=0)
        ax.set_axisbelow(True)
        for side in ("top", "right", "left"):
            ax.spines[side].set_visible(False)
        ax.spines["bottom"].set_color("#bdbdbd")

    handles = [
        plt.Line2D([0], [0], color=C_STORAGE, lw=2, marker="o", markersize=7,
                   markeredgecolor="white", label="Load from storage (10 Gbps read per server)"),
        plt.Line2D([0], [0], color=C_KPEERS, lw=2,
                   label="k_peers (k=16): does not use storage"),
    ]
    fig.legend(handles=handles, loc="upper left", bbox_to_anchor=(0.06, 1.02), ncol=2,
               frameon=False, fontsize=9, labelcolor=TEXT, handlelength=2.6)
    fig.subplots_adjust(left=0.07, right=0.99, top=0.80, bottom=0.14, wspace=0.26)

    figdir = os.path.join(exp, "figs")
    os.makedirs(figdir, exist_ok=True)
    for ext in ("png", "pdf", "jpg"):
        fig.savefig(os.path.join(figdir, "fig8_storage_scaling." + ext), dpi=200,
                    bbox_inches="tight", pad_inches=0.15)
    print("wrote fig8_storage_scaling.{png,pdf,jpg} and storage_scaling_summary.csv")


if __name__ == "__main__":
    main()
