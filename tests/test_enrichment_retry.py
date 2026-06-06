from music_search.enrichment import MusicBrainzClient


class DummyIndex:
    def __init__(self):
        self.calls = []

    def get_musicbrainz_cache(self, key):
        return None

    def put_musicbrainz_cache(self, **kwargs):
        pass


class DummyClient(MusicBrainzClient):
    def __init__(self, responses):
        super().__init__(DummyIndex())
        self._responses = responses
        self._i = 0

    def _cached_json(self, path, params):
        payload = self._responses[self._i]
        self._i += 1
        return type("R", (), {"payload": payload})


def test_retry_fallback_sequence():
    responses = [
        {"releases": []},
        {"releases": []},
        {"releases": [{"id": "ok"}]},
    ]
    client = DummyClient(responses)
    resp = client.search_releases(artist="A", title="T", year="2000")
    assert resp.payload["releases"]


class SpiderVerseClient(MusicBrainzClient):
    def __init__(self):
        super().__init__(DummyIndex())
        self.queries = []

    def _cached_json(self, path, params):
        query = params["query"]
        self.queries.append(query)
        if 'artist:"Various Artists"' in query and 'release:"Spider-Man: Into the Spider-Verse"' in query:
            return type("R", (), {"payload": {"releases": [{"id": "spiderverse"}]}})
        return type("R", (), {"payload": {"releases": []}})


def test_retry_fallback_normalizes_soundtrack_queries():
    client = SpiderVerseClient()

    resp = client.search_releases(
        artist="VA",
        title="Spider-Man- Into the Spider-Verse SDTK - B0029536-02",
        year="2018",
    )

    assert resp.payload["releases"] == [{"id": "spiderverse"}]
    assert client.queries[0] == 'release:"Spider-Man- Into the Spider-Verse SDTK - B0029536-02" AND artist:"Various Artists" AND date:2018'
    assert any('release:"Spider-Man: Into the Spider-Verse" AND artist:"Various Artists" AND date:2018' == query for query in client.queries)
