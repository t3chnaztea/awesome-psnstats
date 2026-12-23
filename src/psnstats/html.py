"""Self-contained HTML report and shareable SVG card.

Like :mod:`report`, everything here is a pure string builder: no printing, no
file I/O, no network. That keeps the output golden-file testable and lets the
CLI decide where bytes land.

The report is a single HTML file with inline SVG charts and no external
requests, so it opens from disk and survives being emailed around.

Design constraints (see README "The report and the share card"):

* **Dark surface only.** The palette is stepped for ``#101319`` and validated
  against it; an automatic light flip would ship unvalidated colors.
* **Charts are single-hue unless the series *are* the subject.** Game titles are
  nominal, so a value-ramp across bars would double-encode length as hue.
* **Every chart has a table twin.** Tooltips enhance, they never gate a value.
"""

from __future__ import annotations

import datetime as _dt
from html import escape as _esc

__all__ = ["render_html_report", "render_share_card_svg"]

# --- palette -----------------------------------------------------------------
# Dark steps validated against surface #101319 with the dataviz six-checks
# (all-pairs): lightness band, chroma floor, CVD separation (worst 9.4 deutan),
# normal-vision floor (worst 20.9), contrast >= 3:1. Do not re-step by eye.
SURFACE = "#101319"
PLANE = "#0a0c11"
CARD = "#171b24"
INK = "#ffffff"
INK_2 = "#c3c2b7"
MUTED = "#898781"
GRID = "#232833"
AXIS = "#2f3542"
BORDER = "rgba(255,255,255,0.10)"

BLUE = "#3987e5"  # categorical slot 1 / the default single hue
ORANGE = "#d95926"  # slot 2
AQUA = "#199e70"  # slot 3
DIM = "#5a6070"  # de-emphasis (never a series)

# Ordinal ramp for completion buckets: on dark, more-is-lighter, and the darkest
# step stays above the 2:1 ordinal floor (#184f95 is the documented limit).
ORDINAL = ["#1c5cab", "#2a78d6", "#5598e7", "#86b6ef"]

FONT = "system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif"

TRAIT_LABELS = [
    ("snackable_bias", "Snackable"),
    ("marathon_bias", "Marathon"),
    ("completionist_bias", "Completionist"),
    ("friction_tolerance", "Friction tolerance"),
    ("variety_bias", "Variety"),
]

# The card gives each trait a fifth of the width, so the long label is shortened
# there rather than truncated with an ellipsis.
CARD_TRAIT_LABELS = {"friction_tolerance": "Friction"}

ACTIVE_DAYS = 90  # matches the analysis half-life; "still in rotation"


# --- small helpers -----------------------------------------------------------


def _num(value: float, places: int = 0) -> str:
    """Thousands-separated fixed-point."""
    return f"{value:,.{places}f}"


def _hours(value: float) -> str:
    return f"{value:,.0f}h" if value >= 10 else f"{value:.1f}h"


def _pct(value: float, places: int = 0) -> str:
    return f"{value:.{places}f}%"


