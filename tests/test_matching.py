"""Tests for the enrichment title matcher and its confidence gate.

The REJECT cases are pairs a naive matcher gets wrong. They are the reason the
gate exists, so they are locked down here.
"""

from __future__ import annotations

import pytest

from psnstats.matching import MIN_CONFIDENCE, best_match, normalize_title, score_titles

# Confidently wrong pairings from a token-overlap matcher.
MUST_REJECT = [
    ("Max Payne®", "Mad Max"),
    ("The Sinking City 2", "RoboCop: Rogue City"),
    ("Goat Simulator 3 – Buck to the Future Pack", "Goat Simulator: Remastered"),
    ("STAR WARS: Galactic Racer™", "STAR WARS Jedi: Survivor™"),
    # The most dangerous near-miss: a sequel against its predecessor.
    ("Grand Theft Auto VI: Ultimate Edition", "Grand Theft Auto V (PlayStation®5)"),
    ("OXENFREE II: Lost Signals", "Oxenfree"),
    ("Dispatch", "Dispatches"),
]

MUST_ACCEPT = [
    ("Hi-Fi RUSH", "Hi-Fi Rush"),
    ("Gran Turismo® 7", "Gran Turismo 7"),
    ("OXENFREE II: Lost Signals PS4 & PS5", "Oxenfree II: Lost Signals"),
    ("CONTROL Resonant Digital Deluxe Edition", "Control Resonant"),
    ("LEGO® Batman™: Legacy of the Dark Knight Deluxe Edition",
     "LEGO Batman: Legacy of the Dark Knight"),
    ("Marvel's Spider-Man 2", "Marvel's Spider-Man 2"),
    ("The Binding of Isaac: Rebirth", "The Binding of Isaac: Rebirth"),
]


@pytest.mark.parametrize(("query", "candidate"), MUST_REJECT)
def test_known_false_positives_stay_below_the_gate(query, candidate):
    assert score_titles(query, candidate) < MIN_CONFIDENCE


@pytest.mark.parametrize(("query", "candidate"), MUST_ACCEPT)
def test_known_true_matches_clear_the_gate(query, candidate):
    assert score_titles(query, candidate) >= MIN_CONFIDENCE


def test_sequel_numbers_are_load_bearing():
    """Stripping trailing numerals would merge a sequel into its predecessor."""
    assert normalize_title("Oxenfree II") != normalize_title("Oxenfree")
    assert score_titles("Oxenfree II", "Oxenfree") < MIN_CONFIDENCE


def test_normalize_strips_store_furniture_but_not_the_name():
    assert normalize_title("Gran Turismo® 7") == "gran turismo 7"
    assert normalize_title("OXENFREE II: Lost Signals PS4 & PS5") == "oxenfree ii lost signals"
    assert normalize_title("CONTROL Resonant Digital Deluxe Edition") == "control resonant"


def test_score_is_symmetric():
    a = score_titles("Hi-Fi RUSH", "Hi-Fi Rush Deluxe Edition")
    b = score_titles("Hi-Fi Rush Deluxe Edition", "Hi-Fi RUSH")
    assert a == b


def test_empty_titles_score_zero():
    assert score_titles("", "Anything") == 0.0
    assert score_titles("Anything", "") == 0.0


def test_best_match_refuses_and_still_reports_the_near_miss():
    """A refusal must say what it almost matched, so it can be audited."""
    match = best_match("Max Payne", ["Mad Max", "Payday 2"])
    assert match.matched is None
    assert match.ok is False
    assert match.best == "Mad Max"  # visible, but refused
    assert 0 < match.confidence < MIN_CONFIDENCE


def test_best_match_picks_the_strongest_candidate():
    match = best_match(
        "Hi-Fi RUSH", ["Hi-Fi Rush", "Hi-Fi Rush: Arcade Challenge", "Mad Max"]
    )
    assert match.ok
    assert match.matched == "Hi-Fi Rush"
    assert match.confidence == 1.0


def test_best_match_reads_titles_through_key():
    candidates = [{"name": "Gran Turismo 7"}, {"name": "Gran Turismo Sport"}]
    match = best_match("Gran Turismo® 7", candidates, key=lambda c: c["name"])
    assert match.ok
    assert match.payload["name"] == "Gran Turismo 7"


def test_best_match_on_empty_candidates_refuses():
    match = best_match("Anything", [])
    assert match.ok is False
    assert match.confidence == 0.0
