from music_search.cli import main


def test_search_on_empty_db_reports_empty(monkeypatch, tmp_path):
    db = tmp_path / "empty.sqlite"
    result = main(["search", "test", "--db", str(db)])
    assert result == 1


def test_enrich_on_empty_db_reports_empty(monkeypatch, tmp_path):
    db = tmp_path / "empty.sqlite"
    result = main(["enrich-musicbrainz", "--db", str(db), "--limit", "1"])
    assert result == 1


def test_manifest_on_empty_db_reports_empty(monkeypatch, tmp_path):
    db = tmp_path / "empty.sqlite"
    result = main(["manifest", "some-identifier:some-path", "--db", str(db)])
    assert result == 1


def test_download_on_empty_db_reports_empty(monkeypatch, tmp_path):
    db = tmp_path / "empty.sqlite"
    result = main(["download", "some-identifier:some-path", "--db", str(db)])
    assert result == 1
