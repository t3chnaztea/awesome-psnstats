"""Tests for the HTML report and the shareable SVG card."""

from __future__ import annotations

import re
from xml.etree import ElementTree

from conftest import make_game
from psnstats.analysis import analyze_preferences
from psnstats.html import render_html_report, render_share_card_svg


def _package(now, days_ago=None, with_completion=True):
    games = [
        make_game(title="Bloodborne", title_id="CUSA00900_00", system="PS4",
                  playtime_hours=42.0, play_count=7,
                  completion_progress=88 if with_completion else None),
        make_game(title="Returnal", title_id="PPSA01512_00", system="PS5",
                  playtime_hours=30.0, play_count=12,
                  completion_progress=64 if with_completion else None),
        make_game(title="Tetris & Co. <script>", title_id="PPSA00003_00", system="PS5",
                  playtime_hours=6.0, play_count=40,
                  completion_progress=12 if with_completion else None),
    ]
    if days_ago is not None:
        games[0] = make_game(title="Bloodborne", title_id="CUSA00900_00", system="PS4",
                             playtime_hours=42.0, play_count=7, last_played=days_ago(500),
                             completion_progress=88 if with_completion else None)
    return analyze_preferences(games, now=now)


# --- report ------------------------------------------------------------------


def test_report_is_one_self_contained_document(now):
    html = render_html_report(_package(now))
    assert html.startswith("<!doctype html>")
    assert html.rstrip().endswith("</html>")
    # No network at render time: the file must open from disk intact.
    for pattern in ("http://", "https://", "<img", "@import", "src="):
        assert pattern not in html, f"report reaches outside itself: {pattern}"


def test_report_carries_the_headline_numbers(now):
    package = _package(now)
    html = render_html_report(package)
    total = package["preferences"]["summary"]["total_playtime_hours"]
    assert f"{total:,.0f}" in html
    assert "Bloodborne" in html


def test_report_escapes_title_markup(now):
    html = render_html_report(_package(now))
    assert "Tetris &amp; Co." in html
    assert "&lt;script&gt;" in html
    # The only real <script> is the report's own tooltip handler.
    assert html.count("<script>") == 1


def test_every_chart_has_a_table_twin(now):
    html = render_html_report(_package(now))
    # A value must never be reachable only through a tooltip.
    assert html.count("<figure>") == html.count("Table view")
    assert html.count("<figure>") >= 5


def test_report_survives_missing_completion(now):
    html = render_html_report(_package(now, with_completion=False))
    assert "run with --trophies" in html
    assert "without --trophies" in html


def test_report_notes_dormant_titles(now, days_ago):
    html = render_html_report(_package(now, days_ago=days_ago))
    assert "drifted away" in html


def test_report_svgs_are_well_formed(now):
    """Every inline SVG must parse: a stray attribute silently drops a mark."""
    html = render_html_report(_package(now))
    svgs = re.findall(r"<svg\b.*?</svg>", html, re.S)
    assert svgs, "report contains no charts"
    for svg in svgs:
        ElementTree.fromstring(svg)


def test_report_is_deterministic(now):
    package = _package(now)
    assert render_html_report(package) == render_html_report(package)


# --- card --------------------------------------------------------------------


def test_card_is_valid_standalone_svg(now):
    svg = render_share_card_svg(_package(now))
    root = ElementTree.fromstring(svg)
    assert root.tag.endswith("svg")
    assert root.get("width") == "1200"
    assert root.get("height") == "1200"


def test_card_shows_hours_and_top_title(now):
    package = _package(now)
    svg = render_share_card_svg(package)
    total = package["preferences"]["summary"]["total_playtime_hours"]
    assert f"{total:,.0f}" in svg
    assert "Bloodborne" in svg


def test_card_label_is_overridable(now):
    svg = render_share_card_svg(_package(now), label="Ada's 2026")
    assert "Ada&#x27;s 2026" in svg
    ElementTree.fromstring(svg)  # an unescaped quote would break the document


def test_card_shortens_the_long_trait_label(now):
    svg = render_share_card_svg(_package(now))
    # "Friction tolerance" does not fit a fifth of the card width.
    assert ">Friction<" in svg
    assert "Friction tolerance" not in svg
