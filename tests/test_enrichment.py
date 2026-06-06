import json

from music_search.archive_client import ArchiveItem
from music_search.enrichment import CachedResponse, MusicBrainzEnricher, _normalize_query_artist, _query_title_variants, clean_query_text
from music_search.index import ArchiveIndex
from music_search.models import FileRecord, ItemRecord


class FakeMusicBrainzClient:
    def __init__(self, search_payload: dict[str, object], detail_payload: dict[str, object] | None = None) -> None:
        self.search_payload = search_payload
        self.detail_payload = detail_payload or search_payload
        self.cache_hits = 0
        self.live_requests = 1 + (1 if detail_payload else 0)
        self.search_calls: list[tuple[str | None, str, str | None]] = []

    def search_releases(self, *, artist: str | None, title: str, year: str | None) -> CachedResponse:
        self.search_calls.append((artist, title, year))
        return CachedResponse(
            payload=self.search_payload,
            cache_key="search-cache",
            endpoint="/ws/2/release?query=test",
            from_cache=False,
        )

    def lookup_release(self, release_id: str) -> CachedResponse:
        return CachedResponse(
            payload=self.detail_payload,
            cache_key=f"lookup-{release_id}",
            endpoint=f"/ws/2/release/{release_id}",
            from_cache=False,
        )


def _flac_file(identifier: str, name: str, size: int = 123) -> FileRecord:
    return FileRecord(
        identifier=identifier,
        name=name,
        source="original",
        format="Flac",
        size=size,
        md5=None,
        sha1=None,
        original=f"{identifier}.torrent",
        file_json="{}",
    )


def _archive_item(identifier: str, file_name: str) -> ArchiveItem:
    return ArchiveItem(
        item=ItemRecord(
            identifier=identifier,
            title="FLAC 01",
            creator="Someone",
            date="2023-12-04 00:00:00",
            collection="opensource_audio",
            mediatype="audio",
            metadata_json=json.dumps({"description": "local test item"}),
            fetched_at="2026-01-01T00:00:00+00:00",
        ),
        files=[_flac_file(identifier, file_name)],
        manifest_names=[file_name],
    )


def test_clean_query_text_strips_common_release_noise():
    assert clean_query_text("Magic Numbers [FLAC] {TIP.World - TIPWCD38} (2014)") == "Magic Numbers"


def test_clean_query_text_strips_residual_cd_web_fragments():
    cases = [
        ("10 Years - (how to live) AS GHOSTS - 2017 [CD - FLAC]", "10 Years - how to live AS GHOSTS"),
        ("1200 Micrograms - 1200 Mic's [TIPR09] [2013] [WEB] [FLAC]", "1200 Micrograms - 1200 Mic's"),
        ("1200 Micrograms - 1200 Micrograms (2002) [CD-FLAC]", "1200 Micrograms - 1200 Micrograms"),
        ("1200 Micrograms - 96% [TIPRS04] [2012] [WEB] [FLAC]", "1200 Micrograms - 96%"),
        ("1971 - Howard Wales & Jerry Garcia - Hooteroll (CD) (FLAC)", "Howard Wales & Jerry Garcia - Hooteroll"),
    ]
    for raw, expected in cases:
        assert clean_query_text(raw) == expected


def test_query_title_variants_strip_soundtrack_noise_and_catalog_suffix():
    assert _query_title_variants("Spider-Man- Into the Spider-Verse SDTK - B0029536-02") == [
        "Spider-Man- Into the Spider-Verse SDTK - B0029536-02",
        "Spider-Man- Into the Spider-Verse SDTK",
        "Spider-Man- Into the Spider-Verse - B0029536-02",
        "Spider-Man- Into the Spider-Verse",
        "Spider-Man: Into the Spider-Verse SDTK - B0029536-02",
        "Spider-Man: Into the Spider-Verse SDTK",
        "Spider-Man: Into the Spider-Verse - B0029536-02",
        "Spider-Man: Into the Spider-Verse",
    ]


def test_normalize_query_artist_expands_various_artists_aliases():
    assert _normalize_query_artist("VA") == "Various Artists"
    assert _normalize_query_artist("Various Artists") == "Various Artists"


class DummyEnricher(MusicBrainzEnricher):
    def __init__(self, outcomes):
        self._outcomes = outcomes
        self.client = type("C", (), {"cache_hits": 0, "live_requests": 0})()
        self.index = None
        self.min_confidence = 0.8
        self.possible_threshold = 0.4

    def enrich_album(self, row):
        return self._outcomes.pop(0)


def test_enrich_batch_counts_possible_match_separately():
    from music_search.enrichment import EnrichmentOutcome

    outcomes = [
        EnrichmentOutcome("id1", "p", "matched", 0.9, "x", None, "t"),
        EnrichmentOutcome("id2", "p", "possible_match", 0.5, "x", None, "t"),
        EnrichmentOutcome("id3", "p", "no_match", 0.1, "x", None, "t"),
        EnrichmentOutcome("id4", "p", "error", 0.0, "x", None, "t"),
    ]

    enricher = DummyEnricher(outcomes.copy())

    class R(dict):
        pass

    enricher.index = type("I", (), {"list_albums_for_enrichment": lambda *a, **k: [R() for _ in outcomes]})()

    result = enricher.enrich_batch(limit=10)

    assert result.matched == 1
    assert result.possible_match == 1
    assert result.no_match == 1
    assert result.errors == 1


