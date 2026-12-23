"""Tests for IGDB / HowLongToBeat enrichment. Zero network: transports are fakes."""

from __future__ import annotations

import sys
import types

import pytest

from psnstats.enrich import (
    SCHEMA_VERSION,
    Enrichment,
    EnrichmentError,
    HLTBClient,
    IGDBClient,
    available_sources,
    build_clients,
    enrich_titles,
    load_cache,
    merge_enrichments,
    save_cache,
    worth_caching,
)


@pytest.fixture(autouse=True)
def no_ambient_credentials(monkeypatch, tmp_path):
    """Isolate from the developer's real IGDB credentials.

    Without this the suite reads ~/.config/psnstats/igdb and the
    "unconfigured" tests pass or fail depending on whose machine runs them.
    """
    monkeypatch.setattr("psnstats.enrich.DEFAULT_IGDB_FILE", tmp_path / "absent")
    monkeypatch.delenv("IGDB_CLIENT_ID", raising=False)
    monkeypatch.delenv("IGDB_CLIENT_SECRET", raising=False)


class FakeIGDB:
    """Records calls and replays canned IGDB responses."""

    def __init__(self, games=None, ttb=None, token="tok"):
        self.games = games if games is not None else []
        self.ttb = ttb if ttb is not None else []
        self.token = token
        self.calls = []

    def __call__(self, url, data=None, headers=None, method=None, timeout=20):
        self.calls.append((url, (data or b"").decode(), headers or {}))
        if "oauth2/token" in url:
            return {"access_token": self.token, "expires_in": 5000000}
        if url.endswith("/games"):
            return self.games
        if url.endswith("/game_time_to_beats"):
            return self.ttb
        raise AssertionError(f"unexpected url {url}")


def _client(**kw):
    fake = FakeIGDB(**kw)
    return IGDBClient("id", "secret", transport=fake, sleeper=lambda s: None), fake


# --- IGDB --------------------------------------------------------------------


def test_igdb_requires_credentials():
    client = IGDBClient("", "", transport=FakeIGDB())
    assert client.configured is False
    with pytest.raises(EnrichmentError, match="IGDB_CLIENT_ID"):
        client.authenticate()


def test_igdb_sends_client_id_and_bearer_token():
    client, fake = _client(games=[{"id": 7, "name": "Hi-Fi Rush"}], ttb=[])
    client.enrich("Hi-Fi RUSH")
    _, _, headers = fake.calls[1]
    assert headers["Client-ID"] == "id"
    assert headers["Authorization"] == "Bearer tok"


def test_igdb_token_is_fetched_once_and_reused():
    client, fake = _client(games=[{"id": 7, "name": "Hi-Fi Rush"}], ttb=[])
    client.enrich("Hi-Fi RUSH")
    client.enrich("Hi-Fi RUSH")
    assert sum("oauth2/token" in url for url, _, _ in fake.calls) == 1


def test_igdb_converts_seconds_to_hours():
    client, _ = _client(
        games=[{"id": 7, "name": "Hi-Fi Rush"}],
        ttb=[{"normally": 43200, "hastily": 28800, "completely": 90000, "count": 500}],
    )
    result = client.enrich("Hi-Fi RUSH")
    assert result.ok
    assert result.hours_main == 8.0  # hastily: credits, few extras
    assert result.hours_extra == 12.0  # normally: some extras mixed in
    assert result.hours_complete == 25.0


def test_igdb_zero_time_reads_as_unknown_not_zero_hours():
    client, _ = _client(
        games=[{"id": 7, "name": "Hi-Fi Rush"}],
        ttb=[{"normally": 0, "hastily": None, "completely": 3600}],
    )
    result = client.enrich("Hi-Fi RUSH")
    assert result.hours_main is None
    assert result.hours_extra is None
    assert result.hours_complete == 1.0


def test_igdb_excludes_store_edition_variants():
    """version_parent = null keeps editions from crowding out the base game."""
    client, fake = _client(games=[{"id": 7, "name": "Hi-Fi Rush"}])
    client.enrich("Hi-Fi RUSH")
    _, body, _ = fake.calls[1]
    assert "where version_parent = null" in body


