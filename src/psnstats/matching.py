"""Title matching for third-party enrichment, with a confidence gate.

Neither HowLongToBeat nor IGDB knows PlayStation product IDs, so enrichment has
to match on the game's *name*. Naive matching is actively dangerous here: token
overlap alone pairs "Max Payne" with "Mad Max" and "The Sinking City 2" with
"RoboCop: Rogue City". Both are confidently wrong, and both would be presented
in the same voice as a correct result.

So every match carries the name it actually matched and a confidence, and
anything under :data:`MIN_CONFIDENCE` is returned as *unmatched* rather than
guessed. A missing answer is recoverable; a wrong one quietly poisons a verdict.

Pure module: no network, no I/O.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher

__all__ = ["MIN_CONFIDENCE", "Match", "normalize_title", "score_titles", "best_match"]

# Tuned against known-bad pairs (see tests/test_matching.py).
# Raising this drops recall; lowering it lets "Mad Max" back in.
MIN_CONFIDENCE = 0.82

# Store furniture that is never part of the game's name.
_EDITION_NOISE = re.compile(
    r"\b("
    r"digital|deluxe|ultimate|standard|premium|gold|silver|bronze|collector'?s?|"
    r"complete|definitive|remastered|remaster|goty|game of the year|anniversary|"
    r"edition|bundle|pack|ps4|ps5|ps4™|ps5™|playstation|"
    r"cross-?gen|next-?gen|full game|trial|demo|beta"
    r")\b",
    re.I,
)
_PUNCT = re.compile(r"[^\w\s]", re.UNICODE)
_SPACE = re.compile(r"\s+")
# Connectors that are only ever noise at the start or end of a title.
_EDGE_CONNECTORS = frozenset({"and", "or", "of", "for", "with", "the", "a", "in"})
# Trailing roman numerals / digits are meaningful ("Oxenfree II" != "Oxenfree"),
# so they are deliberately NOT stripped.


def normalize_title(title: str) -> str:
    """Lowercase, strip trademark marks, accents, edition noise and punctuation."""
    if not title:
        return ""
    # Trademark marks MUST go before NFKD: that normalization expands U+2122
    # into the literal letters "TM", which then survive as part of the word
    # ("Yotei™" -> "yoteitm") and make the title unsearchable.
    text = title.replace("™", " ").replace("®", " ").replace("©", " ").replace("℠", " ")
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.replace("&", " and ")
    text = _PUNCT.sub(" ", text)
    text = _EDITION_NOISE.sub(" ", text)
    text = _SPACE.sub(" ", text).strip().lower()
    # Stripping noise can strand the connector that joined it: "PS4 & PS5"
    # becomes "and". Only edge connectors are dropped, so the meaningful "and"
    # inside "Ratchet and Clank" survives.
    tokens = text.split()
    while tokens and tokens[0] in _EDGE_CONNECTORS:
        tokens.pop(0)
    while tokens and tokens[-1] in _EDGE_CONNECTORS:
        tokens.pop()
    return " ".join(tokens)


def _tokens(text: str) -> set[str]:
    return {t for t in text.split() if t}


def score_titles(query: str, candidate: str) -> float:
    """Confidence in [0, 1] that two store titles name the same game.

    Blends token overlap with character-sequence similarity. Neither alone is
    enough: token overlap calls "Max Payne"/"Mad Max" a half-match, and sequence
    similarity alone rewards short strings that merely look alike.
    """
    a, b = normalize_title(query), normalize_title(candidate)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0

    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return 0.0
    overlap = len(ta & tb)
    # Dice coefficient over token sets: symmetric, and unlike a containment
    # ratio it does not score a one-word query against a long title as perfect.
    dice = 2 * overlap / (len(ta) + len(tb))
    seq = SequenceMatcher(None, a, b).ratio()

    score = 0.6 * dice + 0.4 * seq
    # A leading-token mismatch is the signature of the dangerous false positive
    # ("mad max" vs "max payne" share a token but start differently), so a
    # partial match that does not agree on the first word is penalized hard.
    first_a, first_b = a.split()[0], b.split()[0]
    if first_a != first_b and dice < 1.0:
        score *= 0.75
    return round(min(score, 1.0), 4)


@dataclass(frozen=True)
class Match:
    """One resolved (or refused) title match.

    ``matched`` is None when nothing cleared :data:`MIN_CONFIDENCE`; ``best``
    still reports what came closest so a human can see why it was refused.
    """

    query: str
    matched: str | None
    confidence: float
    payload: object = None
    best: str | None = None

    @property
    def ok(self) -> bool:
        return self.matched is not None


def best_match(query: str, candidates, key=None, threshold: float | None = None) -> Match:
    """Pick the best candidate for ``query``, or refuse.

    ``candidates`` is any iterable; ``key`` extracts the comparable title from a
    candidate (defaults to the candidate itself).
    """
    limit = MIN_CONFIDENCE if threshold is None else threshold
    getter = key or (lambda c: c)
    best_obj, best_title, best_score = None, None, 0.0
    for candidate in candidates:
        title = getter(candidate)
        score = score_titles(query, title)
        if score > best_score:
            best_obj, best_title, best_score = candidate, title, score
    if best_score >= limit:
        return Match(query, best_title, best_score, best_obj, best_title)
    return Match(query, None, best_score, None, best_title)
