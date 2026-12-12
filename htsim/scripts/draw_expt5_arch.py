#!/usr/bin/env python3
"""
Draw the architecture of the GPU warm-up testbed (--expt=5): the leaf-spine
network, what is inside a GPU server and a storage server, the link speeds,
and the paths that user traffic and model weights take.

Usage (from the htsim directory):
  python3 scripts/draw_expt5_arch.py [output_dir]     default: ../experiments/figs

Output: <output_dir>/expt5_architecture.png and .pdf
"""
import os
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import FancyBboxPatch

TEXT = "#191919"
TEXT_2 = "#666666"
LINK = "#c9c9c9"       # physical links
BOX = "#f4f4f4"        # device fill
EDGE = "#9a9a9a"
RACK = "#fafafa"

# One colour per kind of traffic (dataviz reference palette, slots 1-3).
C_STORAGE = "#257de0"
C_CROSS = "#f47230"
C_NVLINK = "#00b894"
C_USER = "#4d4d4d"

TOP = 4.0          # top edge of every server box (where its link attaches)


def box(ax, x0, y0, x1, y1, label="", fill=BOX, edge=EDGE, size=8.5, weight="normal",
        lw=1.0, dashed=False, valign="center", z=2):
    ax.add_patch(FancyBboxPatch((x0, y0), x1 - x0, y1 - y0,
                                boxstyle="round,pad=0,rounding_size=0.06",
                                facecolor=fill, edgecolor=edge, linewidth=lw,
                                linestyle="--" if dashed else "-", zorder=z))
    if label:
        y = (y0 + y1) / 2 if valign == "center" else y1 - 0.16
        ax.text((x0 + x1) / 2, y, label, ha="center", va="center", color=TEXT,
                fontsize=size, fontweight=weight, zorder=z + 1)


def link(ax, a, b, lw=1.2):
    ax.plot([a[0], b[0]], [a[1], b[1]], color=LINK, linewidth=lw, zorder=1,
            solid_capstyle="round")


def path(ax, pts, colour, dashed=False, lw=2.4):
    """A traffic path through the given points, with an arrowhead at the end."""
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    ax.plot(xs[:-1] + [xs[-1]], ys, color=colour, linewidth=lw, zorder=4,
            linestyle=(0, (4, 2.5)) if dashed else "-",
            solid_capstyle="round", solid_joinstyle="round")
    ax.annotate("", xy=pts[-1], xytext=pts[-2], zorder=5,
                arrowprops=dict(arrowstyle="-|>", color=colour, lw=lw,
                                shrinkA=0, shrinkB=0, mutation_scale=13))


def gpu_server(ax, x0, title):
    """A GPU server, 1.5 wide: NIC on top (to the leaf), compute, NVLink port."""
    x1 = x0 + 1.5
    box(ax, x0, 1.75, x1, TOP, fill="#ffffff", lw=1.2)
    ax.text((x0 + x1) / 2, 3.83, "GPU server", ha="center", va="center", color=TEXT,
            fontsize=8.5, fontweight="bold", zorder=3)
    ax.text((x0 + x1) / 2, 3.58, title, ha="center", va="center", color=TEXT_2,
            fontsize=7.5, zorder=3)
    box(ax, x0 + 0.12, 2.98, x1 - 0.12, 3.38, "NIC  10 Gbps", size=7.5)
    box(ax, x0 + 0.12, 2.44, x1 - 0.12, 2.88, "compute  4 Gbps", size=7.5)
    box(ax, x0 + 0.12, 1.88, x1 - 0.12, 2.32, "NVLink port", size=7.5)
    return (x0 + x1) / 2


