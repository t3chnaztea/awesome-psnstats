"""Golden round-trip tests for the CSV/JSON writers."""

from __future__ import annotations

import csv
import json

from conftest import make_game
from psnstats.analysis import analyze_preferences
from psnstats.fetch import WishlistItem
from psnstats.writers import (
    ANALYSIS_COLUMNS,
    ENRICHMENT_COLUMNS,
    LIBRARY_COLUMNS,
    WISHLIST_COLUMNS,
    write_analysis_csv,
    write_json,
    write_library_csv,
    write_preferences,
    write_wishlist_csv,
    write_wishlist_json,
)


def _library():
    return [
        make_game(title="Bloodborne", title_id="CUSA00900_00", system="PS4",
                  playtime_hours=42.6, play_count=7),
        make_game(title="Returnal", title_id="PPSA01512_00", system="PS5",
                  playtime_hours=30.2, play_count=12),
    ]


def test_library_csv_round_trip(tmp_path):
    path = tmp_path / "lib.csv"
    rows = write_library_csv(_library(), path)
    assert rows == 2
    with path.open(newline="") as f:
        reader = csv.DictReader(f)
        assert reader.fieldnames == LIBRARY_COLUMNS
        data = list(reader)
    assert data[0]["title"] == "Bloodborne"
    assert data[0]["title_id"] == "CUSA00900_00"
    assert data[0]["playtime_hours"] == "42.6"
    assert data[0]["last_played"] == "2026-07-12"


def test_json_round_trip(tmp_path):
    path = tmp_path / "export.json"
    write_json(_library(), path)
    payload = json.loads(path.read_text())
    assert len(payload["games"]) == 2
    assert payload["games"][0]["title"] == "Bloodborne"
    assert payload["games"][0]["playtime_hours"] == 42.6


def test_duplicate_title_across_platforms_does_not_collide(tmp_path, now):
    """Port fix 1: a title on both PS4 and PS5 must produce two CSV rows."""
    games = [
        make_game(title="Minecraft", title_id="CUSA00744_00", system="PS4", playtime_hours=100.0),
        make_game(title="Minecraft", title_id="PPSA04593_00", system="PS5", playtime_hours=50.0),
    ]
    pkg = analyze_preferences(games, now=now)
    path = tmp_path / "analysis.csv"
    rows = write_analysis_csv(pkg["per_game_features"], path)
    assert rows == 2
    with path.open(newline="") as f:
        reader = csv.DictReader(f)
        assert reader.fieldnames == ANALYSIS_COLUMNS
        data = list(reader)
    systems = sorted(r["system"] for r in data)
    assert systems == ["PS4", "PS5"]  # both survived, no title-keyed collision


def test_analysis_csv_has_enrichment_columns(tmp_path, now):
    games = [make_game(title="A", title_id="CUSA1_00", playtime_hours=10.0, completion_progress=80)]
    pkg = analyze_preferences(games, now=now)
    path = tmp_path / "analysis.csv"
    write_analysis_csv(pkg["per_game_features"], path)
    with path.open(newline="") as f:
        row = next(csv.DictReader(f))
    assert row["completion_ratio"] == "0.8"
    assert row["enjoyment_score"] != ""


def test_preferences_json_is_stable_sorted(tmp_path, now):
    pkg = analyze_preferences(_library(), now=now)
    path = tmp_path / "preferences.json"
    write_preferences(pkg, path)
    reloaded = json.loads(path.read_text())
    assert reloaded["schema_version"] == "1.0"
    assert "traits" in reloaded["preferences"]
    # sort_keys makes the serialization deterministic across runs.
    assert path.read_text() == json.dumps(pkg, indent=2, sort_keys=True, ensure_ascii=False)


def _wishlist():
    return [
        WishlistItem(name="Split Fiction", product_id="UP0006-PPSA08560_00-SPLITSTANDARDED0",
                     kind="Product", platforms=["PS4", "PS5"],
                     classification="FULL_GAME", box_art_url="https://img/x.png"),
        WishlistItem(name="Grand Theft Auto VI", product_id="10000730", kind="Concept"),
        WishlistItem(name="Stray", product_id="UP9000-PPSA0", kind="Product",
                     platforms=["PS5"], base_price="$29.99", discounted_price="$19.99",
                     sku_id="UP9000-PPSA0-U001", upsell_service_branding=["PS_PLUS"],
                     upsell_text="PS Plus price $14.99"),
    ]


def test_wishlist_csv_round_trip(tmp_path):
    path = tmp_path / "wishlist.csv"
    rows = write_wishlist_csv(_wishlist(), path)
    assert rows == 3
    with path.open(newline="") as f:
        reader = csv.DictReader(f)
        assert reader.fieldnames == WISHLIST_COLUMNS
        data = list(reader)
    assert data[0]["name"] == "Split Fiction"
    assert data[0]["platforms"] == "PS4|PS5"
    assert data[1]["kind"] == "Concept"
    assert data[1]["classification"] == ""
    # Branding lists flatten like platforms do; absent stays blank, not "[]".
    assert data[2]["upsell_service_branding"] == "PS_PLUS"
    assert data[2]["has_plus_upsell"] == "True"
    assert data[2]["is_plus_price"] == "False"
    assert data[1]["service_branding"] == ""