def test_igdb_refuses_a_bad_match_and_skips_the_second_call():
    """A refused title must not spend a time-to-beat request."""
    client, fake = _client(games=[{"id": 1, "name": "Mad Max"}])
    result = client.enrich("Max Payne")
    assert result.ok is False
    assert result.matched_title is None
    assert result.hours_main is None
    assert not any(u.endswith("game_time_to_beats") for u, _, _ in fake.calls)


def test_igdb_collects_genres():
    client, _ = _client(
        games=[{"id": 7, "name": "Hi-Fi Rush", "genres": [{"name": "Music"}, {"name": "Platform"}]}],
        ttb=[],
    )
    assert client.enrich("Hi-Fi RUSH").genres == ["Music", "Platform"]


def test_igdb_missing_time_to_beat_row_is_not_an_error():
    client, _ = _client(games=[{"id": 7, "name": "Hi-Fi Rush"}], ttb=[])
    result = client.enrich("Hi-Fi RUSH")
    assert result.ok
    assert result.hours_main is None


def test_igdb_empty_title_makes_no_request():
    client, fake = _client()
    assert client.enrich("   ").ok is False
    assert fake.calls == []


def test_igdb_quotes_in_a_title_do_not_break_the_query():
    """An unescaped quote would corrupt the APIcalypse search literal."""
    client, fake = _client(games=[{"id": 3, "name": "Marvel's Spider-Man 2"}])
    client.enrich('Marvel"s Spider-Man 2')
    _, body, _ = fake.calls[1]
    assert body.count('"') == 2  # exactly the two wrapping the search term


# --- HowLongToBeat -----------------------------------------------------------


class FakeEntry:
    def __init__(self, name, main=None, extra=None, comp=None, link=""):
        self.game_name = name
        self.main_story = main
        self.main_extra = extra
        self.completionist = comp
        self.game_web_link = link


def test_hltb_maps_hours_straight_through():
    client = HLTBClient(searcher=lambda t: [FakeEntry("Hi-Fi Rush", 12.5, 16.0, 25.0, "u")])
    result = client.enrich("Hi-Fi RUSH")
    assert result.ok
    assert (result.hours_main, result.hours_extra, result.hours_complete) == (12.5, 16.0, 25.0)
    assert result.url == "u"


def test_hltb_refuses_a_bad_match():
    client = HLTBClient(searcher=lambda t: [FakeEntry("Mad Max", 20.0)])
    result = client.enrich("Max Payne")
    assert result.ok is False
    assert result.hours_main is None


def test_hltb_handles_no_results():
    client = HLTBClient(searcher=lambda t: [])
    assert client.enrich("Nothing At All").ok is False


def test_hltb_zero_hours_reads_as_unknown():
    client = HLTBClient(searcher=lambda t: [FakeEntry("Hi-Fi Rush", 0, 0, 25.0)])
    result = client.enrich("Hi-Fi Rush")
    assert result.hours_main is None
    assert result.hours_complete == 25.0


# --- source discovery --------------------------------------------------------


def test_available_sources_reports_only_usable_ones():
    igdb = IGDBClient("", "", transport=FakeIGDB())
    hltb = HLTBClient(searcher=lambda t: [])
    assert available_sources(igdb=igdb, hltb=hltb) == ["hltb"]
    igdb_ok = IGDBClient("a", "b", transport=FakeIGDB())
    assert available_sources(igdb=igdb_ok, hltb=hltb) == ["igdb", "hltb"]


def test_build_clients_drops_unconfigured_sources():
    clients = build_clients(
        igdb=IGDBClient("", "", transport=FakeIGDB()), hltb=HLTBClient(searcher=lambda t: [])
    )
    assert list(clients) == ["hltb"]


# --- merge policy ------------------------------------------------------------


