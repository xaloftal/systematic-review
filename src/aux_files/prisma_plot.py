"""Generates a publication-ready PRISMA Flow Diagram matching the reference layout."""

from __future__ import annotations

from pathlib import Path
import textwrap
from typing import Dict, List, Union

import matplotlib
import matplotlib.patches as mpatches
import matplotlib.pyplot as plt

from .models import PrismaStats


def _draw_box(
    ax: matplotlib.axes.Axes,
    x: float,
    y: float,
    w: float,
    h: float,
    text: str,
    *,
    fontsize: float = 10.5,
    facecolor: str = "#FFFFFF",
    edgecolor: str = "#111111",
    rounded: bool = False,
    rotation: float = 0.0,
    fontweight: str = "normal",
) -> None:
    """Draws a crisp rectangular or rounded box with centered text."""
    if rounded:
        patch = mpatches.FancyBboxPatch(
            (x, y),
            w,
            h,
            boxstyle="round,pad=0.0,rounding_size=0.12",
            facecolor=facecolor,
            edgecolor=edgecolor,
            linewidth=1.3,
        )
    else:
        patch = mpatches.Rectangle(
            (x, y),
            w,
            h,
            facecolor=facecolor,
            edgecolor=edgecolor,
            linewidth=1.3,
        )
    ax.add_patch(patch)
    ax.text(
        x + w / 2.0,
        y + h / 2.0,
        text,
        ha="center",
        va="center",
        fontsize=fontsize,
        fontweight=fontweight,
        rotation=rotation,
        color="#000000",
        linespacing=1.45,
        family="sans-serif",
    )


def _draw_arrow(
    ax: matplotlib.axes.Axes,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
) -> None:
    """Draws a crisp black directional arrow between two points."""
    ax.annotate(
        "",
        xy=(x1, y1),
        xytext=(x0, y0),
        arrowprops=dict(
            arrowstyle="-|>,head_length=0.55,head_width=0.32",
            color="#111111",
            lw=1.2,
            shrinkA=0,
            shrinkB=0,
        ),
    )


def _format_reasons_block(
    header: str,
    reasons: Dict[str, int],
    include_counts: bool = True,
    wrap_width: int = 33,
) -> str:
    """Formats exclusion header and wrapped reason lines inside right-hand PRISMA boxes."""
    lines: List[str] = [header]
    if not reasons:
        lines.append("None")
        return "\n".join(lines)
    for label, count in reasons.items():
        raw_line = f"{label} (n = {count})" if include_counts else str(label)
        wrapped = textwrap.fill(raw_line, width=wrap_width, subsequent_indent="  ")
        lines.append(wrapped)
    return "\n".join(lines)


