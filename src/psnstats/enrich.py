"""Third-party enrichment: how long a game takes, and what kind of game it is.

Sony's wishlist gives a name, a price and a platform. It does not say a game is
a 60-hour RPG, which is the fact a "will you actually finish this" verdict turns
on. Two sources fill that in, both matched by *title* because neither knows
PlayStation product IDs:

* **IGDB** (`game_time_to_beats` + genres). Official, free, stdlib-only: a Twitch
  client-credentials token and plain HTTPS. Set ``IGDB_CLIENT_ID`` and
  ``IGDB_CLIENT_SECRET``.
* **HowLongToBeat** via the ``howlongtobeatpy`` package. No key, but it is a
  scraper of an unofficial site and it does break when HLTB changes their
  markup, so it is an **optional extra** (``pip install awesome-psnstats[hltb]``)
  rather than a dependency of the core tool.

Every result goes through :mod:`psnstats.matching`, so a title that cannot be
matched confidently comes back unmatched rather than wrong. See that module for
why that gate is not optional here.

The two sources are **not** interchangeable. HLTB has playtime for more games,
and IGDB carries genres, which HLTB does not have at all. Hence
:func:`merge_enrichments`: hours from HLTB with IGDB as fallback, genres from
IGDB.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from .matching import best_match, normalize_title

__all__ = [
    "Enrichment",
    "EnrichmentError",
    "IGDBClient",
    "HLTBClient",
    "available_sources",
    "build_clients",
    "merge_enrichments",
    "enrich_titles",
    "load_cache",
    "save_cache",
    "worth_caching",
    "SCHEMA_VERSION",
]

IGDB_TOKEN_URL = "https://id.twitch.tv/oauth2/token"
IGDB_API = "https://api.igdb.com/v4"
IGDB_MIN_INTERVAL = 0.26  # documented limit is 4 requests/second

USER_AGENT = "psnstats (+https://github.com/t3chnaztea/awesome-psnstats)"


# Mirrors the NPSSO file convention: two lines, id then secret, chmod 600.
# Precedence is explicit args > environment > this file, so CI can override it.
DEFAULT_IGDB_FILE = Path.home() / ".config" / "psnstats" / "igdb"


class EnrichmentError(Exception):
    """Enrichment could not run at all (bad credentials, source unavailable)."""


def _read_igdb_file(path: Path | None = None) -> tuple[str, str]:
    """Read ``client_id`` / ``client_secret`` from the credentials file.

    Unreadable or malformed is not an error here: the caller falls through to
    "not configured" and prints the setup instructions instead of a traceback.
    """
    target = path or DEFAULT_IGDB_FILE
    try:
        lines = [ln.strip() for ln in target.read_text(encoding="utf-8").splitlines()]
    except OSError:
        return "", ""
    values = [ln for ln in lines if ln and not ln.startswith("#")]
    if len(values) >= 2:
        return values[0], values[1]
    return (values[0], "") if values else ("", "")


@dataclass
class Enrichment:
    """What a source could tell us about one wishlist title.

    ``matched_title`` and ``confidence`` are always populated so a reader can
    audit the join. When ``matched_title`` is None nothing cleared the gate and
    every data field stays None: a refusal, not a guess.
    """

    source: str
    query: str
    matched_title: str | None = None
    confidence: float = 0.0
    hours_main: float | None = None
    hours_extra: float | None = None
    hours_complete: float | None = None
    genres: list[str] = field(default_factory=list)
    url: str = ""

    @property
    def ok(self) -> bool:
        return self.matched_title is not None


def _http_json(url, data=None, headers=None, method=None, timeout=20):
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("User-Agent", USER_AGENT)
    req.add_header("Accept", "application/json")
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:200]
        raise EnrichmentError(f"HTTP {exc.code} from {urllib.parse.urlsplit(url).netloc}: {detail}") from exc
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise EnrichmentError(f"request to {urllib.parse.urlsplit(url).netloc} failed: {exc}") from exc


class IGDBClient:
    """IGDB v4. Auth is Twitch client-credentials; queries are APIcalypse."""

    def __init__(self, client_id=None, client_secret=None, transport=None, sleeper=time.sleep):
        file_id, file_secret = ("", "") if (client_id and client_secret) else _read_igdb_file()
        self.client_id = client_id or os.environ.get("IGDB_CLIENT_ID", "") or file_id
        self.client_secret = (
            client_secret or os.environ.get("IGDB_CLIENT_SECRET", "") or file_secret
        )
        self._transport = transport or _http_json
        self._sleep = sleeper
        self._token = None
        self._last_call = 0.0

    @property
    def configured(self) -> bool:
        return bool(self.client_id and self.client_secret)

    def authenticate(self) -> str:
        if not self.configured:
            raise EnrichmentError(
                "IGDB needs a client id and secret. Register an application at "
                "https://dev.twitch.tv/console/apps (Confidential client), then either "
                f"write two lines (id, secret) to {DEFAULT_IGDB_FILE} and chmod 600 it, "
                "or set IGDB_CLIENT_ID and IGDB_CLIENT_SECRET."
            )
        if self._token:
            return self._token
        params = urllib.parse.urlencode(
            {
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "grant_type": "client_credentials",
            }
        )
        payload = self._transport(f"{IGDB_TOKEN_URL}?{params}", method="POST")
        token = (payload or {}).get("access_token")
        if not token:
            raise EnrichmentError("IGDB auth returned no access_token")
        self._token = token
        return token

    def _query(self, endpoint: str, body: str):
        """One paced APIcalypse call. IGDB allows 4 requests/second."""
        token = self.authenticate()
        elapsed = time.monotonic() - self._last_call
        if elapsed < IGDB_MIN_INTERVAL:
            self._sleep(IGDB_MIN_INTERVAL - elapsed)
        self._last_call = time.monotonic()
        return self._transport(
            f"{IGDB_API}/{endpoint}",
            data=body.encode("utf-8"),
            headers={"Client-ID": self.client_id, "Authorization": f"Bearer {token}"},
            method="POST",
        )

    @staticmethod
    def _hours(seconds):
        """IGDB reports time-to-beat in seconds; None and 0 both mean unknown."""
        if not seconds:
            return None
        return round(seconds / 3600, 1)

    def enrich(self, title: str) -> Enrichment:
        """Resolve one store title to IGDB length + genres, or refuse."""
        # Search with the normalized title: store decoration ("Gran Turismo® 7",
        # "... PS4 & PS5") makes both sources return zero results.
        safe = normalize_title(title).replace('"', " ").strip()
        if not safe:
            return Enrichment("igdb", title)
        # version_parent = null excludes the store's own edition variants, which
        # would otherwise crowd out the base game we actually want.
        games = self._query(
            "games",
            f'search "{safe}"; fields name,genres.name,version_parent; '
            f"where version_parent = null; limit 15;",
        ) or []
        match = best_match(title, games, key=lambda g: g.get("name", ""))
        result = Enrichment("igdb", title, confidence=match.confidence)
        if not match.ok:
            return result

        game = match.payload
        result.matched_title = match.matched
        result.genres = [g["name"] for g in (game.get("genres") or []) if g.get("name")]
        result.url = f"https://www.igdb.com/games/{game.get('id', '')}"

        ttb = self._query(
            "game_time_to_beats",
            f"fields hastily,normally,completely; where game_id = {int(game['id'])};",
        ) or []
        if ttb:
            row = ttb[0]
            # IGDB documents "hastily" as credits without notable side content and
            # "normally" as mixing in some extras: HLTB's main and main+extra.
            result.hours_main = self._hours(row.get("hastily"))
            result.hours_extra = self._hours(row.get("normally"))
            result.hours_complete = self._hours(row.get("completely"))
        return result


class HLTBClient:
    """HowLongToBeat via the optional ``howlongtobeatpy`` package."""

    def __init__(self, searcher=None):
        self._searcher = searcher

    @property
    def configured(self) -> bool:
        if self._searcher is not None:
            return True
        try:
            import howlongtobeatpy  # noqa: F401
        except ImportError:
            return False
        return True

    def _search(self, title: str):
        if self._searcher is not None:
            return self._searcher(title)
        try:
            from howlongtobeatpy import HowLongToBeat
        except ImportError as exc:  # pragma: no cover - exercised via configured
            raise EnrichmentError(
                "HowLongToBeat support needs the optional extra: "
                "pip install 'awesome-psnstats[hltb]'"
            ) from exc
        # Search normalized: HLTB returns ZERO results for store-decorated
        # titles ("Gran Turismo® 7", "... PS4 & PS5"), which reads as "no such
        # game" rather than "bad query".
        try:
            results = HowLongToBeat().search(normalize_title(title) or title)
        except Exception as exc:  # noqa: BLE001 - a scraper can fail in any way
            raise EnrichmentError(f"HowLongToBeat request failed: {exc}") from exc
        if results is None:  # the package's signal for a failed request
            raise EnrichmentError("HowLongToBeat request failed")
        return results

    def enrich(self, title: str) -> Enrichment:
        results = self._search(title) or []
        match = best_match(title, results, key=lambda r: getattr(r, "game_name", "") or "")
        result = Enrichment("hltb", title, confidence=match.confidence)
        if not match.ok:
            return result
        entry = match.payload
        result.matched_title = match.matched
        # howlongtobeatpy already reports hours.
        result.hours_main = getattr(entry, "main_story", None) or None
        result.hours_extra = getattr(entry, "main_extra", None) or None
        result.hours_complete = getattr(entry, "completionist", None) or None
        result.url = getattr(entry, "game_web_link", "") or ""
        return result


def available_sources(igdb=None, hltb=None) -> list[str]:
    """Which enrichment sources are usable right now, for a clear CLI message."""
    igdb = igdb if igdb is not None else IGDBClient()
    hltb = hltb if hltb is not None else HLTBClient()
    return [
        name
        for name, client in (("igdb", igdb), ("hltb", hltb))
        if client.configured
    ]


def build_clients(igdb=None, hltb=None) -> dict:
    """The configured clients, keyed by source name. Unconfigured ones drop out."""
    igdb = igdb if igdb is not None else IGDBClient()
    hltb = hltb if hltb is not None else HLTBClient()
    return {
        name: client
        for name, client in (("igdb", igdb), ("hltb", hltb))
        if client.configured
    }


# Bump when the shape of a merged row changes, so a stale cache is re-fetched
# instead of being read with the wrong schema.
SCHEMA_VERSION = 2

# Field ownership (see the module docstring). Each tuple is the source
# preference order for that field; the first source with a value wins.
_HOURS_SOURCES = ("hltb", "igdb")
_GENRE_SOURCES = ("igdb", "hltb")


def merge_enrichments(query: str, results) -> dict:
    """Combine per-source results into one row, by field rather than by source.

    Picking a single winning source would throw away the half each one is better
    at. ``hours_source`` records which source the hours actually came from so a
    reader is never guessing.
    """
    by_source = {r.source: r for r in results if r is not None}
    matched = {name: r for name, r in by_source.items() if r.ok}

    row = {
        "query": query,
        "schema": SCHEMA_VERSION,
        "sources": sorted(by_source),
        "matched_by": sorted(matched),
        "hours_main": None,
        "hours_extra": None,
        "hours_complete": None,
        "hours_source": "",
        "genres": [],
        "matched_title": "",
        "confidence": 0.0,
        "url": "",
    }

    for name in _HOURS_SOURCES:
        result = matched.get(name)
        if result is not None and result.hours_main is not None:
            row["hours_main"] = result.hours_main
            row["hours_extra"] = result.hours_extra
            row["hours_complete"] = result.hours_complete
            row["hours_source"] = name
            break

    for name in _GENRE_SOURCES:
        result = matched.get(name)
        if result is not None and result.genres:
            row["genres"] = list(result.genres)
            break

    # Identity comes from the most confident match, so the recorded title is the
    # one a human can check the join against.
    best = max(matched.values(), key=lambda r: r.confidence, default=None)
    if best is None:
        # Nothing cleared the gate: still report the closest confidence seen, so
        # a near-miss is visible rather than looking like "no such game".
        row["confidence"] = round(max((r.confidence for r in by_source.values()), default=0.0), 4)
        return row
    row["matched_title"] = best.matched_title or ""
    row["confidence"] = round(best.confidence, 4)
    row["url"] = best.url
    return row


def enrich_titles(pairs, clients=None, cache=None, on_progress=None, on_error=None) -> dict:
    """Enrich ``(key, title)`` pairs, reusing ``cache`` where it still applies.

    Hours and genres do not change the way prices do, so a cached row is reused
    indefinitely: enrichment is the expensive half of a run (two IGDB requests
    plus an HLTB scrape per title) and re-fetching it daily would hammer both
    sources for values that are already correct.

    A cached row is only reused when its schema and its ``query`` both still
    match and every configured source answered for it, so a renamed store title,
    a changed row shape, or a source that was down or not yet set up re-fetches
    itself. A source that errors mid-run is skipped for that title rather than
    aborting the run, and is reported through ``on_error(source, exc)``.
    """
    clients = build_clients() if clients is None else clients
    cache = cache or {}
    out: dict = {}
    pairs = list(pairs)
    for index, (key, title) in enumerate(pairs, start=1):
        cached = cache.get(key)
        if (
            isinstance(cached, dict)
            and cached.get("schema") == SCHEMA_VERSION
            and cached.get("query") == title
            and set(clients) <= set(cached.get("sources") or [])
        ):
            out[key] = cached
            if on_progress:
                on_progress(index, len(pairs), title, True)
            continue
        results = []
        for name, client in clients.items():
            try:
                results.append(client.enrich(title))
            except EnrichmentError as exc:
                if on_error:
                    on_error(name, exc)
        out[key] = merge_enrichments(title, results)
        if on_progress:
            on_progress(index, len(pairs), title, False)
    return out


def worth_caching(row: dict) -> bool:
    """Whether a merged row is worth persisting.

    Only rows that actually carry hours are kept. A title with no hours is
    usually one that has not shipped yet, and
    caching that emptiness would pin "unknown" in place long after release.
    Re-querying the handful of unknowns each run is cheap and self-healing.
    """
    return row.get("hours_main") is not None


def load_cache(path) -> dict:
    """Read a previously written enrichment file, or ``{}``.

    Mirrors :func:`psnstats.pricelog.load_history`: a missing or corrupt file is
    an empty cache, not a crash. Losing the cache costs one slow run; refusing
    to start costs the whole export.
    """
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    rows = payload.get("enrichment") if isinstance(payload, dict) else None
    return rows if isinstance(rows, dict) else {}


def save_cache(rows: dict, path) -> int:
    """Write the enrichment rows keyed by product id. Returns the row count."""
    payload = {"schema": SCHEMA_VERSION, "enrichment": rows}
    Path(path).write_text(
        json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False), encoding="utf-8"
    )
    return len(rows)