def _enr(source, **kw):
    kw.setdefault("matched_title", "Hi-Fi Rush")
    kw.setdefault("confidence", 1.0)
    return Enrichment(source, "Hi-Fi RUSH", **kw)


def test_merge_prefers_hltb_hours_over_igdb():
    """HLTB covers more games, so it owns hours."""
    row = merge_enrichments(
        "Hi-Fi RUSH",
        [_enr("igdb", hours_main=13.3, genres=["Music"]), _enr("hltb", hours_main=11.2)],
    )
    assert row["hours_main"] == 11.2
    assert row["hours_source"] == "hltb"


def test_merge_falls_back_to_igdb_hours_when_hltb_has_none():
    row = merge_enrichments(
        "Hi-Fi RUSH", [_enr("igdb", hours_main=13.3), _enr("hltb", hours_main=None)]
    )
    assert row["hours_main"] == 13.3
    assert row["hours_source"] == "igdb"


def test_merge_takes_genres_from_igdb():
    """HLTB carries no genres at all, so IGDB is the only genre source."""
    row = merge_enrichments(
        "Hi-Fi RUSH",
        [_enr("igdb", genres=["Music", "Platform"]), _enr("hltb", hours_main=11.2)],
    )
    assert row["genres"] == ["Music", "Platform"]


def test_merge_does_not_mix_hours_fields_across_sources():
    """main/extra/complete must describe one game from one source, not a blend."""
    row = merge_enrichments(
        "Hi-Fi RUSH",
        [
            _enr("igdb", hours_main=13.3, hours_complete=40.0),
            _enr("hltb", hours_main=11.2, hours_complete=None),
        ],
    )
    assert (row["hours_main"], row["hours_complete"]) == (11.2, None)


def test_merge_of_two_refusals_reports_the_near_miss_confidence():
    row = merge_enrichments(
        "Max Payne",
        [
            Enrichment("igdb", "Max Payne", confidence=0.61),
            Enrichment("hltb", "Max Payne", confidence=0.55),
        ],
    )
    assert row["matched_title"] == ""
    assert row["hours_main"] is None
    assert row["confidence"] == 0.61  # visible, still refused
    assert row["matched_by"] == []


def test_merge_ignores_an_unmatched_source_that_carries_data():
    """A refused match must not donate hours to a title it did not identify."""
    row = merge_enrichments(
        "Hi-Fi RUSH",
        [Enrichment("hltb", "Hi-Fi RUSH", confidence=0.4, hours_main=99.0), _enr("igdb", hours_main=13.3)],
    )
    assert row["hours_main"] == 13.3
    assert row["matched_by"] == ["igdb"]


# --- orchestration and cache -------------------------------------------------


class RecordingClient:
    def __init__(self, source="igdb", hours=12.0, boom=False):
        self.source, self.hours, self.boom = source, hours, boom
        self.seen = []

    def enrich(self, title):
        self.seen.append(title)
        if self.boom:
            raise EnrichmentError("source down")
        return Enrichment(self.source, title, matched_title=title, confidence=1.0,
                          hours_main=self.hours)


def test_enrich_titles_keys_rows_by_the_supplied_key():
    client = RecordingClient()
    rows = enrich_titles([("PID1", "Hi-Fi RUSH")], clients={"igdb": client})
    assert list(rows) == ["PID1"]
    assert rows["PID1"]["hours_main"] == 12.0


def test_enrich_titles_reuses_cache_without_calling_the_source():
    client = RecordingClient()
    first = enrich_titles([("PID1", "Hi-Fi RUSH")], clients={"igdb": client})
    again = enrich_titles([("PID1", "Hi-Fi RUSH")], clients={"igdb": client}, cache=first)
    assert client.seen == ["Hi-Fi RUSH"]  # not called twice
    assert again["PID1"] == first["PID1"]


def test_a_renamed_title_invalidates_its_cached_row():
    client = RecordingClient()
    cache = enrich_titles([("PID1", "Hi-Fi RUSH")], clients={"igdb": client})
    enrich_titles([("PID1", "Hi-Fi RUSH: Arcade")], clients={"igdb": client}, cache=cache)
    assert client.seen == ["Hi-Fi RUSH", "Hi-Fi RUSH: Arcade"]