def generate_prisma_diagram(
    stats: PrismaStats,
    output_path: Union[str, Path],
    *,
    show_reason_counts: bool = True,
    dpi: int = 300,
) -> Path:
    """Renders and saves the PRISMA flow diagram matching the 4-phase reference figure.

    Layout:
    - Left vertical blue rounded phase labels: Identification, Screening, Eligibility, Included
    - Center flow column: Source counts -> Records -> Records screened -> Full-text assessed -> Included
    - Right exclusion column: Duplicates recorded, Records excluded (reasons), Full-text excluded (reasons)
    """
    out_path = Path(output_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    if stats.source_counts:
        id_lines = [f"{src} = {cnt}" for src, cnt in stats.source_counts.items()]
    else:
        id_lines = ["No sources queried"]

    id_h = max(2.05, 0.30 * len(id_lines) + 0.35)
    top_y = max(10.5, 8.20 + id_h + 0.30)

    fig, ax = plt.subplots(figsize=(9.5, top_y * 0.93), dpi=dpi)
    ax.set_xlim(0, 10)
    ax.set_ylim(0, top_y)
    ax.axis("off")
    fig.patch.set_facecolor("#FFFFFF")

    phase_blue = "#CBE7F9"

    # Outer frame similar to publication figure border
    border = mpatches.Rectangle((0.05, 0.05), 9.9, top_y - 0.10, fill=False, edgecolor="#111111", linewidth=1.4)
    ax.add_patch(border)

    # ------------------------------------------------------------------
    # Left Vertical Phase Banners
    # ------------------------------------------------------------------
    _draw_box(
        ax, 0.22, 8.15, 0.56, id_h + 0.05, "Identification",
        facecolor=phase_blue, rounded=True, rotation=90, fontweight="bold", fontsize=11,
    )
    _draw_box(
        ax, 0.22, 5.10, 0.56, 2.65, "Screening",
        facecolor=phase_blue, rounded=True, rotation=90, fontweight="bold", fontsize=11,
    )
    _draw_box(
        ax, 0.22, 2.55, 0.56, 2.15, "Eligibility",
        facecolor=phase_blue, rounded=True, rotation=90, fontweight="bold", fontsize=11,
    )
    _draw_box(
        ax, 0.22, 0.30, 0.56, 1.85, "Included",
        facecolor=phase_blue, rounded=True, rotation=90, fontweight="bold", fontsize=11,
    )

    # ------------------------------------------------------------------
    # 1. Identification Box (Top Center)
    # ------------------------------------------------------------------
    _draw_box(ax, 1.75, 8.20, 4.15, id_h, "\n".join(id_lines), fontsize=10.2)

    # ------------------------------------------------------------------
    # 2. Screening Row 1: Records (n = X) -> Duplicates recorded (n = Y)
    # ------------------------------------------------------------------
    cx1, cw1 = 1.70, 4.20
    _draw_box(
        ax, cx1, 6.70, cw1, 0.98,
        f"Records\n(n = {stats.total_identified})",
        fontsize=10.5,
    )
    _draw_box(
        ax, 6.65, 6.70, 3.05, 0.98,
        f"Duplicates recorded\n(n = {stats.duplicates_removed})",
        fontsize=10.5,
    )

    # Arrow: Identification -> Records
    _draw_arrow(ax, 3.80, 8.20, 3.80, 7.68)
    # Arrow: Records -> Duplicates recorded
    _draw_arrow(ax, cx1 + cw1, 7.19, 6.65, 7.19)

    # ------------------------------------------------------------------
    # 3. Screening Row 2: Records screened -> Records excluded
    # ------------------------------------------------------------------
    _draw_box(
        ax, 2.20, 5.30, 3.20, 0.98,
        f"Records screened\n(n = {stats.records_screened})",
        fontsize=10.5,
    )
    scr_excl_text = _format_reasons_block(
        f"Records excluded (n = {stats.screening_excluded_total}):",
        stats.screening_excluded_reasons,
        include_counts=show_reason_counts,
        wrap_width=36,
    )
    scr_lines = scr_excl_text.count("\n") + 1
    scr_h = max(1.42, 0.25 * scr_lines + 0.24)
    scr_y = 5.79 - scr_h / 2.0
    _draw_box(ax, 6.20, scr_y, 3.58, scr_h, scr_excl_text, fontsize=9.2)

    # Arrow: Records -> Records screened
    _draw_arrow(ax, 3.80, 6.70, 3.80, 6.28)
    # Arrow: Records screened -> Records excluded
    _draw_arrow(ax, 5.40, 5.79, 6.20, 5.79)

    # ------------------------------------------------------------------
    # 4. Eligibility Row: Full-text assessed -> Full-text excluded
    # ------------------------------------------------------------------
    _draw_box(
        ax, 2.20, 2.78, 3.20, 1.32,
        f"Full-text articles assessed\nfor eligibility\n(n = {stats.fulltext_assessed})",
        fontsize=10.5,
    )
    elig_excl_text = _format_reasons_block(
        f"Full-text articles excluded\n(n = {stats.eligibility_excluded_total}):",
        stats.eligibility_excluded_reasons,
        include_counts=show_reason_counts,
        wrap_width=36,
    )
    elig_lines = elig_excl_text.count("\n") + 1
    elig_h = max(1.75, 0.245 * elig_lines + 0.26)
    elig_y = 3.44 - elig_h / 2.0
    _draw_box(ax, 6.20, elig_y, 3.58, elig_h, elig_excl_text, fontsize=9.1)

    # Arrow: Records screened -> Full-text assessed
    _draw_arrow(ax, 3.80, 5.30, 3.80, 4.10)
    # Arrow: Full-text assessed -> Full-text excluded
    _draw_arrow(ax, 5.40, 3.44, 6.20, 3.44)

    # ------------------------------------------------------------------
    # 5. Included Row: Studies included in synthesis
    # ------------------------------------------------------------------
    _draw_box(
        ax, 2.25, 0.45, 3.10, 1.32,
        f"Studies included in\nsynthesis\n(n = {stats.studies_included})",
        fontsize=10.5,
    )

    # Arrow: Full-text assessed -> Studies included
    _draw_arrow(ax, 3.80, 2.78, 3.80, 1.77)

    plt.subplots_adjust(left=0.01, right=0.99, top=0.99, bottom=0.01)
    fig.savefig(out_path, dpi=dpi, bbox_inches="tight", pad_inches=0.05)
    plt.close(fig)
    return out_path
