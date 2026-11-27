"""Charts Amy can put in a document, drawn server-side as PNG (so they look the same in the
editor, in exports and in Word).

The colors are a validated colorblind-safe categorical order, used in that order and never
cycled: past eight series the chart is refused with advice, and pies fold their smallest
slices into "Other".
"""

import io
import math

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.ticker import FuncFormatter  # noqa: E402

KINDS = ("bar", "horizontal_bar", "stacked_bar", "line", "area", "pie", "scatter")
PALETTE = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948"]
SURFACE = "#ffffff"
INK = "#1d1b20"
MUTED = "#5f5b66"
GRID = "#e6e4e9"
MAX_POINTS = 500


class ChartError(ValueError):
    """A chart that can't be drawn as asked; the message says how to fix it."""


def _number(v) -> float:
    if isinstance(v, bool):
        raise ChartError("Values must be numbers.")
    if isinstance(v, int | float):
        return float(v)
    try:
        return float(str(v).replace(",", "").replace("%", "").strip())
    except ValueError as exc:
        raise ChartError(f'"{v}" isn\'t a number; give values as numbers.') from exc


def _clean(labels: list, series: list) -> tuple[list[str], list[tuple[str, list[float]]]]:
    if not isinstance(series, list) or not series:
        raise ChartError('Give at least one series: [{"name": "Sales", "values": [1, 2, 3]}].')
    out = []
    for i, s in enumerate(series):
        if not isinstance(s, dict) or not isinstance(s.get("values"), list):
            raise ChartError('Each series needs "values": a list of numbers.')
        out.append((str(s.get("name") or f"Series {i + 1}"), [_number(v) for v in s["values"]]))
    labels = [str(x) for x in (labels or [])]
    n = max(len(v) for _, v in out)
    if n == 0:
        raise ChartError("The series have no values.")
    if n > MAX_POINTS:
        raise ChartError(f"That's {n} points; summarize to at most {MAX_POINTS}.")
    if labels and len(labels) != n:
        raise ChartError(
            f"There are {len(labels)} labels but {n} values; give one label per value."
        )
    if any(len(v) != n for _, v in out):
        raise ChartError("Every series needs the same number of values as there are labels.")
    return labels or [str(i + 1) for i in range(n)], out


def _fmt(v: float, _pos=None) -> str:
    a = abs(v)
    if a >= 1e9:
        return f"{v / 1e9:.3g}B"
    if a >= 1e6:
        return f"{v / 1e6:.3g}M"
    if a >= 1e4:
        return f"{v / 1e3:.3g}k"
    return f"{v:,.6g}"


def render(
    kind: str,
    labels: list,
    series: list,
    title: str = "",
    x_label: str = "",
    y_label: str = "",
    width: float = 8,
    height: float = 4.5,
) -> bytes:
    """A chart as PNG bytes. Raises ChartError with advice for what can't be drawn."""
    if kind not in KINDS:
        raise ChartError(f'Unknown chart type "{kind}". Use one of: {", ".join(KINDS)}.')
    labels, data = _clean(labels, series)
    if kind == "pie":
        if len(data) > 1:
            raise ChartError("A pie shows one series; use a bar chart to compare several.")
        if any(v < 0 for v in data[0][1]):
            raise ChartError("A pie can't show negative values; use a bar chart.")
    elif len(data) > len(PALETTE):
        raise ChartError(
            f"That's {len(data)} series; a chart stays readable with at most {len(PALETTE)}. "
            "Combine the smallest into one, or make several charts."
        )

    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 10})
    fig, ax = plt.subplots(figsize=(width, height), dpi=150)
    fig.patch.set_facecolor(SURFACE)
    ax.set_facecolor(SURFACE)
    try:
        if kind == "pie":
            _pie(ax, labels, data[0][1])
        else:
            _axes(ax, kind, labels, data, x_label, y_label)
        if title:
            ax.set_title(title, color=INK, fontsize=13, fontweight="bold", pad=12,
                         loc="center" if kind == "pie" else "left")  # fmt: skip
        fig.tight_layout()
        out = io.BytesIO()
        fig.savefig(out, format="png", facecolor=SURFACE)
        return out.getvalue()
    finally:
        plt.close(fig)


