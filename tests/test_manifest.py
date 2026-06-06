import json

from music_search.archive_client import ArchiveItem
from music_search.index import ArchiveIndex
from music_search.manifest import create_manifest
from music_search.models import FileRecord, ItemRecord


class StubClient:
    base_url = "https://archive.org"

    def fetch_item(self, identifier: str):
        raise AssertionError(f"unexpected network fetch for {identifier}")


def test_album_manifest_filters_to_requested_album(tmp_path):
    db = tmp_path / "index.sqlite"
    index = ArchiveIndex(db)
    item = ArchiveItem(
        item=ItemRecord(
            identifier="redtopia-flac-01",
            title="FLAC 01",
            creator="Someone",
            date="2023",
            collection="opensource_audio",
            mediatype="audio",
            metadata_json='{"description": "Part 1/11", "subject": ["flac"]}',
            fetched_at="2026-01-01T00:00:00+00:00",
        ),
        files=[
            FileRecord(
                identifier="redtopia-flac-01",
                name="Redtopia FLAC 01/0.7/01 - 2012.flac",
                source="original",
                format="Flac",
                size=123,
                md5=None,
                sha1=None,
                original="Redtopia FLAC 01.torrent",
                file_json="{}",
            ),
            FileRecord(
                identifier="redtopia-flac-01",
                name="Redtopia FLAC 01/0.8/02 - 2013.flac",
                source="original",
                format="Flac",
                size=456,
                md5=None,
                sha1=None,
                original="Redtopia FLAC 01.torrent",
                file_json="{}",
            ),
            FileRecord(
                identifier="redtopia-flac-01",
                name="Redtopia FLAC 01.torrent",
                source="original",
                format="Archive BitTorrent",
                size=789,
                md5=None,
                sha1=None,
                original=None,
                file_json="{}",
            ),
        ],
        manifest_names=[
            "Redtopia FLAC 01/0.7/01 - 2012.flac",
            "Redtopia FLAC 01/0.8/02 - 2013.flac",
        ],
    )
    index.upsert_item(item)

    payload = json.loads(
        create_manifest(
            ["redtopia-flac-01:0.7"],
            index,
            StubClient(),
            output_format="json",
            scope="album",
        )
    )
    names = [entry["name"] for entry in payload]

    assert names[:3] == [
        "redtopia-flac-01_meta.xml",
        "redtopia-flac-01_meta.sqlite",
        "redtopia-flac-01_files.xml",
    ]
    assert "Redtopia FLAC 01/0.7/01 - 2012.flac" in names
    assert "Redtopia FLAC 01/0.8/02 - 2013.flac" not in names
    assert "Redtopia FLAC 01.torrent" not in names

    index.close()


def test_album_manifest_accepts_search_target_when_file_album_paths_are_stale(tmp_path):
    db = tmp_path / "index.sqlite"
    index = ArchiveIndex(db)
    item = ArchiveItem(
        item=ItemRecord(
            identifier="redtopia-flac-08",
            title="FLAC 08",
            creator="Someone",
            date="2023",
            collection="opensource_audio",
            mediatype="audio",
            metadata_json='{"description": "Part 8/11", "subject": ["flac"]}',
            fetched_at="2026-01-01T00:00:00+00:00",
        ),
        files=[
            FileRecord(
                identifier="redtopia-flac-08",
                name="Redtopia FLAC 08/Saurom - Vida/01 - Noche de Halloween.flac",
                source="original",
                format="Flac",
                size=123,
                md5=None,
                sha1=None,
                original="Redtopia FLAC 08.torrent",
                file_json="{}",
            ),
            FileRecord(
                identifier="redtopia-flac-08",
                name="Redtopia FLAC 08/Saurom - Vida/02 - El Pajaro Fantasma.flac",
                source="original",
                format="Flac",
                size=456,
                md5=None,
                sha1=None,
                original="Redtopia FLAC 08.torrent",
                file_json="{}",
            ),
            FileRecord(
                identifier="redtopia-flac-08",
                name="Redtopia FLAC 08.torrent",
                source="original",
                format="Archive BitTorrent",
                size=789,
                md5=None,
                sha1=None,
                original=None,
                file_json="{}",
            ),
        ],
        manifest_names=[
            "Redtopia FLAC 08/Saurom - Vida/01 - Noche de Halloween.flac",
            "Redtopia FLAC 08/Saurom - Vida/02 - El Pajaro Fantasma.flac",
        ],
    )
    index.upsert_item(item)
    with index.conn:
        index.conn.execute(
            "UPDATE files SET album_path = ? WHERE identifier = ? AND album_path IS NOT NULL",
            ("Redtopia FLAC 08", "redtopia-flac-08"),
        )

    payload = json.loads(
        create_manifest(
            ["redtopia-flac-08:Saurom - Vida"],
            index,
            StubClient(),
            output_format="json",
            scope="album",
        )
    )
    names = [entry["name"] for entry in payload]

    assert "Redtopia FLAC 08/Saurom - Vida/01 - Noche de Halloween.flac" in names
    assert "Redtopia FLAC 08/Saurom - Vida/02 - El Pajaro Fantasma.flac" in names
    assert "Redtopia FLAC 08.torrent" not in names

    index.close()