def test_wishlist_json_round_trip(tmp_path):
    path = tmp_path / "wishlist.json"
    rows = write_wishlist_json(_wishlist(), path)
    assert rows == 3
    payload = json.loads(path.read_text())
    assert [i["name"] for i in payload["wishlist"]][:2] == ["Split Fiction", "Grand Theft Auto VI"]
    assert payload["wishlist"][2]["upsell_text"] == "PS Plus price $14.99"
    assert payload["wishlist"][0]["platforms"] == ["PS4", "PS5"]


def _enrichment():
    return {
        "UP9000-PPSA0": {
            "query": "Stray", "schema": 1, "hours_main": 6.0, "hours_complete": 11.5,
            "hours_source": "hltb", "genres": ["Adventure", "Puzzle"],
            "matched_title": "Stray", "confidence": 1.0,
        },
        # Matched, but nothing knows how long an unreleased game takes.
        "10000730": {
            "query": "Grand Theft Auto VI", "schema": 1, "hours_main": None,
            "hours_complete": None, "hours_source": "", "genres": ["Shooter"],
            "matched_title": "Grand Theft Auto VI", "confidence": 0.94,
        },
    }


def test_wishlist_export_schema_is_unchanged_without_enrichment(tmp_path):
    """A plain --wishlist run must keep the exact columns it always had."""
    path = tmp_path / "wishlist.csv"
    write_wishlist_csv(_wishlist(), path)
    with path.open(newline="") as f:
        assert csv.DictReader(f).fieldnames == WISHLIST_COLUMNS
    write_wishlist_json(_wishlist(), path.with_suffix(".json"))
    payload = json.loads(path.with_suffix(".json").read_text())
    assert "enrichment" not in payload["wishlist"][0]


def test_enrichment_columns_are_appended_when_supplied(tmp_path):
    path = tmp_path / "wishlist.csv"
    write_wishlist_csv(_wishlist(), path, _enrichment())
    with path.open(newline="") as f:
        reader = csv.DictReader(f)
        assert reader.fieldnames == WISHLIST_COLUMNS + ENRICHMENT_COLUMNS
        data = list(reader)
    assert data[2]["hours_main"] == "6.0"
    assert data[2]["hours_source"] == "hltb"
    assert data[2]["genres"] == "Adventure|Puzzle"
    assert data[2]["match_confidence"] == "1.0"


def test_unknown_hours_export_as_blank_not_zero(tmp_path):
    """"We could not identify this" must never read as "this takes 0 hours"."""
    path = tmp_path / "wishlist.csv"
    write_wishlist_csv(_wishlist(), path, _enrichment())
    with path.open(newline="") as f:
        data = list(csv.DictReader(f))
    # Matched but unreleased: genres known, hours blank.
    assert data[1]["hours_main"] == ""
    assert data[1]["genres"] == "Shooter"
    # Not in the enrichment map at all: every cell blank.
    assert data[0]["hours_main"] == ""
    assert data[0]["matched_title"] == ""
    assert data[0]["match_confidence"] == ""


def test_confidence_is_blank_when_nothing_matched(tmp_path):
    """A confidence with no matched title would look like a scored answer."""
    path = tmp_path / "wishlist.csv"
    unmatched = {"UP9000-PPSA0": {"matched_title": "", "confidence": 0.61, "hours_main": None}}
    write_wishlist_csv(_wishlist(), path, unmatched)
    with path.open(newline="") as f:
        data = list(csv.DictReader(f))
    assert data[2]["match_confidence"] == ""


def test_wishlist_json_nests_enrichment_per_item(tmp_path):
    path = tmp_path / "wishlist.json"
    write_wishlist_json(_wishlist(), path, _enrichment())
    payload = json.loads(path.read_text())
    assert payload["wishlist"][2]["enrichment"]["hours_complete"] == 11.5
    assert payload["wishlist"][2]["enrichment"]["genres"] == ["Adventure", "Puzzle"]
    assert payload["wishlist"][0]["enrichment"]["hours_main"] == ""


def test_library_csv_neutralizes_formula_injection(tmp_path):
    """A title starting with a formula trigger is written as inert text."""
    games = [
        make_game(title="=HYPERLINK(\"http://evil\")", title_id="X1", system="PS5",
                  playtime_hours=3.0, play_count=1),
        make_game(title="The Last of Us", title_id="X2", system="PS4",
                  playtime_hours=5.0, play_count=2),
    ]
    path = tmp_path / "lib.csv"
    write_library_csv(games, path)
    with path.open(newline="") as f:
        rows = list(csv.DictReader(f))
    assert rows[0]["title"] == "'=HYPERLINK(\"http://evil\")"  # prefixed, inert
    assert rows[1]["title"] == "The Last of Us"  # normal title untouched


def test_wishlist_csv_neutralizes_formula_injection(tmp_path):
    item = WishlistItem(name="@SUM(1+1)", product_id="P1", kind="Product",
                        platforms=["PS5"], base_price="$19.99")
    path = tmp_path / "wishlist.csv"
    write_wishlist_csv([item], path)
    with path.open(newline="") as f:
        rows = list(csv.DictReader(f))
    assert rows[0]["name"] == "'@SUM(1+1)"


def test_wishlist_csv_keeps_discount_text_verbatim(tmp_path):
    """"-50%" is a number, not a formula, so the injection guard leaves it alone."""
    item = WishlistItem(name="-1+1", product_id="P1", kind="Product", discount_text="-50%")
    path = tmp_path / "wishlist.csv"
    write_wishlist_csv([item], path)
    with path.open(newline="") as f:
        row = next(csv.DictReader(f))
    assert row["discount_text"] == "-50%"
    assert row["name"] == "'-1+1"
