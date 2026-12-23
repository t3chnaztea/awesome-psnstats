"""Tests for the local wishlist price-history log."""

from __future__ import annotations

import json

from psnstats.fetch import WishlistItem
from psnstats.pricelog import (
    append_observations,
    latest_by_sku,
    load_history,
    new_observations,
    parse_price,
    price_summary,
)

T1, T2, T3 = "2026-01-01T10:00:00", "2026-02-01T10:00:00", "2026-03-01T10:00:00"


def _item(sku="SKU1", base="$29.99", disc="$29.99", text="", **kw):
    return WishlistItem(
        name=kw.pop("name", "Hi-Fi RUSH"),
        product_id=kw.pop("product_id", "UP1003-PPSA17168_00-HIFIRUSH00000000"),
        kind="Product",
        sku_id=sku,
        base_price=base,
        discounted_price=disc,
        discount_text=text,
        **kw,
    )


# --- parse_price -------------------------------------------------------------


def test_parse_price_handles_common_locales():
    assert parse_price("$14.99") == 14.99
    assert parse_price("19,99 €") == 19.99
    assert parse_price("£9.99") == 9.99
    assert parse_price("$1,299.00") == 1299.00
    assert parse_price("1.299,00 €") == 1299.00


def test_parse_price_thousands_comma_is_not_a_decimal():
    """A lone comma splitting off 3 digits is thousands, not cents."""
    assert parse_price("¥1,980") == 1980.0


def test_parse_price_thousands_dot_is_not_a_decimal():
    assert parse_price("Rp 729.000") == 729000.0
    assert parse_price("Rp 1.099.000") == 1099000.0


def test_parse_price_returns_none_when_there_is_no_number():
    assert parse_price("Free") is None
    assert parse_price("") is None
    assert parse_price(None) is None


# --- change detection --------------------------------------------------------


def test_first_run_records_everything_priced():
    rows = new_observations([_item(), _item(sku="SKU2")], [], T1)
    assert len(rows) == 2
    assert rows[0]["value"] == 29.99


def test_unchanged_price_appends_nothing():
    """The whole point: a daily run costs no rows when nothing moves."""
    items = [_item()]
    first = new_observations(items, [], T1)
    assert new_observations(items, first, T2) == []


def test_price_move_appends_a_row():
    history = new_observations([_item()], [], T1)
    moved = new_observations([_item(disc="$14.99", text="-50%")], history, T2)
    assert len(moved) == 1
    assert moved[0]["value"] == 14.99
    assert moved[0]["discount_text"] == "-50%"


def test_plus_branding_change_counts_as_a_move():
    """A price that becomes the member price is a change even at the same number."""
    history = new_observations([_item()], [], T1)
    moved = new_observations(
        [_item(service_branding=["PS_PLUS"])], history, T2
    )
    assert len(moved) == 1
    assert moved[0]["is_plus_price"] is True


def test_unpriced_concepts_are_skipped():
    """Unreleased Concepts have no price and would otherwise churn a row a run."""
    concept = WishlistItem(name="GTA VI", product_id="10000730", kind="Concept")
    assert new_observations([concept], [], T1) == []


def test_item_without_sku_falls_back_to_product_id():
    rows = new_observations([_item(sku="")], [], T1)
    assert len(rows) == 1
    assert latest_by_sku(rows)["UP1003-PPSA17168_00-HIFIRUSH00000000"]["value"] == 29.99


# --- file round trip ---------------------------------------------------------


def test_append_is_additive_across_runs(tmp_path):
    path = tmp_path / "log.jsonl"
    append_observations([_item()], path, T1)
    append_observations([_item()], path, T2)  # unchanged: writes nothing
    append_observations([_item(disc="$14.99", text="-50%")], path, T3)
    rows = load_history(path)
    assert [r["ts"] for r in rows] == [T1, T3]


def test_corrupt_line_does_not_lose_the_history(tmp_path):
    """A half-written row from an interrupted run must not be fatal."""
    path = tmp_path / "log.jsonl"
    append_observations([_item()], path, T1)
    with path.open("a") as f:
        f.write('{"ts": "truncated"\n')
    append_observations([_item(disc="$9.99")], path, T2)
    rows = load_history(path)
    assert [r["ts"] for r in rows] == [T1, T2]


def test_log_is_newline_delimited_json(tmp_path):
    path = tmp_path / "log.jsonl"
    append_observations([_item(), _item(sku="SKU2")], path, T1)
    lines = path.read_text().strip().split("\n")
    assert len(lines) == 2
    assert all(json.loads(line)["ts"] == T1 for line in lines)


# --- summary -----------------------------------------------------------------


def test_price_summary_finds_the_floor_and_flags_the_current_low():
    history = []
    for ts, disc in ((T1, "$29.99"), (T2, "$9.99"), (T3, "$19.99")):
        history += new_observations([_item(disc=disc)], history, ts)
    summary = price_summary(history, "SKU1")
    assert summary["lowest_seen"] == 9.99
    assert summary["lowest_seen_at"] == T2
    assert summary["current"] == 19.99
    assert summary["is_lowest_seen"] is False
    assert summary["price_changes"] == 2


def test_price_summary_marks_a_matching_current_price_as_the_low():
    history = []
    for ts, disc in ((T1, "$29.99"), (T2, "$9.99")):
        history += new_observations([_item(disc=disc)], history, ts)
    assert price_summary(history, "SKU1")["is_lowest_seen"] is True


def test_price_summary_is_none_for_an_unknown_sku():
    assert price_summary([], "NOPE") is None
