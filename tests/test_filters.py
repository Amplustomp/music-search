from music_search.filters import build_manifest_entries, is_original_flac
from music_search.models import FileRecord


def test_original_flac_filter():
    record = FileRecord(
        identifier="redtopia-flac-01",
        name="Redtopia FLAC 01/0.7/01 - 2012.flac",
        source="original",
        format="Flac",
        size=123,
        md5=None,
        sha1=None,
        original="Redtopia FLAC 01.torrent",
        file_json="{}",
    )
    assert is_original_flac(record)


def test_manifest_includes_metadata_and_flac():
    record = FileRecord(
        identifier="redtopia-flac-01",
        name="Redtopia FLAC 01/0.7/01 - 2012.flac",
        source="original",
        format="Flac",
        size=123,
        md5=None,
        sha1=None,
        original="Redtopia FLAC 01.torrent",
        file_json="{}",
    )
    entries = build_manifest_entries("redtopia-flac-01", [record], "https://archive.org")
    names = [entry.name for entry in entries]
    assert names[:3] == [
        "redtopia-flac-01_meta.xml",
        "redtopia-flac-01_meta.sqlite",
        "redtopia-flac-01_files.xml",
    ]
    assert "Redtopia FLAC 01/0.7/01 - 2012.flac" in names