def main():
    outdir = sys.argv[1] if len(sys.argv) > 1 else os.path.join("..", "experiments", "figs")
    os.makedirs(outdir, exist_ok=True)

    fig, ax = plt.subplots(figsize=(13, 7.6))
    ax.set_xlim(0, 13)
    ax.set_ylim(-0.75, 7.25)
    ax.axis("off")

    # ---- positions -------------------------------------------------------
    cores = [3.2, 5.5, 7.8, 10.1]            # x centres of the 4 core switches
    leaf0, leaf7, leafS = 2.55, 7.35, 11.4   # x centres of the leaf switches
    CORE_Y0, CORE_Y1 = 6.15, 6.65
    LEAF_Y0, LEAF_Y1 = 4.55, 5.05

    # ---- rack outlines ---------------------------------------------------
    box(ax, 0.25, 0.75, 4.85, 4.3, fill=RACK, edge="#bdbdbd", dashed=True, z=0)
    box(ax, 5.35, 0.75, 9.35, 4.3, fill=RACK, edge="#bdbdbd", dashed=True, z=0)
    box(ax, 10.2, 0.75, 12.6, 4.3, fill=RACK, edge="#bdbdbd", dashed=True, z=0)
    ax.text(0.4, 0.92, "Rack 0   (8 GPU servers, 8 clients)", fontsize=8, color=TEXT_2)
    ax.text(5.5, 0.92, "Rack 7   (8 GPU servers, 8 clients)", fontsize=8, color=TEXT_2)
    ax.text(10.35, 0.92, "Storage rack   (4 servers)", fontsize=8, color=TEXT_2)
    ax.text(5.1, 4.8, "racks 1–6", fontsize=8, color=TEXT_2, ha="center", va="center")
    ax.text(5.1, 4.55, "· · ·", fontsize=11, color=TEXT_2, ha="center", va="center")

    # ---- physical links (drawn first, under everything) -------------------
    for lx in (leaf0, leaf7, leafS):
        for cx in cores:
            link(ax, (lx, LEAF_Y1), (cx, CORE_Y0))

    # ---- switches ---------------------------------------------------------
    for i, cx in enumerate(cores):
        box(ax, cx - 0.7, CORE_Y0, cx + 0.7, CORE_Y1, "core %d" % i, weight="bold", z=6)
    box(ax, leaf0 - 0.8, LEAF_Y0, leaf0 + 0.8, LEAF_Y1, "leaf 0", weight="bold", z=6)
    box(ax, leaf7 - 0.8, LEAF_Y0, leaf7 + 0.8, LEAF_Y1, "leaf 7", weight="bold", z=6)
    box(ax, leafS - 0.8, LEAF_Y0, leafS + 0.8, LEAF_Y1, "storage leaf", weight="bold", z=6)
    ax.text(0.95, 5.62, "40 Gbps\nevery leaf to every core", fontsize=8,
            color=TEXT_2, ha="center", va="center")

    # ---- rack 0: a warm server, a new server, clients ----------------------
    w0 = gpu_server(ax, 0.45, "warm (has weights)")
    n0 = gpu_server(ax, 2.1, "new (no weights yet)")
    box(ax, 3.8, 3.0, 4.7, TOP, "clients\n10 Gbps", fill="#ffffff", size=7.5, lw=1.2)
    for x in (w0, n0, 4.25):
        link(ax, (x, TOP), (leaf0, LEAF_Y0))

    # NVLink bus inside the rack
    ax.plot([w0, n0], [1.38, 1.38], color=LINK, linewidth=4, zorder=1, solid_capstyle="round")
    for x in (w0, n0):
        ax.plot([x, x], [1.38, 1.88], color=LINK, linewidth=4, zorder=1)
    ax.text((w0 + n0) / 2, 1.16, "NVLink  100 Gbps  (inside the rack only)",
            fontsize=7.5, color=TEXT_2, ha="center", va="center")

    # ---- rack 7: a new server, clients -------------------------------------
    n7 = gpu_server(ax, 5.6, "new (no weights yet)")
    box(ax, 7.75, 3.0, 9.1, TOP, "clients\n10 Gbps", fill="#ffffff", size=7.5, lw=1.2)
    c7 = 8.42
    for x in (n7, c7):
        link(ax, (x, TOP), (leaf7, LEAF_Y0))

    # ---- storage rack ------------------------------------------------------
    box(ax, 10.45, 2.3, 12.35, TOP, fill="#ffffff", lw=1.2)
    ax.text(11.4, 3.7, "storage server", ha="center", va="center", color=TEXT,
            fontsize=8.5, fontweight="bold", zorder=3)
    box(ax, 10.57, 2.98, 12.23, 3.38, "NIC  10 Gbps", size=7.5)
    box(ax, 10.57, 2.44, 12.23, 2.88, "disk read  4 Gbps", size=7.5)
    link(ax, (11.4, TOP), (leafS, LEAF_Y0))

    # ---- traffic paths -----------------------------------------------------
    d = 0.07   # sideways offset so paths sharing a link stay visible

    # (1) weights from storage
    path(ax, [(11.4, TOP), (leafS, LEAF_Y0), (leafS, LEAF_Y1), (cores[3], CORE_Y0),
              (leaf7 + d, LEAF_Y1), (leaf7 + d, LEAF_Y0), (n7 + 0.3, TOP)], C_STORAGE)
    # (2) weights from a peer in another rack
    path(ax, [(w0, TOP), (leaf0 - d, LEAF_Y0), (leaf0 - d, LEAF_Y1), (cores[0], CORE_Y0),
              (leaf7 - d, LEAF_Y1), (leaf7 - d, LEAF_Y0), (n7 - 0.3, TOP)], C_CROSS)
    # (3) weights from a peer in the same rack
    path(ax, [(w0, 1.88), (w0, 1.38), (n0, 1.38), (n0, 1.88)], C_NVLINK, lw=2.8)
    # user response: warm server -> client in another rack
    path(ax, [(w0 + 2 * d, TOP), (leaf0 + d, LEAF_Y0), (leaf0 + d, LEAF_Y1),
              (cores[1], CORE_Y0), (leaf7 + 3 * d, LEAF_Y1), (leaf7 + 3 * d, LEAF_Y0),
              (c7, TOP)], C_USER, dashed=True, lw=1.8)

    # ---- legend ------------------------------------------------------------
    handles = [
        Line2D([0], [0], color=C_STORAGE, lw=2.6,
               label="Weights from storage: disk → NIC → core → new server's NIC      "
                     "50 MB in 100 ms (40 ms if disk ≥ 10 Gbps)"),
        Line2D([0], [0], color=C_CROSS, lw=2.6,
               label="Weights from a peer in another rack: donor's NIC → core → new server's NIC      "
                     "50 MB in 40 ms"),
        Line2D([0], [0], color=C_NVLINK, lw=2.6,
               label="Weights from a peer in the same rack: NVLink, no NIC, no switch      "
                     "50 MB in 4 ms"),
        Line2D([0], [0], color=C_USER, lw=1.8, linestyle=(0, (4, 2.5)),
               label="User response: compute (4 Gbps, the bottleneck) → NIC → core → client"),
    ]
    ax.legend(handles=handles, loc="lower left", bbox_to_anchor=(0.01, -0.02),
              frameon=False, fontsize=8.5, labelcolor=TEXT, handlelength=3.2,
              labelspacing=0.55)
    ax.text(0.25, 7.05, "Experiment 5: GPU warm-up testbed", fontsize=13,
            color=TEXT, fontweight="bold", va="center")
    for ext in ("png", "pdf"):
        fig.savefig(os.path.join(outdir, "expt5_architecture." + ext), dpi=200,
                    bbox_inches="tight", pad_inches=0.15)
    print("wrote expt5_architecture.png and .pdf to %s" % outdir)


if __name__ == "__main__":
    main()
