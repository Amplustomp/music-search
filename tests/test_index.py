import json
import sqlite3

from music_search.archive_client import ArchiveItem
from music_search.index import ArchiveIndex
from music_search.models import FileRecord, ItemRecord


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


def _archive_item(
    identifier: str,
    *,
    title: str,
    creator: str | None = None,
    date: str = "2023-12-04 00:00:00",
    subjects: list[str] | None = None,
    files: list[FileRecord],
) -> ArchiveItem:
    return ArchiveItem(
        item=ItemRecord(
            identifier=identifier,
            title=title,
            creator=creator,
            date=date,
            collection="opensource_audio",
            mediatype="audio",
            metadata_json=json.dumps({"description": "local test item", "subject": subjects or []}),
            fetched_at="2026-01-01T00:00:00+00:00",
        ),
        files=files,
        manifest_names=[file.name for file in files],
    )


def test_index_round_trip(tmp_path):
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
            )
        ],
        manifest_names=["Redtopia FLAC 01/0.7/01 - 2012.flac"],
    )
    index.upsert_item(item)
    rows = index.search("redtopia")
    assert rows[0]["identifier"] == "redtopia-flac-01"
    album_rows = index.search_albums("0.7")
    assert album_rows[0]["album_path"] == "0.7"
    assert album_rows[0]["file_count"] == 1
    index.close()


from music_search.index import _parse_album_path


def test_parse_album_path_year_first():
    artist, title, year = _parse_album_path("1999 - Artist - Album")
    assert artist == "Artist"
    assert title == "Album"
    assert year == "1999"


def test_parse_album_path_with_noise():
    artist, title, year = _parse_album_path("Artist - Album [FLAC] (Reissue)")
    assert artist == "Artist"
    assert title == "Album"


def test_parse_album_path_year_title_noise():
    artist, title, year = _parse_album_path("1963 - Mingus Plays Piano - flac")
    assert artist is None
    assert title == "Mingus Plays Piano"


def test_existing_db_is_backfilled_with_album_rows(tmp_path):
    db = tmp_path / "index.sqlite"
    conn = sqlite3.connect(db)
    conn.executescript(
        """
        CREATE TABLE items (
          identifier TEXT PRIMARY KEY,
          title TEXT,
          creator TEXT,
          date TEXT,
          collection TEXT,
          mediatype TEXT,
          metadata_json TEXT NOT NULL,
          fetched_at TEXT NOT NULL,
          search_text TEXT NOT NULL DEFAULT ''
        );

        CREATE TABLE files (
          identifier TEXT NOT NULL,
          name TEXT NOT NULL,
          source TEXT,
          format TEXT,
          size INTEGER,
          md5 TEXT,
          sha1 TEXT,
          original TEXT,
          file_json TEXT NOT NULL,
          PRIMARY KEY (identifier, name)
        );
        """
    )
    conn.execute(
        """
        INSERT INTO items (identifier, title, creator, date, collection, mediatype, metadata_json, fetched_at, search_text)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "redtopia-flac-01",
            "FLAC 01",
            "Someone",
            "2023",
            "opensource_audio",
            "audio",
            "{}",
            "2026-01-01T00:00:00+00:00",
            "redtopia",
        ),
    )
    conn.execute(
        """
        INSERT INTO files (identifier, name, source, format, size, md5, sha1, original, file_json)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "redtopia-flac-01",
            "Redtopia FLAC 01/0.7/01 - 2012.flac",
            "original",
            "Flac",
            123,
            None,
            None,
            "Redtopia FLAC 01.torrent",
            "{}",
        ),
    )
    conn.commit()
    conn.close()

    index = ArchiveIndex(db)
    album_rows = index.search_albums("0.7")
    assert album_rows[0]["identifier"] == "redtopia-flac-01"
    assert index.get_album_files("redtopia-flac-01", "0.7")[0].album_path == "0.7"
    index.close()