def test_a_stale_schema_invalidates_its_cached_row():
    client = RecordingClient()
    stale = {"PID1": {"query": "Hi-Fi RUSH", "schema": SCHEMA_VERSION - 1, "hours_main": 1.0}}
    enrich_titles([("PID1", "Hi-Fi RUSH")], clients={"igdb": client}, cache=stale)
    assert client.seen == ["Hi-Fi RUSH"]


def test_one_failing_source_does_not_sink_the_others():
    good, bad = RecordingClient("hltb", hours=11.2), RecordingClient("igdb", boom=True)
    rows = enrich_titles([("PID1", "Hi-Fi RUSH")], clients={"igdb": bad, "hltb": good})
    assert rows["PID1"]["hours_main"] == 11.2
    assert rows["PID1"]["matched_by"] == ["hltb"]


def test_a_failing_source_is_reported_not_swallowed():
    seen = []
    enrich_titles(
        [("PID1", "Hi-Fi RUSH")],
        clients={"igdb": RecordingClient("igdb", boom=True)},
        on_error=lambda source, exc: seen.append((source, str(exc))),
    )
    assert seen == [("igdb", "source down")]


def test_a_row_missing_a_source_is_refetched_once_that_source_works():
    """Otherwise one IGDB outage would pin blank genres in the cache forever."""
    good, bad = RecordingClient("hltb"), RecordingClient("igdb", boom=True)
    cache = enrich_titles([("PID1", "Hi-Fi RUSH")], clients={"igdb": bad, "hltb": good})
    fixed = RecordingClient("igdb")
    rows = enrich_titles(
        [("PID1", "Hi-Fi RUSH")], clients={"igdb": fixed, "hltb": good}, cache=cache
    )
    assert fixed.seen == ["Hi-Fi RUSH"]
    assert rows["PID1"]["sources"] == ["hltb", "igdb"]


@pytest.mark.parametrize("outcome", [None, ConnectionError("dropped")])
def test_hltb_request_failure_is_an_enrichment_error(monkeypatch, outcome):
    """The scraper raises or returns None on failure; neither may sink the run."""

    class FakeHLTB:
        def search(self, title):
            if outcome is not None:
                raise outcome
            return None

    module = types.SimpleNamespace(HowLongToBeat=FakeHLTB)
    monkeypatch.setitem(sys.modules, "howlongtobeatpy", module)
    with pytest.raises(EnrichmentError, match="HowLongToBeat request failed"):
        HLTBClient().enrich("Hi-Fi RUSH")


def test_progress_reports_whether_each_title_was_cached():
    client = RecordingClient()
    seen = []
    cache = enrich_titles([("PID1", "A")], clients={"igdb": client})
    enrich_titles(
        [("PID1", "A"), ("PID2", "B")],
        clients={"igdb": client},
        cache=cache,
        on_progress=lambda done, total, title, cached: seen.append((done, total, cached)),
    )
    assert seen == [(1, 2, True), (2, 2, False)]


def test_unknown_hours_are_not_cached_so_a_release_can_fill_them_in():
    """An unreleased game has no hours; caching that would pin it forever."""
    assert worth_caching({"hours_main": 12.0}) is True
    assert worth_caching({"hours_main": None, "genres": ["Shooter"]}) is False


def test_cache_round_trips_through_disk(tmp_path):
    path = tmp_path / "enrichment.json"
    rows = {"PID1": {"query": "Hi-Fi RUSH", "schema": SCHEMA_VERSION, "hours_main": 11.2}}
    save_cache(rows, path)
    assert load_cache(path) == rows


def test_a_corrupt_cache_reads_as_empty_not_fatal(tmp_path):
    """Losing the cache costs one slow run; crashing costs the whole export."""
    path = tmp_path / "enrichment.json"
    path.write_text("{not json")
    assert load_cache(path) == {}
    assert load_cache(tmp_path / "missing.json") == {}