def _truncate(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _parse_dt(value):
    if not value:
        return None
    try:
        return _dt.datetime.fromisoformat(str(value))
    except ValueError:
        return None


def _linear(d0: float, d1: float, r0: float, r1: float):
    span = (d1 - d0) or 1.0
    return lambda v: r0 + (v - d0) / span * (r1 - r0)


def _log(d0: float, d1: float, r0: float, r1: float):
    import math

    lo, hi = math.log10(max(d0, 1e-6)), math.log10(max(d1, 1e-6))
    span = (hi - lo) or 1.0
    return lambda v: r0 + (math.log10(max(v, d0, 1e-6)) - lo) / span * (r1 - r0)


def _nice_ticks(lo: float, hi: float, count: int = 5) -> list[float]:
    """Round tick values covering [lo, hi] at a 1/2/5 x 10^n step."""
    import math

    if hi <= lo:
        return [lo]
    raw = (hi - lo) / max(count, 1)
    mag = 10 ** math.floor(math.log10(raw))
    for mult in (1, 2, 2.5, 5, 10):
        if raw <= mag * mult:
            step = mag * mult
            break
    else:  # pragma: no cover - the 10x branch always matches
        step = mag * 10
    start = math.ceil(lo / step) * step
    ticks, value = [], start
    while value <= hi + step * 1e-9:
        ticks.append(round(value, 10))
        value += step
    return ticks


def _log_ticks(lo: float, hi: float) -> list[float]:
    """Decade ticks (1, 10, 100 ...) that fall inside the domain."""
    import math

    ticks = []
    exp = math.floor(math.log10(max(lo, 1e-6)))
    while 10**exp <= hi * 1.0001:
        if 10**exp >= lo * 0.9999:
            ticks.append(10**exp)
        exp += 1
    return ticks or [lo, hi]


def _tip(text: str) -> str:
    """A hover tooltip: JS-driven for styling, <title> so it degrades."""
    safe = _esc(text, quote=True)
    return f' data-tip="{safe}" tabindex="0"><title>{_esc(text)}</title'


def _table(headers: list[str], rows: list[list[str]], caption: str) -> str:
    head = "".join(f"<th scope=col>{_esc(h)}</th>" for h in headers)
    body = "".join(
        "<tr>" + "".join(f"<td>{_esc(str(cell))}</td>" for cell in row) + "</tr>" for row in rows
    )
    return (
        f"<details class=tv><summary>Table view</summary>"
        f"<table><caption>{_esc(caption)}</caption>"
        f"<thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></details>"
    )


def _svg(width: int, height: int, body: str, label: str) -> str:
    return (
        f'<svg viewBox="0 0 {width} {height}" width="100%" height="auto" '
        f'role="img" aria-label="{_esc(label, quote=True)}" '
        f'preserveAspectRatio="xMidYMid meet" font-family="{FONT}">{body}</svg>'
    )


def _section(anchor: str, title: str, standfirst: str, chart: str, table: str) -> str:
    return (
        f'<section class=card id="{_esc(anchor, quote=True)}">'
        f"<h2>{_esc(title)}</h2><p class=sf>{standfirst}</p>"
        f"<figure>{chart}</figure>{table}</section>"
    )


# --- charts ------------------------------------------------------------------


def _chart_top_games(games: list[dict], top: int) -> tuple[str, str]:
    rows = sorted(games, key=lambda g: g["playtime_hours"], reverse=True)[:top]
    if not rows:
        return "", ""

    gutter, right, pad_t = 232, 66, 12
    band, bar_h = 30, 22
    plot_w = 980 - gutter - right
    height = pad_t + band * len(rows) + 48
    x = _linear(0, max(r["playtime_hours"] for r in rows), 0, plot_w)

    parts = [f'<rect width="980" height="{height}" fill="none"/>']
    for value in _nice_ticks(0, max(r["playtime_hours"] for r in rows), 4):
        gx = gutter + x(value)
        parts.append(
            f'<line x1="{gx:.1f}" y1="{pad_t}" x2="{gx:.1f}" y2="{pad_t + band * len(rows)}" '
            f'stroke="{GRID}" stroke-width="1"/>'
            f'<text x="{gx:.1f}" y="{height - 26}" fill="{MUTED}" font-size="12" '
            f'text-anchor="middle" style="font-variant-numeric:tabular-nums">{_num(value)}</text>'
        )

    for i, g in enumerate(rows):
        y = pad_t + i * band + (band - bar_h) / 2
        w = max(x(g["playtime_hours"]), 2)
        tip = (
            f'{g["title"]} · {g["system"]} · {_hours(g["playtime_hours"])} '
            f'over {g["play_count"]} sessions'
        )
        parts.append(
            f'<g class="mark"{_tip(tip)}>'
            f'<rect x="{gutter}" y="{y:.1f}" width="{w:.1f}" height="{bar_h}" fill="{BLUE}" '
            f'rx="4"/><rect x="{gutter}" y="{y:.1f}" width="4" height="{bar_h}" fill="{BLUE}"/>'
            f'<text x="{gutter - 10}" y="{y + bar_h / 2 + 4:.1f}" fill="{INK_2}" font-size="13" '
            f'text-anchor="end">{_esc(_truncate(g["title"], 30))}</text>'
            f'<text x="{gutter + w + 8:.1f}" y="{y + bar_h / 2 + 4:.1f}" fill="{INK}" '
            f'font-size="13" font-weight="600">{_hours(g["playtime_hours"])}</text></g>'
        )

    parts.append(
        f'<line x1="{gutter}" y1="{pad_t}" x2="{gutter}" y2="{pad_t + band * len(rows)}" '
        f'stroke="{AXIS}" stroke-width="1"/>'
        f'<text x="{gutter + plot_w / 2:.1f}" y="{height - 1}" fill="{MUTED}" font-size="11" '
        f'text-anchor="middle">hours played</text>'
    )
    chart = _svg(980, height, "".join(parts), f"Top {len(rows)} titles by hours played")
    table = _table(
        ["#", "Title", "System", "Hours", "Sessions", "Last played"],
        [
            [
                i,
                g["title"],
                g["system"],
                f'{g["playtime_hours"]:.1f}',
                g["play_count"],
                str(g.get("last_played") or "")[:10] or "-",
            ]
            for i, g in enumerate(rows, 1)
        ],
        "Top titles by hours played",
    )
    return chart, table


def _chart_concentration(games: list[dict]) -> tuple[str, str, dict]:
    ordered = sorted(games, key=lambda g: g["playtime_hours"], reverse=True)
    total = sum(g["playtime_hours"] for g in ordered) or 1.0
    cumulative, running = [], 0.0
    for g in ordered:
        running += g["playtime_hours"]
        cumulative.append(running / total * 100)

    n = len(ordered)
    left, right, top_pad, bottom = 54, 24, 16, 54
    width, height = 980, 310
    plot_w, plot_h = width - left - right, height - top_pad - bottom
    x = _linear(1, n, left, left + plot_w)
    y = _linear(0, 100, top_pad + plot_h, top_pad)

    parts = []
    for value in (0, 25, 50, 75, 100):
        gy = y(value)
        parts.append(
            f'<line x1="{left}" y1="{gy:.1f}" x2="{left + plot_w}" y2="{gy:.1f}" '
            f'stroke="{GRID}" stroke-width="1"/>'
            f'<text x="{left - 10}" y="{gy + 4:.1f}" fill="{MUTED}" font-size="12" '
            f'text-anchor="end" style="font-variant-numeric:tabular-nums">{value}%</text>'
        )

    pts = " ".join(f"{x(i + 1):.1f},{y(v):.1f}" for i, v in enumerate(cumulative))
    parts.append(
        f'<polygon points="{left},{y(0):.1f} {pts} {x(n):.1f},{y(0):.1f}" fill="{BLUE}" '
        f'fill-opacity="0.10"/>'
        f'<polyline points="{pts}" fill="none" stroke="{BLUE}" stroke-width="2" '
        f'stroke-linejoin="round" stroke-linecap="round"/>'
    )

    # Annotations sit on the baseline, not beside the curve: the line climbs
    # steeply through the first ranks, so a label pinned to the marker lands on
    # top of it.
    marks = {}
    for rank in (10, 25):
        if rank <= n:
            share = cumulative[rank - 1]
            marks[rank] = share
            mx, my = x(rank), y(share)
            parts.append(
                f'<line x1="{mx:.1f}" y1="{my:.1f}" x2="{mx:.1f}" y2="{y(0):.1f}" '
                f'stroke="{AXIS}" stroke-width="1"/>'
                f'<circle class="mark" cx="{mx:.1f}" cy="{my:.1f}" r="5" fill="{BLUE}" '
                f'stroke="{SURFACE}" stroke-width="2"'
                f'{_tip(f"Top {rank} titles = {share:.0f}% of all playtime")}></circle>'
                f'<text x="{mx + 9:.1f}" y="{y(0) - 24:.1f}" fill="{INK}" font-size="13" '
                f'font-weight="600">{share:.0f}%</text>'
                f'<text x="{mx + 9:.1f}" y="{y(0) - 9:.1f}" fill="{MUTED}" font-size="11">'
                f"top {rank}</text>"
            )

    for value in _nice_ticks(1, n, 5):
        if 1 <= value <= n:
            parts.append(
                f'<text x="{x(value):.1f}" y="{height - 26}" fill="{MUTED}" font-size="12" '
                f'text-anchor="middle" style="font-variant-numeric:tabular-nums">'
                f"{_num(value)}</text>"
            )
    parts.append(
        f'<line x1="{left}" y1="{y(0):.1f}" x2="{left + plot_w}" y2="{y(0):.1f}" '
        f'stroke="{AXIS}" stroke-width="1"/>'
        f'<text x="{left + plot_w / 2:.1f}" y="{height - 7}" fill="{MUTED}" font-size="11" '
        f'text-anchor="middle">titles, ranked by hours</text>'
    )

    chart = _svg(width, height, "".join(parts), "Cumulative share of playtime by title rank")
    step = max(1, n // 12)
    table = _table(
        ["Rank", "Title", "Hours", "Cumulative share"],
        [
            [i + 1, ordered[i]["title"], f'{ordered[i]["playtime_hours"]:.1f}', f"{cumulative[i]:.1f}%"]
            for i in range(0, n, step)
        ],
        "Cumulative share of playtime",
    )
    return chart, table, marks


def _chart_sessions(games: list[dict]) -> tuple[str, str]:
    rows = [g for g in games if g["hours_per_session"] > 0]
    if not rows:
        return "", ""

    left, right, top_pad, bottom = 54, 120, 18, 44
    width, height = 980, 340
    plot_w, plot_h = width - left - right, height - top_pad - bottom
    hx = [g["hours_per_session"] for g in rows]
    hy = [g["playtime_hours"] for g in rows]
    x = _linear(0, max(hx) * 1.08, left, left + plot_w)
    y = _log(max(min(hy), 0.5), max(hy) * 1.25, top_pad + plot_h, top_pad)

    parts = []
    for value in _log_ticks(max(min(hy), 0.5), max(hy) * 1.25):
        gy = y(value)
        parts.append(
            f'<line x1="{left}" y1="{gy:.1f}" x2="{left + plot_w}" y2="{gy:.1f}" '
            f'stroke="{GRID}" stroke-width="1"/>'
            f'<text x="{left - 10}" y="{gy + 4:.1f}" fill="{MUTED}" font-size="12" '
            f'text-anchor="end" style="font-variant-numeric:tabular-nums">{_num(value)}h</text>'
        )
    for value in _nice_ticks(0, max(hx) * 1.08, 5):
        parts.append(
            f'<text x="{x(value):.1f}" y="{height - 22}" fill="{MUTED}" font-size="12" '
            f'text-anchor="middle" style="font-variant-numeric:tabular-nums">'
            f"{value:.1f}</text>"
        )

    colors = {"PS5": BLUE, "PS4": ORANGE}
    for g in sorted(rows, key=lambda g: g["playtime_hours"]):
        fill = colors.get(g["system"], AQUA)
        tip = (
            f'{g["title"]} · {_hours(g["playtime_hours"])} across {g["play_count"]} '
            f'sessions · {g["hours_per_session"]:.2f}h per session'
        )
        parts.append(
            f'<circle class="mark" cx="{x(g["hours_per_session"]):.1f}" '
            f'cy="{y(g["playtime_hours"]):.1f}" r="5" fill="{fill}" fill-opacity="0.85" '
            f'stroke="{SURFACE}" stroke-width="2"{_tip(tip)}></circle>'
        )

    for i, (system, color) in enumerate(colors.items()):
        ly = top_pad + 6 + i * 22
        parts.append(
            f'<circle cx="{left + plot_w + 26}" cy="{ly}" r="5" fill="{color}"/>'
            f'<text x="{left + plot_w + 38}" y="{ly + 4}" fill="{INK_2}" font-size="13">'
            f"{_esc(system)}</text>"
        )

    parts.append(
        f'<line x1="{left}" y1="{top_pad + plot_h}" x2="{left + plot_w}" '
        f'y2="{top_pad + plot_h}" stroke="{AXIS}" stroke-width="1"/>'
        f'<text x="{left + plot_w / 2:.1f}" y="{height - 4}" fill="{MUTED}" font-size="11" '
        f'text-anchor="middle">hours per session</text>'
    )
    chart = _svg(width, height, "".join(parts), "Hours per session against total hours, by system")
    ranked = sorted(rows, key=lambda g: g["hours_per_session"], reverse=True)
    table = _table(
        ["Title", "System", "Hours/session", "Sessions", "Total hours"],
        [
            [g["title"], g["system"], f'{g["hours_per_session"]:.2f}', g["play_count"],
             f'{g["playtime_hours"]:.1f}']
            for g in ranked[:15]
        ],
        f"Longest average sessions (top 15 of {len(ranked)})",
    )
    return chart, table


def _chart_recency(games: list[dict]) -> tuple[str, str]:
    rows = [g for g in games if _parse_dt(g.get("last_played"))]
    if not rows:
        return "", ""

    dates = [_parse_dt(g["last_played"]) for g in rows]
    lo, hi = min(dates), max(dates)
    left, right, top_pad, bottom = 54, 130, 18, 44
    width, height = 980, 320
    plot_w, plot_h = width - left - right, height - top_pad - bottom
    x = _linear(lo.toordinal(), hi.toordinal(), left, left + plot_w)
    y = _linear(0, 100, top_pad + plot_h, top_pad)

    parts = []
    for value in (0, 25, 50, 75, 100):
        gy = y(value)
        parts.append(
            f'<line x1="{left}" y1="{gy:.1f}" x2="{left + plot_w}" y2="{gy:.1f}" '
            f'stroke="{GRID}" stroke-width="1"/>'
            f'<text x="{left - 10}" y="{gy + 4:.1f}" fill="{MUTED}" font-size="12" '
            f'text-anchor="end" style="font-variant-numeric:tabular-nums">{value}</text>'
        )
    for year in range(lo.year, hi.year + 1):
        jan = _dt.datetime(year, 1, 1)
        if lo <= jan <= hi:
            gx = x(jan.toordinal())
            parts.append(
                f'<line x1="{gx:.1f}" y1="{top_pad}" x2="{gx:.1f}" '
                f'y2="{top_pad + plot_h}" stroke="{GRID}" stroke-width="1"/>'
                f'<text x="{gx:.1f}" y="{height - 22}" fill="{MUTED}" '
                f'font-size="12" text-anchor="middle">{year}</text>'
            )

    active = 0
    for g, when in sorted(zip(rows, dates, strict=True), key=lambda p: p[0]["enjoyment_score"]):
        live = g["recency_days"] <= ACTIVE_DAYS
        active += 1 if live else 0
        fill = BLUE if live else DIM
        tip = (
            f'{g["title"]} · last played {when:%b %Y} · score '
            f'{g["enjoyment_score"]:.0f} · {_hours(g["playtime_hours"])}'
        )
        parts.append(
            f'<circle class="mark" cx="{x(when.toordinal()):.1f}" '
            f'cy="{y(g["enjoyment_score"]):.1f}" r="5" fill="{fill}" '
            f'fill-opacity="{0.9 if live else 0.65}" stroke="{SURFACE}" stroke-width="2"'
            f"{_tip(tip)}></circle>"
        )

    for i, (label, color) in enumerate(
        ((f"Played ≤ {ACTIVE_DAYS}d", BLUE), ("Dormant", DIM))
    ):
        ly = top_pad + 6 + i * 22
        parts.append(
            f'<circle cx="{left + plot_w + 26}" cy="{ly}" r="5" fill="{color}"/>'
            f'<text x="{left + plot_w + 38}" y="{ly + 4}" fill="{INK_2}" font-size="13">'
            f"{_esc(label)}</text>"
        )

    parts.append(
        f'<line x1="{left}" y1="{top_pad + plot_h}" x2="{left + plot_w}" '
        f'y2="{top_pad + plot_h}" stroke="{AXIS}" stroke-width="1"/>'
        f'<text x="{left - 40}" y="{top_pad + plot_h / 2:.1f}" fill="{MUTED}" font-size="11" '
        f'text-anchor="middle" transform="rotate(-90 {left - 40} '
        f'{top_pad + plot_h / 2:.1f})">enjoyment score</text>'
    )
    chart = _svg(width, height, "".join(parts), "Enjoyment score against date last played")
    dormant = sorted(
        (g for g in rows if g["recency_days"] > ACTIVE_DAYS),
        key=lambda g: g["enjoyment_score"],
        reverse=True,
    )
    table = _table(
        ["Title", "Score", "Hours", "Last played", "Days ago"],
        [
            [g["title"], f'{g["enjoyment_score"]:.1f}', f'{g["playtime_hours"]:.1f}',
             str(g["last_played"])[:10], g["recency_days"]]
            for g in dormant[:15]
        ],
        f"Highest-scoring dormant titles (top 15 of {len(dormant)})",
    )
    return chart, table


def _chart_completion(games: list[dict]) -> tuple[str, str]:
    rows = [g for g in games if g.get("completion_ratio") is not None]
    if not rows:
        return "", ""

    edges = [(0, 0.25), (0.25, 0.5), (0.5, 0.75), (0.75, 1.01)]
    labels = ["0-25%", "25-50%", "50-75%", "75-100%"]
    buckets = [[] for _ in edges]
    for g in rows:
        for i, (lo, hi) in enumerate(edges):
            if lo <= g["completion_ratio"] < hi:
                buckets[i].append(g)
                break

    left, right, top_pad, bottom = 54, 24, 22, 46
    width, height = 980, 260
    plot_w, plot_h = width - left - right, height - top_pad - bottom
    peak = max(len(b) for b in buckets) or 1
    y = _linear(0, peak, top_pad + plot_h, top_pad)
    slot = plot_w / len(edges)
    bar_w = min(96, slot - 40)

    parts = []
    for value in _nice_ticks(0, peak, 4):
        gy = y(value)
        parts.append(
            f'<line x1="{left}" y1="{gy:.1f}" x2="{left + plot_w}" y2="{gy:.1f}" '
            f'stroke="{GRID}" stroke-width="1"/>'
            f'<text x="{left - 10}" y="{gy + 4:.1f}" fill="{MUTED}" font-size="12" '
            f'text-anchor="end" style="font-variant-numeric:tabular-nums">'
            f"{_num(value)}</text>"
        )
    for i, bucket in enumerate(buckets):
        cx = left + slot * i + slot / 2
        h = max((top_pad + plot_h) - y(len(bucket)), 0)
        top = y(len(bucket))
        share = len(bucket) / len(rows) * 100
        tip = f"{len(bucket)} of {len(rows)} titles ({share:.0f}%) at {labels[i]} completion"
        parts.append(
            f'<g class="mark"{_tip(tip)}>'
            f'<rect x="{cx - bar_w / 2:.1f}" y="{top:.1f}" width="{bar_w:.1f}" '
            f'height="{max(h, 2):.1f}" fill="{ORDINAL[i]}" rx="4"/>'
            f'<rect x="{cx - bar_w / 2:.1f}" y="{top_pad + plot_h - 4:.1f}" '
            f'width="{bar_w:.1f}" height="4" fill="{ORDINAL[i]}"/>'
            f'<text x="{cx:.1f}" y="{top - 9:.1f}" fill="{INK}" font-size="14" '
            f'font-weight="600" text-anchor="middle">{len(bucket)}</text>'
            f'<text x="{cx:.1f}" y="{height - 22}" fill="{INK_2}" font-size="13" '
            f'text-anchor="middle">{labels[i]}</text></g>'
        )
    parts.append(
        f'<line x1="{left}" y1="{top_pad + plot_h}" x2="{left + plot_w}" '
        f'y2="{top_pad + plot_h}" stroke="{AXIS}" stroke-width="1"/>'
        f'<text x="{left + plot_w / 2:.1f}" y="{height - 4}" fill="{MUTED}" font-size="11" '
        f'text-anchor="middle">trophy completion</text>'
    )
    chart = _svg(width, height, "".join(parts), "Titles by trophy completion band")
    table = _table(
        ["Completion", "Titles", "Share"],
        [
            [labels[i], len(b), f"{len(b) / len(rows) * 100:.0f}%"]
            for i, b in enumerate(buckets)
        ],
        f"Titles by trophy completion band ({len(rows)} titles with trophy data)",
    )
    return chart, table


def _chart_traits(traits: dict) -> tuple[str, str]:
    present = [(k, label) for k, label in TRAIT_LABELS if k in traits]
    if not present:
        return "", ""

    gutter, right = 190, 70
    band, bar_h = 46, 14
    width = 980
    height = band * len(present) + 8
    track_w = width - gutter - right

    parts = []
    for i, (key, label) in enumerate(present):
        trait = traits[key]
        value = float(trait["value"])
        y = i * band + 14
        w = max(track_w * value / 100, 2)
        tip = f'{label}: {value:.1f} / 100, {trait.get("raw_metric", "")}'
        parts.append(
            f'<g class="mark"{_tip(tip)}>'
            f'<text x="{gutter - 14}" y="{y + bar_h}" fill="{INK_2}" font-size="14" '
            f'text-anchor="end">{_esc(label)}</text>'
            f'<rect x="{gutter}" y="{y + 3}" width="{track_w}" height="{bar_h}" '
            f'fill="{ORDINAL[0]}" fill-opacity="0.28" rx="4"/>'
            f'<rect x="{gutter}" y="{y + 3}" width="{w:.1f}" height="{bar_h}" '
            f'fill="{BLUE}" rx="4"/>'
            f'<text x="{gutter + track_w + 12}" y="{y + bar_h}" fill="{INK}" font-size="14" '
            f'font-weight="600" style="font-variant-numeric:tabular-nums">'
            f"{value:.0f}</text>"
            f'<text x="{gutter}" y="{y + bar_h + 20}" fill="{MUTED}" font-size="11">'
            f'{_esc(trait.get("raw_metric", ""))}</text></g>'
        )
    chart = _svg(width, height, "".join(parts), "Player trait scores out of 100")
    table = _table(
        ["Trait", "Score", "Raw metric", "Contributors"],
        [
            [
                label,
                f'{traits[key]["value"]:.1f}',
                traits[key].get("raw_metric", ""),
                ", ".join(traits[key].get("contributors", [])[:3]),
            ]
            for key, label in present
        ],
        "Player traits (0-100, percentile-scaled)",
    )
    return chart, table


# --- report ------------------------------------------------------------------

_ROOT_VARS = (
    ":root{"
    f"--plane:{PLANE};--surface:{SURFACE};--card:{CARD};--ink:{INK};"
    f"--ink2:{INK_2};--muted:{MUTED};--border:{BORDER};--font:{FONT};"
    "}"
)

# Roles, not raw hex: swapping the palette above is a one-line change and the
# rules below never repeat a colour.
_CSS = _ROOT_VARS + """
*{box-sizing:border-box}
body{margin:0;background:var(--plane);color:var(--ink);font-family:var(--font);
 -webkit-font-smoothing:antialiased;line-height:1.5}
.wrap{max-width:1040px;margin:0 auto;padding:56px 30px 96px}
header{padding:0 0 12px}
.eyebrow{font-size:12px;letter-spacing:.14em;text-transform:uppercase;color:var(--muted);margin:0 0 14px}
h1{font-size:34px;line-height:1.15;margin:0 0 10px;font-weight:650;letter-spacing:-.01em}
.lede{color:var(--ink2);font-size:16px;max-width:64ch;margin:0}
.hero{margin:34px 0 8px}
.hero .figure{font-size:76px;font-weight:650;line-height:1;letter-spacing:-.02em}
.hero .unit{font-size:30px;color:var(--muted);font-weight:500;margin-left:6px}
.hero .cap{color:var(--ink2);font-size:15px;margin-top:8px}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:14px;margin:30px 0 8px}
.kpi{background:var(--card);border:1px solid var(--border);border-radius:10px;padding:16px 18px}
.kpi .k{font-size:12px;color:var(--muted);letter-spacing:.02em}
.kpi .v{font-size:28px;font-weight:600;margin-top:6px;line-height:1.1}
.kpi .n{font-size:12px;color:var(--muted);margin-top:4px}
.card{background:var(--surface);border:1px solid var(--border);border-radius:12px;
 padding:26px 26px 20px;margin:22px 0}
h2{font-size:19px;margin:0 0 6px;font-weight:600;letter-spacing:-.005em}
.sf{color:var(--ink2);font-size:14px;margin:0 0 18px;max-width:78ch}
.sf b{color:var(--ink);font-weight:600}
figure{margin:0}
.mark{cursor:default;outline:none}
.mark:hover rect,.mark:hover circle,.mark:focus rect,.mark:focus circle{fill-opacity:1}
circle.mark:hover,circle.mark:focus{r:7}
.tv{margin-top:18px;border-top:1px solid var(--border);padding-top:12px}
.tv summary{cursor:pointer;color:var(--muted);font-size:13px;list-style:none}
.tv summary::-webkit-details-marker{display:none}
.tv summary:before{content:"\\25b8 ";display:inline-block;transition:transform .15s}
.tv[open] summary:before{transform:rotate(90deg)}
table{width:100%;border-collapse:collapse;margin-top:14px;font-size:13px;
 font-variant-numeric:tabular-nums}
caption{text-align:left;color:var(--muted);font-size:12px;padding-bottom:8px}
th{text-align:left;color:var(--muted);font-weight:500;padding:7px 10px 7px 0;
 border-bottom:1px solid var(--border);font-variant-numeric:normal}
td{padding:7px 10px 7px 0;border-bottom:1px solid rgba(255,255,255,.05);color:var(--ink2)}
td:first-child{color:var(--ink)}
.sig{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:20px}
.sig ul{margin:8px 0 0;padding-left:18px;color:var(--ink2);font-size:14px}
.sig li{margin:5px 0}
.sig h3{font-size:13px;text-transform:uppercase;letter-spacing:.1em;margin:0;
 color:var(--muted);font-weight:600}
footer{color:var(--muted);font-size:12.5px;margin-top:34px;border-top:1px solid var(--border);
 padding-top:18px;line-height:1.7}
#tt{position:fixed;pointer-events:none;opacity:0;transition:opacity .1s;z-index:9;
 background:var(--card);border:1px solid var(--border);border-radius:8px;padding:8px 11px;
 font-size:12.5px;color:var(--ink);max-width:290px;box-shadow:0 8px 26px rgba(0,0,0,.55)}
@media (max-width:720px){.wrap{padding:36px 18px 64px}h1{font-size:26px}
 .hero .figure{font-size:56px}.card{padding:18px 16px 14px}}
@media print{body{background:#fff;color:#000}.tv{display:block}}
"""

_JS = """
(function(){
var tt=document.getElementById('tt');
function show(e){var t=e.currentTarget.getAttribute('data-tip');if(!t)return;
 tt.textContent=t;tt.style.opacity=1;move(e);}
function move(e){var r=tt.getBoundingClientRect();
 var x=(e.clientX||0)+16,y=(e.clientY||0)+16;
 if(x+r.width>innerWidth-8)x=(e.clientX||0)-r.width-16;
 if(y+r.height>innerHeight-8)y=(e.clientY||0)-r.height-16;
 tt.style.left=x+'px';tt.style.top=y+'px';}
function hide(){tt.style.opacity=0;}
document.querySelectorAll('[data-tip]').forEach(function(el){
 el.addEventListener('mouseenter',show);el.addEventListener('mousemove',move);
 el.addEventListener('mouseleave',hide);el.addEventListener('focus',function(e){
  var b=e.currentTarget.getBoundingClientRect();
  show({currentTarget:e.currentTarget,clientX:b.left+b.width/2,clientY:b.top});});
 el.addEventListener('blur',hide);});
})();
"""


def _kpi(label: str, value: str, note: str = "") -> str:
    note_html = f'<div class="n">{_esc(note)}</div>' if note else ""
    return (
        f'<div class=kpi><div class="k">{_esc(label)}</div>'
        f'<div class="v">{_esc(value)}</div>{note_html}</div>'
    )


def render_html_report(
    package: dict,
    fetch_stats: dict | None = None,
    top: int = 12,
    title: str = "PlayStation Library Report",
) -> str:
    """Build the standalone HTML report as a single string.

    ``package`` is the dict :func:`psnstats.analysis.analyze_preferences`
    returns. Nothing here reads the filesystem or the network.
    """
    prefs = package["preferences"]
    summary = prefs["summary"]
    traits = prefs["traits"]
    agent = prefs["agent_features"]
    games = package["per_game_features"]

    total_hours = float(summary["total_playtime_hours"])
    count = int(summary["game_count"])
    systems = summary.get("systems", {})
    generated = str(package.get("generated_at", ""))[:10]

    top_chart, top_table = _chart_top_games(games, top)
    conc_chart, conc_table, conc_marks = _chart_concentration(games)
    sess_chart, sess_table = _chart_sessions(games)
    rec_chart, rec_table = _chart_recency(games)
    comp_chart, comp_table = _chart_completion(games)
    trait_chart, trait_table = _chart_traits(traits)

    ordered = sorted(games, key=lambda g: g["playtime_hours"], reverse=True)
    biggest = ordered[0] if ordered else None
    active = [g for g in games if g["recency_days"] <= ACTIVE_DAYS]
    with_completion = [g for g in games if g.get("completion_ratio") is not None]
    abandoned = [
        g
        for g in games
        if g.get("abandonment_flags", {}).get("early_abandon")
        or g.get("abandonment_flags", {}).get("late_abandon")
    ]
    median_session = sorted(g["hours_per_session"] for g in games)[len(games) // 2] if games else 0
    ps_recency = agent.get("platform_recency", {})

    kpis = [
        _kpi("Titles played", _num(count), f'{len(active)} in the last {ACTIVE_DAYS} days'),
        _kpi(
            "Median session",
            f"{median_session:.1f}h",
            f'{agent.get("preferred_session_style", "")} session style',
        ),
    ]
    if systems:
        largest = max(systems.items(), key=lambda kv: kv[1].get("playtime_hours", 0))
        kpis.append(
            _kpi(
                f"{largest[0]} share of hours",
                _pct(largest[1].get("playtime_hours", 0) / total_hours * 100 if total_hours else 0),
                " · ".join(
                    f'{k} {_num(v.get("playtime_hours", 0))}h' for k, v in sorted(systems.items())
                ),
            )
        )
    if with_completion:
        avg_completion = sum(g["completion_ratio"] for g in with_completion) / len(with_completion)
        kpis.append(
            _kpi(
                "Average completion",
                _pct(avg_completion * 100),
                f"{len(with_completion)} titles with trophy data",
            )
        )
    else:
        kpis.append(_kpi("Average completion", "n/a", "run with --trophies"))

    parts: list[str] = []
    parts.append(
        f'<header><p class=eyebrow>psnstats · generated {_esc(generated)}</p>'
        f"<h1>{_esc(title)}</h1>"
        f'<p class=lede>{_num(count)} titles with recorded playtime, measured by how long '
        f"they held your attention rather than how many you own. Every figure below is "
        f"computed from your own export.</p></header>"
    )
    parts.append(
        f'<div class=hero><div class="figure">{_num(total_hours)}'
        f'<span class=unit>hours</span></div>'
        f'<div class=cap>across {_num(count)} titles'
        + (
            f', the largest being <b>{_esc(biggest["title"])}</b> at {_hours(biggest["playtime_hours"])}'
            if biggest
            else ""
        )
        + "</div></div>"
    )
    parts.append('<div class=kpis>' + "".join(kpis) + "</div>")

    if top_chart:
        parts.append(
            _section(
                "top-titles",
                f"The {min(top, count)} titles that took the most time",
                "Ranked by recorded hours. One colour throughout: bar length already "
                "carries the magnitude, so tinting each bar by its own value would say "
                "the same thing twice.",
                top_chart,
                top_table,
            )
        )
    if conc_chart:
        top10 = conc_marks.get(10)
        standfirst = (
            f"Cumulative share of all {_num(total_hours)} hours as titles are added "
            f"strongest-first."
        )
        if top10 is not None:
            standfirst += (
                f" Your top 10 titles account for <b>{top10:.0f}%</b> of everything you have "
                f"played; the remaining {_num(count - 10)} share the rest."
            )
        parts.append(
            _section("concentration", "How concentrated your playtime is", standfirst,
                     conc_chart, conc_table)
        )
    if sess_chart:
        parts.append(
            _section(
                "sessions",
                "Long sittings or short bursts",
                "Each title placed by its average session length against the total time it "
                "received. Points to the right are games you settle into; points high on the "
                "left earned their hours a little at a time.",
                sess_chart,
                sess_table,
            )
        )
    if rec_chart:
        dormant_good = [
            g for g in games if g["recency_days"] > ACTIVE_DAYS and g["enjoyment_score"] >= 60
        ]
        standfirst = (
            "Enjoyment score against the date you last opened each title. The blue points "
            "are still in rotation."
        )
        if dormant_good:
            best = max(dormant_good, key=lambda g: g["enjoyment_score"])
            standfirst += (
                f" <b>{len(dormant_good)}</b> titles scoring 60 or better have gone quiet, "
                f'the highest being <b>{_esc(best["title"])}</b>.'
            )
        parts.append(_section("recency", "What you have drifted away from", standfirst,
                              rec_chart, rec_table))
    if comp_chart:
        finished = [g for g in with_completion if g["completion_ratio"] >= 0.95]
        standfirst = (
            f'Trophy completion for the {len(with_completion)} titles Sony reports it for. '
        )
        standfirst += (
            f"<b>{len(finished)}</b> reached 95% or better."
            if finished
            else "<b>None</b> reached 95%."
        )
        parts.append(_section("completion", "How far you actually get", standfirst,
                              comp_chart, comp_table))
    if trait_chart:
        parts.append(
            _section(
                "traits",
                "Player traits",
                "Percentile-scaled against your own library, so 50 is your midpoint rather "
                "than an average player's. The raw measurement sits under each bar.",
                trait_chart,
                trait_table,
            )
        )

    positives = agent.get("positive_signals", [])
    avoids = agent.get("avoid_signals", [])
    if positives or avoids:
        cols = []
        if positives:
            cols.append(
                "<div><h3>Points toward</h3><ul>"
                + "".join(f"<li>{_esc(s)}</li>" for s in positives)
                + "</ul></div>"
            )
        if avoids:
            cols.append(
                "<div><h3>Points away from</h3><ul>"
                + "".join(f"<li>{_esc(s)}</li>" for s in avoids)
                + "</ul></div>"
            )
        parts.append(
            '<section class=card><h2>What this says to recommend</h2>'
            '<p class=sf>Derived signals, each traceable to a measurement above.</p>'
            f'<div class=sig>{"".join(cols)}</div></section>'
        )

    notes = [
        f"Generated by psnstats from {_esc(str(package.get('source', {}).get('file', 'an export')))}.",
        "Playtime is Sony's own per-title total. Titles under the export's minimum-hours "
        "threshold are not included, so this is time spent, not games owned.",
    ]
    if not with_completion:
        notes.append("Completion is empty because the export ran without --trophies.")
    if abandoned:
        notes.append(
            f'{len(abandoned)} of {count} titles carry an abandonment flag '
            f"(low completion relative to time invested)."
        )
    if fetch_stats:
        skipped = fetch_stats.get("skipped_playtime", 0)
        if skipped:
            notes.append(f"{skipped} titles fell under the minimum-hours threshold.")
    if ps_recency:
        notes.append(
            "Platform recency weights hours by how recently they were played: "
            + ", ".join(f"{k} {v:.0f}%" for k, v in sorted(ps_recency.items()))
            + "."
        )
    parts.append("<footer>" + "<br>".join(notes) + "</footer>")

    return (
        "<!doctype html><html lang=en><head><meta charset=utf-8>"
        '<meta name=viewport content="width=device-width,initial-scale=1">'
        '<meta name=color-scheme content=dark>'
        f"<title>{_esc(title)}</title><style>{_CSS}</style></head><body>"
        f'<div class=wrap>{"".join(parts)}</div><div id=tt role=tooltip></div>'
        f"<script>{_JS}</script></body></html>"
    )


# --- share card --------------------------------------------------------------


def render_share_card_svg(package: dict, label: str | None = None) -> str:
    """Build a 1200x1200 shareable summary card as standalone SVG."""
    prefs = package["preferences"]
    summary = prefs["summary"]
    traits = prefs["traits"]
    agent = prefs["agent_features"]
    games = package["per_game_features"]

    total_hours = float(summary["total_playtime_hours"])
    count = int(summary["game_count"])
    generated = str(package.get("generated_at", ""))[:10]
    ordered = sorted(games, key=lambda g: g["playtime_hours"], reverse=True)[:5]
    heading = label or "My PlayStation library"

    W = H = 1200
    parts = [
        f'<defs><linearGradient id="bg" x1="0" y1="0" x2="0" y2="1">'
        f'<stop offset="0" stop-color="#161c2b"/><stop offset="0.55" stop-color="{SURFACE}"/>'
        f'<stop offset="1" stop-color="{PLANE}"/></linearGradient>'
        f'<linearGradient id="rule" x1="0" y1="0" x2="1" y2="0">'
        f'<stop offset="0" stop-color="{BLUE}"/><stop offset="1" stop-color="{BLUE}" '
        f'stop-opacity="0"/></linearGradient></defs>'
        f'<rect width="{W}" height="{H}" fill="url(#bg)"/>'
        f'<rect x="80" y="118" width="1040" height="3" fill="url(#rule)"/>'
    ]

    parts.append(
        f'<text x="80" y="96" fill="{MUTED}" font-size="22" letter-spacing="3.4">'
        f"PSNSTATS</text>"
        f'<text x="1120" y="96" fill="{MUTED}" font-size="22" text-anchor="end">'
        f"{_esc(generated)}</text>"
        f'<text x="80" y="196" fill="{INK_2}" font-size="34">{_esc(_truncate(heading, 44))}</text>'
    )

    # Hero figure.
    parts.append(
        f'<text x="80" y="352" fill="{INK}" font-size="168" font-weight="650" '
        f'letter-spacing="-4">{_num(total_hours)}'
        f'<tspan fill="{MUTED}" font-size="60" font-weight="500" dx="22" '
        f'letter-spacing="0">hours</tspan></text>'
        f'<text x="80" y="404" fill="{INK_2}" font-size="30">across {_num(count)} titles'
        + (
            f' · {agent.get("preferred_session_style", "")} sessions'
            if agent.get("preferred_session_style")
            else ""
        )
        + "</text>"
    )

    # Top titles.
    parts.append(
        f'<text x="80" y="494" fill="{MUTED}" font-size="21" letter-spacing="2.6">'
        f"MOST PLAYED</text>"
    )
    if ordered:
        peak = ordered[0]["playtime_hours"] or 1
        for i, g in enumerate(ordered):
            y = 528 + i * 62
            w = max(1040 * g["playtime_hours"] / peak, 4)
            parts.append(
                f'<text x="80" y="{y + 22}" fill="{INK}" font-size="26">'
                f"{_esc(_truncate(g['title'], 34))}</text>"
                f'<text x="1120" y="{y + 22}" fill="{INK}" font-size="26" font-weight="600" '
                f'text-anchor="end">{_hours(g["playtime_hours"])}</text>'
                f'<rect x="80" y="{y + 34}" width="1040" height="10" fill="{ORDINAL[0]}" '
                f'fill-opacity="0.30" rx="5"/>'
                f'<rect x="80" y="{y + 34}" width="{w:.0f}" height="10" fill="{BLUE}" rx="5"/>'
            )

    # Traits strip.
    present = [(k, lbl) for k, lbl in TRAIT_LABELS if k in traits]
    if present:
        parts.append(
            f'<text x="80" y="912" fill="{MUTED}" font-size="21" letter-spacing="2.6">'
            f"PLAYER TRAITS</text>"
        )
        slot = 1040 / len(present)
        for i, (key, lbl) in enumerate(present):
            value = float(traits[key]["value"])
            cx = 80 + slot * i
            bar_w = slot - 34
            parts.append(
                f'<text x="{cx:.0f}" y="{962}" fill="{INK_2}" font-size="20">'
                f"{_esc(CARD_TRAIT_LABELS.get(key, lbl))}</text>"
                f'<text x="{cx:.0f}" y="{1012}" fill="{INK}" font-size="42" '
                f'font-weight="640">{value:.0f}</text>'
                f'<rect x="{cx:.0f}" y="{1030}" width="{bar_w:.0f}" height="8" '
                f'fill="{ORDINAL[0]}" fill-opacity="0.30" rx="4"/>'
                f'<rect x="{cx:.0f}" y="{1030}" width="{bar_w * value / 100:.0f}" height="8" '
                f'fill="{BLUE}" rx="4"/>'
            )

    signals = agent.get("positive_signals") or []
    if signals:
        parts.append(
            f'<text x="80" y="1118" fill="{MUTED}" font-size="22">'
            f"{_esc(_truncate(signals[0], 72))}</text>"
        )
    parts.append(
        f'<text x="1120" y="1118" fill="{MUTED}" font-size="20" text-anchor="end">'
        f"github.com/t3chnaztea/awesome-psnstats</text>"
    )

    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" '
        f'viewBox="0 0 {W} {H}" font-family="{FONT}" '
        f'role="img" aria-label="{_esc(heading, quote=True)}: {_num(total_hours)} hours '
        f'across {_num(count)} titles">{"".join(parts)}</svg>'
    )