def _axes(ax, kind, labels, data, x_label, y_label) -> None:
    n = len(labels)
    xs = list(range(n))
    horizontal = kind == "horizontal_bar"
    if kind in ("bar", "horizontal_bar"):
        group = 0.8
        w = group / len(data)
        for i, (name, values) in enumerate(data):
            pos = [x - group / 2 + w * (i + 0.5) for x in xs]
            draw = ax.barh if horizontal else ax.bar
            draw(pos, values, w * 0.92, label=name, color=PALETTE[i], linewidth=0)
    elif kind == "stacked_bar":
        base = [0.0] * n
        for i, (name, values) in enumerate(data):
            ax.bar(xs, values, 0.65, bottom=base, label=name, color=PALETTE[i],
                   edgecolor=SURFACE, linewidth=1.5)  # fmt: skip
            base = [b + v for b, v in zip(base, values, strict=True)]
    elif kind in ("line", "area"):
        for i, (name, values) in enumerate(data):
            ax.plot(xs, values, color=PALETTE[i], linewidth=2, label=name,
                    marker="o" if n <= 24 else None, markersize=4)  # fmt: skip
            if kind == "area":
                ax.fill_between(xs, values, color=PALETTE[i], alpha=0.15, linewidth=0)
    elif kind == "scatter":
        for i, (name, values) in enumerate(data):
            ax.scatter(xs, values, s=36, color=PALETTE[i], label=name, edgecolors=SURFACE,
                       linewidths=1)  # fmt: skip

    # Category labels on the category axis; thin them out when they'd collide.
    step = max(1, math.ceil(n / 16))
    ticks = xs[::step]
    names = [labels[t] for t in ticks]
    if horizontal:
        ax.set_yticks(ticks, names)
        ax.invert_yaxis()
        ax.xaxis.set_major_formatter(FuncFormatter(_fmt))
    else:
        rotate = max((len(s) for s in names), default=0) * len(names) > 90
        ax.set_xticks(
            ticks, names, rotation=30 if rotate else 0, ha="right" if rotate else "center"
        )
        ax.yaxis.set_major_formatter(FuncFormatter(_fmt))

    value_axis = "x" if horizontal else "y"
    ax.grid(axis=value_axis, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for side in ("top", "right", "left" if not horizontal else "bottom"):
        ax.spines[side].set_visible(False)
    for side in ("bottom", "left"):
        ax.spines[side].set_color(GRID)
    ax.tick_params(colors=MUTED, length=0)
    if x_label:
        ax.set_xlabel(x_label, color=MUTED)
    if y_label:
        ax.set_ylabel(y_label, color=MUTED)
    if kind not in ("line", "area", "scatter") or min(v for _, vs in data for v in vs) >= 0:
        if horizontal:
            ax.set_xlim(left=min(0, ax.get_xlim()[0]))
        else:
            ax.set_ylim(bottom=min(0, ax.get_ylim()[0]))
    if len(data) > 1:
        below = -0.08 if horizontal else -0.12
        ax.legend(frameon=False, loc="upper left", bbox_to_anchor=(0, below),
                  ncol=min(len(data), 4), labelcolor=INK)  # fmt: skip


def _pie(ax, labels, values) -> None:
    pairs = sorted(zip(labels, values, strict=True), key=lambda p: -p[1])
    if len(pairs) > len(PALETTE):
        keep = pairs[: len(PALETTE) - 1]
        pairs = [*keep, ("Other", sum(v for _, v in pairs[len(PALETTE) - 1 :]))]
    total = sum(v for _, v in pairs) or 1
    wedges, _ = ax.pie(
        [v for _, v in pairs],
        colors=PALETTE[: len(pairs)],
        startangle=90,
        counterclock=False,
        wedgeprops={"edgecolor": SURFACE, "linewidth": 2, "width": 0.45},
    )
    ax.legend(
        wedges,
        [f"{name}  {v / total:.0%}" for name, v in pairs],
        frameon=False,
        loc="center left",
        bbox_to_anchor=(1, 0.5),
        labelcolor=INK,
    )
    ax.set_aspect("equal")