def test_possible_match_path_stores_candidate(monkeypatch):
    from music_search.enrichment import EnrichmentOutcome

    # force scoring into possible_match range
    def fake_score(**kwargs):
        return (0.5, "fake")

    monkeypatch.setattr("music_search.enrichment._candidate_score", lambda **k: (0.5, "fake"))

    payload = {
        "releases": [
            {
                "id": "r1",
                "title": "Ritualism EP",
                "artist-credit": [{"name": "1200 Micrograms"}],
            }
        ]
    }

    client = FakeMusicBrainzClient(payload)
    index = ArchiveIndex(":memory:")

    # insert via helper to satisfy schema
    index.upsert_item(_archive_item("id1", "1200 Micrograms - Ritualism EP/01.flac"))

    enricher = MusicBrainzEnricher(index, client, min_confidence=0.8)

    row = index.conn.execute("SELECT * FROM albums").fetchone()
    outcome = enricher.enrich_album(row)

    assert outcome.match_state == "possible_match"
    assert outcome.release_id == "r1"
    assert outcome.canonical_title == "Ritualism EP"

def test_musicbrainz_enrichment_persists_match_and_skips_already_enriched(tmp_path):
    db = tmp_path / "index.sqlite"
    index = ArchiveIndex(db)
    index.upsert_item(_archive_item("redtopia-flac-01", "Redtopia FLAC 01/112 - Room 112 (1998) CD FLAC/01 - Intro.flac"))

    search_payload = {
        "releases": [
            {
                "id": "release-1",
                "title": "Room 112",
                "date": "1998-10-27",
                "country": "US",
                "status": "Official",
                "release-group": {"id": "rg-1", "primary-type": "Album"},
                "artist-credit": [{"name": "112", "artist": {"id": "artist-1", "name": "112"}}],
            }
        ]
    }
    detail_payload = {
        **search_payload["releases"][0],
        "label-info": [{"label": {"name": "Bad Boy Entertainment"}}],
    }
    enricher = MusicBrainzEnricher(index, FakeMusicBrainzClient(search_payload, detail_payload), min_confidence=0.70)

    first_run = enricher.enrich_batch(limit=5)

    assert first_run.matched == 1
    row = index.get_album_enrichment("redtopia-flac-01", "112 - Room 112 (1998) CD FLAC")
    assert row is not None
    assert row["match_state"] == "matched"
    assert row["query_title"] == "Room 112"
    assert row["canonical_title"] == "Room 112"
    assert row["canonical_artist"] == "112"
    assert row["release_id"] == "release-1"
    assert row["label"] == "Bad Boy Entertainment"

    second_run = enricher.enrich_batch(limit=5)
    assert second_run.outcomes == []
    index.close()


def test_musicbrainz_enrichment_persists_no_match_payload(tmp_path):
    db = tmp_path / "index.sqlite"
    index = ArchiveIndex(db)
    index.upsert_item(_archive_item("redtopia-flac-02", "Redtopia FLAC 02/10cc - Live In Concert - Volume One - 1995 (QED)/01 - Intro.flac"))

    search_payload = {
        "releases": [
            {
                "id": "other-release",
                "title": "Totally Different Album",
                "date": "2001-01-01",
                "artist-credit": [{"name": "Another Artist", "artist": {"id": "artist-x", "name": "Another Artist"}}],
            }
        ]
    }
    enricher = MusicBrainzEnricher(index, FakeMusicBrainzClient(search_payload), min_confidence=0.90)

    result = enricher.enrich_batch(limit=5)

    assert result.no_match == 1
    row = index.get_album_enrichment("redtopia-flac-02", "10cc - Live In Concert - Volume One - 1995 (QED)")
    assert row is not None
    assert row["match_state"] == "no_match"
    assert json.loads(row["raw_json"])["releases"][0]["id"] == "other-release"
    index.close()


def test_musicbrainz_enrichment_normalizes_various_artists_queries(tmp_path):
    db = tmp_path / "index.sqlite"
    index = ArchiveIndex(db)
    index.upsert_item(
        _archive_item(
            "redtopia-flac-10",
            "Redtopia FLAC 10/VA - Spider-Man- Into the Spider-Verse SDTK [2018 - B0029536-02]/01 - What's Up Danger.flac",
        )
    )

    search_payload = {
        "releases": [
            {
                "id": "release-spiderverse",
                "title": "Spider-Man: Into the Spider-Verse",
                "date": "2018-12-14",
                "country": "US",
                "status": "Official",
                "release-group": {"id": "rg-spiderverse", "primary-type": "Album", "secondary-types": ["Soundtrack"]},
                "artist-credit": [{"name": "Various Artists", "artist": {"id": "artist-va", "name": "Various Artists"}}],
            }
        ]
    }
    detail_payload = {
        **search_payload["releases"][0],
        "label-info": [{"label": {"name": "Republic Records"}}],
    }
    client = FakeMusicBrainzClient(search_payload, detail_payload)
    enricher = MusicBrainzEnricher(index, client, min_confidence=0.78)

    row = index.conn.execute("SELECT * FROM albums").fetchone()
    outcome = enricher.enrich_album(row)

    assert outcome.match_state == "matched"
    assert len(client.search_calls) == 1
    assert client.search_calls[0][0] == "Various Artists"
    assert client.search_calls[0][2] == "2018"
    assert "Spider-Man" in client.search_calls[0][1]
    stored = index.get_album_enrichment("redtopia-flac-10", "VA - Spider-Man- Into the Spider-Verse SDTK [2018 - B0029536-02]")
    assert stored is not None
    assert stored["query_artist"] == "Various Artists"
    assert stored["canonical_title"] == "Spider-Man: Into the Spider-Verse"
    index.close()
