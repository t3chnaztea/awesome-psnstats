"""Append-only local price history for wishlist items.

Sony tells you today's price and nothing else, so a ``-50%`` badge is unreadable
on its own: you cannot tell whether $14.99 is the floor or whether it was $7.49
twice last year. Commercial trackers sell that history; this builds it for free
by recording what we already fetch on every ``--wishlist`` run.

The log is a **change log**, not a snapshot log: a row is appended only when an
item's price actually moves. A daily run therefore costs nothing when nothing
changes, and the price at any past moment is the last row before it.

Everything except :func:`append_observations` is pure, so the diffing is
testable without touching a filesystem.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

__all__ = [
    "parse_price",
    "observation",
    "load_history",
    "latest_by_sku",
    "new_observations",
    "append_observations",
    "price_summary",
]

# The fields whose movement constitutes a price change worth a new row.
_TRACKED = ("base_price", "discounted_price", "discount_text", "is_plus_price", "has_plus_upsell")

_NUMERIC = re.compile(r"[\d][\d.,\s ]*")


def parse_price(display: str) -> float | None:
    """Best-effort numeric value from a localized display string.

    Sony returns display strings (``"$14.99"``, ``"19,99 €"``), which are fine
    for showing and useless for comparing. The raw string is always kept
    alongside this, so a parse failure loses nothing.

    Returns ``None`` when there is no number to find (``"Free"``, ``""``).
    """
    if not display:
        return None
    match = _NUMERIC.search(display)
    if not match:
        return None
    raw = re.sub(r"[\s ]", "", match.group(0)).rstrip(".,")
    if not raw:
        return None

    last_dot, last_comma = raw.rfind("."), raw.rfind(",")
    if last_dot >= 0 and last_comma >= 0:
        # Both present: the rightmost is the decimal separator.
        sep = max(last_dot, last_comma)
        raw = raw[:sep].replace(".", "").replace(",", "") + "." + raw[sep + 1 :]
    elif last_dot >= 0 or last_comma >= 0:
        # One kind of separator: decimal only when it appears once and splits off
        # 1-2 trailing digits; otherwise thousands ("1,980", "Rp 1.099.000").
        sep = "." if last_dot >= 0 else ","
        tail = raw[raw.rfind(sep) + 1 :]
        decimal = raw.count(sep) == 1 and len(tail) in (1, 2)
        raw = raw.replace(sep, "." if decimal else "")
    try:
        return round(float(raw), 2)
    except ValueError:
        return None


def observation(item, timestamp: str) -> dict:
    """One log row for a wishlist item. ``item`` is a :class:`WishlistItem`."""
    return {
        "ts": timestamp,
        "sku_id": item.sku_id,
        "product_id": item.product_id,
        "name": item.name,
        "base_price": item.base_price,
        "discounted_price": item.discounted_price,
        "discount_text": item.discount_text,
        "value": parse_price(item.discounted_price or item.base_price),
        "is_plus_price": item.is_plus_price,
        "has_plus_upsell": item.has_plus_upsell,
    }


def load_history(path: Path) -> list[dict]:
    """Read the log. A corrupt line is skipped, never fatal: a half-written row
    from an interrupted run must not cost us the whole history."""
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def latest_by_sku(history: list[dict]) -> dict[str, dict]:
    """Most recent row per SKU, in file order (the log is append-only)."""
    latest: dict[str, dict] = {}
    for row in history:
        key = row.get("sku_id") or row.get("product_id")
        if key:
            latest[key] = row
    return latest


def new_observations(items, history: list[dict], timestamp: str) -> list[dict]:
    """Pure: the rows to append for this run.

    An item is recorded when it is new to the log or when any tracked field
    moved. Items with no price at all (unreleased Concepts) are skipped: they
    have nothing to track and would otherwise churn a row each run.
    """
    latest = latest_by_sku(history)
    fresh = []
    for item in items:
        if not (item.base_price or item.discounted_price):
            continue
        key = item.sku_id or item.product_id
        if not key:
            continue
        obs = observation(item, timestamp)
        prev = latest.get(key)
        if prev is None or any(prev.get(f) != obs[f] for f in _TRACKED):
            fresh.append(obs)
    return fresh


def append_observations(items, path: Path, timestamp: str) -> list[dict]:
    """Append this run's changes to the log. Returns the rows written."""
    history = load_history(path)
    fresh = new_observations(items, history, timestamp)
    if fresh:
        with path.open("a", encoding="utf-8") as f:
            for row in fresh:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return fresh


def price_summary(history: list[dict], key: str) -> dict | None:
    """What the log knows about one SKU: floor, current, and how often it moved.

    ``is_lowest_seen`` is deliberately phrased as *seen*, not *ever*: the log
    only knows what it has observed since it started, and says so.
    """
    rows = [r for r in history if (r.get("sku_id") or r.get("product_id")) == key]
    if not rows:
        return None
    priced = [r for r in rows if r.get("value") is not None]
    if not priced:
        return {"observations": len(rows), "first_seen": rows[0]["ts"], "current": None}
    floor = min(priced, key=lambda r: r["value"])
    current = priced[-1]
    return {
        "observations": len(rows),
        "first_seen": rows[0]["ts"],
        "current": current["value"],
        "current_display": current.get("discounted_price") or current.get("base_price"),
        "lowest_seen": floor["value"],
        "lowest_seen_at": floor["ts"],
        "is_lowest_seen": current["value"] <= floor["value"],
        "price_changes": len(rows) - 1,
    }
