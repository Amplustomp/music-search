import json

from music_search.archive_client import ArchiveItem
from music_search.gui_service import MusicSearchService
from music_search.index import ArchiveIndex
from music_search.models import FileRecord, ItemRecord


def _album_file(identifier: str, name: str, size: int) -> FileRecord:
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


def test_gui_service_exposes_search_summary_and_album_detail(tmp_path):
    db = tmp_path / "index.sqlite"
    index = ArchiveIndex(db)
    item = ArchiveItem(
        item=ItemRecord(
            identifier="redtopia-flac-08",
            title="Redtopia FLAC 08",
            creator="Various",
            date="2008-01-01",
            collection="opensource_audio",
            mediatype="audio",
            metadata_json=json.dumps({"subject": ["metal"]}),
            fetched_at="2026-01-01T00:00:00+00:00",
        ),
        files=[
            _album_file("redtopia-flac-08", "Redtopia FLAC 08/Saurom - Vida/01 - Cambia El Mundo.flac", 123),
            _album_file("redtopia-flac-08", "Redtopia FLAC 08/Saurom - Vida/02 - Noche De Halloween.flac", 456),
        ],
        manifest_names=[
            "Redtopia FLAC 08/Saurom - Vida/01 - Cambia El Mundo.flac",
            "Redtopia FLAC 08/Saurom - Vida/02 - Noche De Halloween.flac",
        ],
    )
    index.upsert_item(item)
    index.close()

    service = MusicSearchService(db)

    summary = service.get_summary()
    assert summary["counts"]["items"] == 1
    assert summary["counts"]["albums"] == 1

    search_payload = service.search(scope="album", query="saurom vida")
    assert len(search_payload["results"]) == 1
    assert search_payload["results"][0]["display_title"] == "Saurom - Vida"

    detail = service.get_album_detail("redtopia-flac-08", "Saurom - Vida")
    assert detail["album"]["identifier"] == "redtopia-flac-08"
    assert len(detail["files"]) == 2
    assert detail["manifest"][0]["kind"] == "metadata"