def test_album_search_matches_normalized_phrase_and_extracted_fields(tmp_path):
    db = tmp_path / "index.sqlite"
    index = ArchiveIndex(db)
    index.upsert_item(
        _archive_item(
            "redtopia-flac-08",
            title="FLAC 08",
            subjects=["folk metal", "power metal"],
            files=[
                _flac_file("redtopia-flac-08", "Redtopia FLAC 08/Saurom - Vida/01 - Noche de Halloween.flac"),
                _flac_file("redtopia-flac-08", "Redtopia FLAC 08/Saurom - Vida/02 - El Pájaro Fantasma.flac"),
            ],
        )
    )

    rows = index.search_albums("Saurom Vida")

    assert rows
    assert rows[0]["album_path"] == "Saurom - Vida"
    assert rows[0]["album_artist"] == "Saurom"
    assert rows[0]["album_name"] == "Vida"
    assert rows[0]["score"] > 0

    genre_rows = index.search_albums("vida", filters={"genre": "metal"})
    assert genre_rows[0]["album_path"] == "Saurom - Vida"
    index.close()


def test_album_search_supports_field_filters_and_year_ranking(tmp_path):
    db = tmp_path / "index.sqlite"
    index = ArchiveIndex(db)
    index.upsert_item(
        _archive_item(
            "redtopia-flac-09",
            title="FLAC 09",
            files=[
                _flac_file("redtopia-flac-09", "Redtopia FLAC 09/Saurom - Vida - 2008/01 - El Principe.flac"),
                _flac_file("redtopia-flac-09", "Redtopia FLAC 09/Saurom - Sombras - 2010/01 - Noche de Rock.flac"),
            ],
        )
    )

    rows = index.search_albums("artist:saurom vida", filters={"year": "2008"})
    assert rows[0]["album_path"] == "Saurom - Vida - 2008"
    assert rows[0]["release_year"] == "2008"

    any_rows = index.search_albums("vida sombras", match="any")
    assert {row["album_path"] for row in any_rows} == {"Saurom - Vida - 2008", "Saurom - Sombras - 2010"}
    index.close()


def test_item_search_normalizes_accents_and_punctuation(tmp_path):
    db = tmp_path / "index.sqlite"
    index = ArchiveIndex(db)
    index.upsert_item(
        _archive_item(
            "archivo-01",
            title="Niño Cósmico",
            creator="Árbol Solar",
            date="2024-03-02",
            files=[_flac_file("archivo-01", "Archivo/Niño Cósmico/01 - Intro.flac")],
        )
    )

    rows = index.search("nino cosmico", filters={"artist": "arbol"})
    assert rows[0]["identifier"] == "archivo-01"
    assert rows[0]["score"] > 0
    index.close()


def test_album_search_finds_tokens_in_normalized_search_text(tmp_path):
    """Regression: tokens in normalized_search_text should be found even if not in title/artist.

    The fast search path must preserve recall for metadata/file/genre tokens that appear
    in the aggregate normalized_search_text but not in the indexed title/artist fields.
    """
    db = tmp_path / "index.sqlite"
    index = ArchiveIndex(db)
    # Album: title/artist don't contain "halloween" or "metal", but file names do
    index.upsert_item(
        _archive_item(
            "test-item-01",
            title="Rock Collection",
            creator="Various Artists",
            subjects=["metal", "hard rock"],
            files=[
                _flac_file("test-item-01", "Rock Collection/Vol 1/01 - Halloween Night.flac"),
                _flac_file("test-item-01", "Rock Collection/Vol 1/02 - Metal Heart.flac"),
            ],
        )
    )

    # Token "halloween" appears in file name -> normalized_search_text
    halloween_rows = index.search_albums("halloween")
    assert halloween_rows, "Should find album by token in normalized_search_text"
    assert halloween_rows[0]["album_path"] == "Vol 1"

    # Token "metal" appears in subjects -> normalized_search_text
    metal_rows = index.search_albums("metal")
    assert metal_rows, "Should find album by genre/subject token"
    assert any(row["album_path"] == "Vol 1" for row in metal_rows)

    # match="any" should also work with these tokens
    any_rows = index.search_albums("halloween metal", match="any")
    assert any_rows, "Should find with match=any"
    paths = {row["album_path"] for row in any_rows}
    assert "Vol 1" in paths

    index.close()
