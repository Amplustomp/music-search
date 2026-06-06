from __future__ import annotations

import json
import re
import shlex
import sqlite3
import unicodedata
from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import Mapping

from .archive_client import ArchiveItem
from .filters import build_manifest_entries, is_original_flac
from .models import FileRecord


SCHEMA = """
PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS items (
  identifier TEXT PRIMARY KEY,
  title TEXT,
  creator TEXT,
  date TEXT,
  collection TEXT,
  mediatype TEXT,
  metadata_json TEXT NOT NULL,
  fetched_at TEXT NOT NULL,
  search_text TEXT NOT NULL DEFAULT '',
  normalized_title TEXT NOT NULL DEFAULT '',
  normalized_creator TEXT NOT NULL DEFAULT '',
  release_year TEXT NOT NULL DEFAULT '',
  normalized_search_text TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS files (
  identifier TEXT NOT NULL,
  name TEXT NOT NULL,
  source TEXT,
  format TEXT,
  size INTEGER,
  md5 TEXT,
  sha1 TEXT,
  original TEXT,
  file_json TEXT NOT NULL,
  album_path TEXT,
  PRIMARY KEY (identifier, name),
  FOREIGN KEY (identifier) REFERENCES items(identifier)
);

CREATE TABLE IF NOT EXISTS albums (
  identifier TEXT NOT NULL,
  album_path TEXT NOT NULL,
  album_title TEXT NOT NULL,
  item_title TEXT,
  creator TEXT,
  date TEXT,
  file_count INTEGER NOT NULL,
  total_size INTEGER NOT NULL,
  fetched_at TEXT NOT NULL,
  search_text TEXT NOT NULL DEFAULT '',
  album_artist TEXT,
  album_name TEXT,
  release_year TEXT NOT NULL DEFAULT '',
  normalized_album_path TEXT NOT NULL DEFAULT '',
  normalized_artist TEXT NOT NULL DEFAULT '',
  normalized_title TEXT NOT NULL DEFAULT '',
  normalized_search_text TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (identifier, album_path),
  FOREIGN KEY (identifier) REFERENCES items(identifier)
);

CREATE TABLE IF NOT EXISTS musicbrainz_cache (
  cache_key TEXT PRIMARY KEY,
  endpoint TEXT NOT NULL,
  response_json TEXT NOT NULL,
  fetched_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS album_enrichment (
  identifier TEXT NOT NULL,
  album_path TEXT NOT NULL,
  source TEXT NOT NULL,
  query_artist TEXT,
  query_title TEXT NOT NULL,
  query_year TEXT NOT NULL DEFAULT '',
  match_state TEXT NOT NULL,
  confidence_score REAL NOT NULL DEFAULT 0,
  confidence_source TEXT NOT NULL DEFAULT '',
  release_id TEXT,
  release_group_id TEXT,
  artist_id TEXT,
  canonical_title TEXT,
  canonical_artist TEXT,
  release_date TEXT,
  country TEXT,
  label TEXT,
  release_type TEXT,
  release_status TEXT,
  review_status TEXT NOT NULL DEFAULT 'pending',
  candidates_json TEXT,
  cache_key TEXT,
  raw_json TEXT,
  fetched_at TEXT NOT NULL,
  PRIMARY KEY (identifier, album_path),
  FOREIGN KEY (identifier, album_path) REFERENCES albums(identifier, album_path),
  FOREIGN KEY (cache_key) REFERENCES musicbrainz_cache(cache_key)
);

CREATE INDEX IF NOT EXISTS idx_items_title ON items(title);
CREATE INDEX IF NOT EXISTS idx_items_search_text ON items(search_text);
CREATE INDEX IF NOT EXISTS idx_files_identifier ON files(identifier);
CREATE INDEX IF NOT EXISTS idx_files_format ON files(format);
CREATE INDEX IF NOT EXISTS idx_albums_search_text ON albums(search_text);
CREATE INDEX IF NOT EXISTS idx_albums_title ON albums(album_title);
CREATE INDEX IF NOT EXISTS idx_musicbrainz_cache_fetched_at ON musicbrainz_cache(fetched_at);
CREATE INDEX IF NOT EXISTS idx_album_enrichment_source ON album_enrichment(source);
CREATE INDEX IF NOT EXISTS idx_album_enrichment_match_state ON album_enrichment(match_state);
CREATE INDEX IF NOT EXISTS idx_album_enrichment_release_id ON album_enrichment(release_id);

CREATE VIRTUAL TABLE IF NOT EXISTS albums_fts USING fts5(
  normalized_album_path,
  normalized_title,
  normalized_artist,
  normalized_search_text,
  tokenize='porter',
  content='',
  content_rowid='rowid'
);

CREATE VIRTUAL TABLE IF NOT EXISTS items_fts USING fts5(
  normalized_title,
  normalized_creator,
  normalized_search_text,
  tokenize='porter',
  content='',
  content_rowid='rowid'
);
"""

YEAR_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")
ITEM_FIELD_ALIASES = {
    "artist": "artist",
    "collection": "collection",
    "creator": "artist",
    "genre": "genre",
    "id": "identifier",
    "identifier": "identifier",
    "title": "title",
    "year": "year",
}
ALBUM_FIELD_ALIASES = {
    "artist": "artist",
    "creator": "artist",
    "genre": "genre",
    "id": "identifier",
    "identifier": "identifier",
    "path": "path",
    "title": "title",
    "year": "year",
}


@dataclass(slots=True)
class SearchPlan:
    phrase: str
    tokens: tuple[str, ...]
    filters: dict[str, tuple[str, ...]]
    match_all: bool


@dataclass(slots=True)
class ItemSearchData:
    search_text: str
    normalized_title: str
    normalized_creator: str
    release_year: str
    normalized_search_text: str


@dataclass(slots=True)
class AlbumSearchData:
    album_artist: str | None
    album_name: str | None
    release_year: str
    normalized_album_path: str
    normalized_artist: str
    normalized_title: str
    normalized_search_text: str
    search_text: str


class ArchiveIndex:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        self.init_schema()

    def close(self) -> None:
        self.conn.close()

    def init_schema(self) -> None:
        self.conn.executescript(SCHEMA)
        self._ensure_column("files", "album_path", "TEXT")
        self._ensure_column("items", "normalized_title", "TEXT NOT NULL DEFAULT ''")
        self._ensure_column("items", "normalized_creator", "TEXT NOT NULL DEFAULT ''")
        self._ensure_column("items", "release_year", "TEXT NOT NULL DEFAULT ''")
        self._ensure_column("items", "normalized_search_text", "TEXT NOT NULL DEFAULT ''")
        self._ensure_column("albums", "album_artist", "TEXT")
        self._ensure_column("albums", "album_name", "TEXT")
        self._ensure_column("albums", "release_year", "TEXT NOT NULL DEFAULT ''")
        self._ensure_column("albums", "normalized_album_path", "TEXT NOT NULL DEFAULT ''")
        self._ensure_column("albums", "normalized_artist", "TEXT NOT NULL DEFAULT ''")
        self._ensure_column("albums", "normalized_title", "TEXT NOT NULL DEFAULT ''")
        self._ensure_column("albums", "normalized_search_text", "TEXT NOT NULL DEFAULT ''")
        self._ensure_column("album_enrichment", "review_status", "TEXT NOT NULL DEFAULT 'pending'")
        self._ensure_column("album_enrichment", "candidates_json", "TEXT")
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_album_enrichment_review_status ON album_enrichment(review_status)")
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_files_album_path ON files(identifier, album_path)")
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_items_normalized_title ON items(normalized_title)")
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_items_release_year ON items(release_year)")
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_items_normalized_search_text ON items(normalized_search_text)")
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_albums_release_year ON albums(release_year)")
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_albums_normalized_album_path ON albums(normalized_album_path)")
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_albums_normalized_artist ON albums(normalized_artist)")
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_albums_normalized_title ON albums(normalized_title)")
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_albums_normalized_search_text ON albums(normalized_search_text)")
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_items_creator ON items(creator)")
        self.conn.commit()
        self._migrate_album_data()
        self._migrate_search_data()

    def upsert_item(self, item: ArchiveItem) -> None:
        album_paths = _derive_album_paths(item.files)
        item_search = _build_item_search_data(
            identifier=item.item.identifier,
            title=item.item.title,
            creator=item.item.creator,
            date=item.item.date,
            collection=item.item.collection,
            mediatype=item.item.mediatype,
            metadata_json=item.item.metadata_json,
            files=item.files,
        )
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO items (
                  identifier,
                  title,
                  creator,
                  date,
                  collection,
                  mediatype,
                  metadata_json,
                  fetched_at,
                  search_text,
                  normalized_title,
                  normalized_creator,
                  release_year,
                  normalized_search_text
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(identifier) DO UPDATE SET
                  title=excluded.title,
                  creator=excluded.creator,
                  date=excluded.date,
                  collection=excluded.collection,
                  mediatype=excluded.mediatype,
                  metadata_json=excluded.metadata_json,
                  fetched_at=excluded.fetched_at,
                  search_text=excluded.search_text,
                  normalized_title=excluded.normalized_title,
                  normalized_creator=excluded.normalized_creator,
                  release_year=excluded.release_year,
                  normalized_search_text=excluded.normalized_search_text
                """,
                (
                    item.item.identifier,
                    item.item.title,
                    item.item.creator,
                    item.item.date,
                    item.item.collection,
                    item.item.mediatype,
                    item.item.metadata_json,
                    item.item.fetched_at,
                    item_search.search_text,
                    item_search.normalized_title,
                    item_search.normalized_creator,
                    item_search.release_year,
                    item_search.normalized_search_text,
                ),
            )
            self.conn.execute("DELETE FROM files WHERE identifier = ?", (item.item.identifier,))
            self.conn.execute("DELETE FROM albums WHERE identifier = ?", (item.item.identifier,))
            file_rows = [
                (
                    file.identifier,
                    file.name,
                    file.source,
                    file.format,
                    file.size,
                    file.md5,
                    file.sha1,
                    file.original,
                    file.file_json,
                    album_paths.get(file.name),
                )
                for file in item.files
            ]
            if file_rows:
                self.conn.executemany(
                    """
                    INSERT INTO files (identifier, name, source, format, size, md5, sha1, original, file_json, album_path)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    file_rows,
                )
            album_rows = self._build_album_rows(
                identifier=item.item.identifier,
                item_title=item.item.title,
                creator=item.item.creator,
                date=item.item.date,
                fetched_at=item.item.fetched_at,
                files=item.files,
                album_paths=album_paths,
                item_search_text=item_search.normalized_search_text,
            )
            if album_rows:
                self.conn.executemany(
                    """
                    INSERT INTO albums (
                      identifier,
                      album_path,
                      album_title,
                      item_title,
                      creator,
                      date,
                      file_count,
                      total_size,
                      fetched_at,
                      search_text,
                      album_artist,
                      album_name,
                      release_year,
                      normalized_album_path,
                      normalized_artist,
                      normalized_title,
                      normalized_search_text
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    album_rows,
                )

    def search(
        self,
        query: str,
        limit: int = 20,
        *,
        filters: Mapping[str, str] | None = None,
        match: str = "all",
    ) -> list[sqlite3.Row]:
        """Search items and return limited results."""
        return self.search_with_total(query, limit, filters=filters, match=match)["results"]

    def search_with_total(
        self,
        query: str,
        limit: int = 20,
        *,
        filters: Mapping[str, str] | None = None,
        match: str = "all",
    ) -> dict[str, object]:
        """Search items returning results, total count (capped), limit, and has_more flag."""
        plan = _build_search_plan(query, filters=filters, scope="item", match=match)
        score_sql, score_params = self._build_item_score_sql(plan)
        where_clauses = ["1=1"]
        where_params: list[object] = []
        has_tokens = bool(plan.tokens)
        if has_tokens:
            match_op = " AND " if plan.match_all else " OR "
            match_query = match_op.join(f'"{token}"' for token in plan.tokens)
            where_clauses.append("items.rowid IN (SELECT rowid FROM items_fts WHERE items_fts MATCH ?)")
            where_params.append(match_query)
        else:
            _append_token_filter(where_clauses, where_params, "normalized_search_text", plan.tokens, match_all=plan.match_all)
        self._append_item_filters(where_clauses, where_params, plan.filters)

        # Fast capped count: only count up to limit + 100 to avoid full scans
        cap = limit + 100
        capped_count = self.conn.execute(
            f"""
            SELECT COUNT(*)
            FROM (
                SELECT 1 FROM items
                WHERE {' AND '.join(where_clauses)}
                LIMIT ?
            )
            """,
            [*where_params, cap],
        ).fetchone()[0]

        total_exact = capped_count < cap
        total = capped_count if total_exact else cap

        # Get limited results
        results = list(
            self.conn.execute(
                f"""
                SELECT
                  identifier,
                  title,
                  creator,
                  date,
                  collection,
                  mediatype,
                  fetched_at,
                  ({score_sql}) AS score
                FROM items
                WHERE {' AND '.join(where_clauses)}
                ORDER BY score DESC, title COLLATE NOCASE, identifier
                LIMIT ?
                """,
                [*score_params, *where_params, limit],
            )
        )

        return {
            "results": results,
            "total": total,
            "total_exact": total_exact,
            "limit": limit,
            "has_more": capped_count >= limit,
        }

    def search_albums(
        self,
        query: str = "",
        limit: int = 20,
        *,
        filters: Mapping[str, str] | None = None,
        match: str = "all",
    ) -> list[sqlite3.Row]:
        """Search albums and return limited results."""
        return self.search_albums_with_total(query, limit, filters=filters, match=match)["results"]

    def search_albums_with_total(
        self,
        query: str = "",
        limit: int = 20,
        *,
        filters: Mapping[str, str] | None = None,
        match: str = "all",
    ) -> dict[str, object]:
        """Search albums returning results, total count (capped), limit, and has_more flag."""
        plan = _build_search_plan(query, filters=filters, scope="album", match=match)
        score_sql, score_params = self._build_album_score_sql(plan)
        where_clauses = ["1=1"]
        where_params: list[object] = []
        has_tokens = bool(plan.tokens)
        if has_tokens:
            match_op = " AND " if plan.match_all else " OR "
            match_query = match_op.join(f'"{token}"' for token in plan.tokens)
            where_clauses.append("albums.rowid IN (SELECT rowid FROM albums_fts WHERE albums_fts MATCH ?)")
            where_params.append(match_query)
        else:
            _append_token_filter_fast(where_clauses, where_params, plan.tokens, match_all=plan.match_all)
        self._append_album_filters(where_clauses, where_params, plan.filters)

        # Fast capped count: only count up to limit + 100 to avoid full scans
        cap = limit + 100
        capped_count = self.conn.execute(
            f"""
            SELECT COUNT(*)
            FROM (
                SELECT 1 FROM albums
                WHERE {' AND '.join(where_clauses)}
                LIMIT ?
            )
            """,
            [*where_params, cap],
        ).fetchone()[0]

        total_exact = capped_count < cap
        total = capped_count if total_exact else cap

        # Get limited results
        results = list(
            self.conn.execute(
                f"""
                SELECT
                  identifier,
                  album_path,
                  album_title,
                  item_title,
                  creator,
                  date,
                  file_count,
                  total_size,
                  fetched_at,
                  album_artist,
                  album_name,
                  release_year,
                  ({score_sql}) AS score
                FROM albums
                WHERE {' AND '.join(where_clauses)}
                ORDER BY score DESC, file_count DESC, item_title COLLATE NOCASE, album_path COLLATE NOCASE, identifier
                LIMIT ?
                """,
                [*score_params, *where_params, limit],
            )
        )

        return {
            "results": results,
            "total": total,
            "total_exact": total_exact,
            "limit": limit,
            "has_more": capped_count >= limit,
        }

    def get_item(self, identifier: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM items WHERE identifier = ?",
            (identifier,),
        ).fetchone()

    def get_files(self, identifier: str) -> list[FileRecord]:
        rows = self.conn.execute(
            "SELECT * FROM files WHERE identifier = ? ORDER BY name",
            (identifier,),
        ).fetchall()
        return [
            FileRecord(
                identifier=row["identifier"],
                name=row["name"],
                source=row["source"],
                format=row["format"],
                size=row["size"],
                md5=row["md5"],
                sha1=row["sha1"],
                original=row["original"],
                file_json=row["file_json"],
                album_path=row["album_path"],
            )
            for row in rows
        ]

    def get_album_files(self, identifier: str, album_path: str) -> list[FileRecord]:
        rows = self.conn.execute(
            "SELECT * FROM files WHERE identifier = ? AND album_path = ? ORDER BY name",
            (identifier, album_path),
        ).fetchall()
        files = [
            FileRecord(
                identifier=row["identifier"],
                name=row["name"],
                source=row["source"],
                format=row["format"],
                size=row["size"],
                md5=row["md5"],
                sha1=row["sha1"],
                original=row["original"],
                file_json=row["file_json"],
                album_path=row["album_path"],
            )
            for row in rows
        ]
        if files:
            return files

        # Older indexes can keep legacy file-level album paths while album search
        # already exposes the current derived album target from the albums table.
        fallback_files = self.get_files(identifier)
        derived_paths = _derive_album_paths(fallback_files)
        return [file for file in fallback_files if derived_paths.get(file.name) == album_path]

    def list_albums_for_enrichment(
        self,
        *,
        limit: int,
        source: str = "musicbrainz",
        refresh: bool = False,
        identifiers: list[str] | None = None,
    ) -> list[sqlite3.Row]:
        clauses = [
            "COALESCE(album_artist, '') != ''",
            "COALESCE(album_name, '') != ''",
        ]
        params: list[object] = []
        if not refresh:
            clauses.append(
                "NOT EXISTS (SELECT 1 FROM album_enrichment e WHERE e.identifier = albums.identifier AND e.album_path = albums.album_path AND e.source = ? AND e.match_state != 'error')"
            )
            params.append(source)
        if identifiers:
            clauses.append("identifier IN (" + ", ".join("?" for _ in identifiers) + ")")
            params.extend(identifiers)
        params.append(limit)
        return list(
            self.conn.execute(
                f"""
                SELECT
                  identifier,
                  album_path,
                  album_title,
                  item_title,
                  creator,
                  date,
                  file_count,
                  total_size,
                  fetched_at,
                  album_artist,
                  album_name,
                  release_year
                FROM albums
                WHERE {' AND '.join(clauses)}
                ORDER BY CASE WHEN COALESCE(release_year, '') != '' THEN 0 ELSE 1 END, identifier, album_path
                LIMIT ?
                """,
                params,
            )
        )

    def get_album_enrichment(self, identifier: str, album_path: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM album_enrichment WHERE identifier = ? AND album_path = ?",
            (identifier, album_path),
        ).fetchone()

    def list_pending_reviews(self, *, limit: int = 50) -> list[sqlite3.Row]:
        return list(
            self.conn.execute(
                """
                SELECT e.*, a.album_title, a.creator
                FROM album_enrichment e
                LEFT JOIN albums a ON a.identifier = e.identifier AND a.album_path = e.album_path
                WHERE e.match_state = 'possible_match' AND e.review_status = 'pending'
                ORDER BY e.confidence_score DESC
                LIMIT ?
                """,
                (limit,),
            )
        )

    def update_review_status(
        self, identifier: str, album_path: str, review_status: str, confirmed_release_id: str | None = None
    ) -> bool:
        with self.conn:
            row = self.conn.execute(
                "SELECT candidates_json FROM album_enrichment WHERE identifier = ? AND album_path = ?",
                (identifier, album_path),
            ).fetchone()
            if row is None:
                return False

            updates = ["review_status = ?"]
            params: list[object] = [review_status]

            if confirmed_release_id and row["candidates_json"]:
                try:
                    candidates = json.loads(row["candidates_json"])
                    for c in candidates:
                        if c.get("release_id") == confirmed_release_id:
                            updates.extend([
                                "release_id = ?",
                                "canonical_artist = ?",
                                "canonical_title = ?",
                                "release_date = ?",
                                "country = ?",
                            ])
                            params.extend([
                                c.get("release_id"),
                                c.get("artist"),
                                c.get("title"),
                                c.get("date"),
                                c.get("country"),
                            ])
                            break
                except (json.JSONDecodeError, TypeError):
                    pass

            params.extend([identifier, album_path])
            cursor = self.conn.execute(
                f"UPDATE album_enrichment SET {', '.join(updates)} WHERE identifier = ? AND album_path = ?",
                params,
            )
            return cursor.rowcount > 0

    def get_musicbrainz_cache(self, cache_key: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM musicbrainz_cache WHERE cache_key = ?",
            (cache_key,),
        ).fetchone()

    def put_musicbrainz_cache(self, *, cache_key: str, endpoint: str, response_json: str, fetched_at: str) -> None:
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO musicbrainz_cache (cache_key, endpoint, response_json, fetched_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                  endpoint = excluded.endpoint,
                  response_json = excluded.response_json,
                  fetched_at = excluded.fetched_at
                """,
                (cache_key, endpoint, response_json, fetched_at),
            )

    def upsert_album_enrichment(
        self,
        *,
        identifier: str,
        album_path: str,
        source: str,
        query_artist: str | None,
        query_title: str,
        query_year: str,
        match_state: str,
        confidence_score: float,
        confidence_source: str,
        release_id: str | None,
        release_group_id: str | None,
        artist_id: str | None,
        canonical_title: str | None,
        canonical_artist: str | None,
        release_date: str | None,
        country: str | None,
        label: str | None,
        release_type: str | None,
        release_status: str | None,
        review_status: str = "pending",
        candidates_json: str | None = None,
        cache_key: str | None = None,
        raw_json: str | None = None,
        fetched_at: str,
    ) -> None:
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO album_enrichment (
                  identifier,
                  album_path,
                  source,
                  query_artist,
                  query_title,
                  query_year,
                  match_state,
                  confidence_score,
                  confidence_source,
                  release_id,
                  release_group_id,
                  artist_id,
                  canonical_title,
                  canonical_artist,
                  release_date,
                  country,
                  label,
                  release_type,
                  release_status,
                  review_status,
                  candidates_json,
                  cache_key,
                  raw_json,
                  fetched_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(identifier, album_path) DO UPDATE SET
                  source = excluded.source,
                  query_artist = excluded.query_artist,
                  query_title = excluded.query_title,
                  query_year = excluded.query_year,
                  match_state = excluded.match_state,
                  confidence_score = excluded.confidence_score,
                  confidence_source = excluded.confidence_source,
                  release_id = excluded.release_id,
                  release_group_id = excluded.release_group_id,
                  artist_id = excluded.artist_id,
                  canonical_title = excluded.canonical_title,
                  canonical_artist = excluded.canonical_artist,
                  release_date = excluded.release_date,
                  country = excluded.country,
                  label = excluded.label,
                  release_type = excluded.release_type,
                  release_status = excluded.release_status,
                  review_status = excluded.review_status,
                  candidates_json = excluded.candidates_json,
                  cache_key = excluded.cache_key,
                  raw_json = excluded.raw_json,
                  fetched_at = excluded.fetched_at
                """,
                (
                    identifier,
                    album_path,
                    source,
                    query_artist,
                    query_title,
                    query_year,
                    match_state,
                    confidence_score,
                    confidence_source,
                    release_id,
                    release_group_id,
                    artist_id,
                    canonical_title,
                    canonical_artist,
                    release_date,
                    country,
                    label,
                    release_type,
                    release_status,
                    review_status,
                    candidates_json,
                    cache_key,
                    raw_json,
                    fetched_at,
                ),
            )

    def manifest_entries(self, identifier: str, base_url: str) -> list[dict]:
        return [asdict(entry) for entry in build_manifest_entries(identifier, self.get_files(identifier), base_url)]

    def _ensure_column(self, table: str, column: str, definition: str) -> None:
        existing = {row["name"] for row in self.conn.execute(f"PRAGMA table_info({table})")}
        if column not in existing:
            self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    def _migrate_album_data(self) -> None:
        identifiers = [
            row["identifier"]
            for row in self.conn.execute(
                """
                SELECT DISTINCT identifier
                FROM files
                WHERE (
                    album_path IS NULL
                    AND LOWER(COALESCE(source, '')) = 'original'
                    AND LOWER(COALESCE(format, '')) = 'flac'
                    AND LOWER(COALESCE(name, '')) LIKE '%.flac'
                )
                   OR identifier NOT IN (SELECT identifier FROM albums)
                ORDER BY identifier
                """
            )
        ]
        for identifier in identifiers:
            self._rebuild_album_rows(identifier)

    def rebuild_fts(self) -> None:
        """Rebuild FTS5 indexes from current items and albums data."""
        with self.conn:
            self.conn.execute("INSERT INTO albums_fts(albums_fts) VALUES('delete-all')")
            self.conn.execute("INSERT INTO items_fts(items_fts) VALUES('delete-all')")
            self.conn.execute(
                """
                INSERT INTO albums_fts(rowid, normalized_album_path, normalized_title, normalized_artist, normalized_search_text)
                SELECT rowid, normalized_album_path, normalized_title, normalized_artist, normalized_search_text
                FROM albums
                """
            )
            self.conn.execute(
                """
                INSERT INTO items_fts(rowid, normalized_title, normalized_creator, normalized_search_text)
                SELECT rowid, normalized_title, normalized_creator, normalized_search_text
                FROM items
                """
            )
            self.conn.commit()

    def backfill_all_albums(self, *, batch_size: int = 1000, dry_run: bool = False) -> tuple[int, int]:
        """Force-rebuild all item search data and album rows.

        Returns (items_processed, albums_processed).
        """
        identifiers = [
            row["identifier"]
            for row in self.conn.execute("SELECT identifier FROM items ORDER BY identifier")
        ]
        total = len(identifiers)
        if dry_run:
            return total, -1

        albums_processed = 0
        for i, identifier in enumerate(identifiers, 1):
            self._rebuild_item_search_data(identifier)
            self._rebuild_album_rows(identifier)
            albums_processed += self.conn.execute(
                "SELECT COUNT(*) FROM albums WHERE identifier = ?", (identifier,)
            ).fetchone()[0]
            if i % batch_size == 0:
                print(f"  processed {i}/{total} identifiers ({albums_processed} albums)")
        self.rebuild_fts()
        return total, albums_processed

    def _migrate_search_data(self) -> None:
        item_ids = [
            row["identifier"]
            for row in self.conn.execute(
                """
                SELECT identifier
                FROM items
                WHERE normalized_search_text = ''
                   OR normalized_title = ''
                   OR (COALESCE(creator, '') != '' AND normalized_creator = '')
                ORDER BY identifier
                """
            )
        ]
        for identifier in item_ids:
            self._rebuild_item_search_data(identifier)

        album_ids = [
            row["identifier"]
            for row in self.conn.execute(
                """
                SELECT DISTINCT identifier
                FROM albums
                WHERE normalized_search_text = ''
                   OR normalized_album_path = ''
                   OR normalized_title = ''
                ORDER BY identifier
                """
            )
        ]
        for identifier in album_ids:
            self._rebuild_album_rows(identifier)

    def _rebuild_item_search_data(self, identifier: str) -> None:
        item = self.get_item(identifier)
        if item is None:
            return
        item_search = _build_item_search_data(
            identifier=item["identifier"],
            title=item["title"],
            creator=item["creator"],
            date=item["date"],
            collection=item["collection"],
            mediatype=item["mediatype"],
            metadata_json=item["metadata_json"],
            files=self.get_files(identifier),
        )
        with self.conn:
            self.conn.execute(
                """
                UPDATE items
                SET search_text = ?,
                    normalized_title = ?,
                    normalized_creator = ?,
                    release_year = ?,
                    normalized_search_text = ?
                WHERE identifier = ?
                """,
                (
                    item_search.search_text,
                    item_search.normalized_title,
                    item_search.normalized_creator,
                    item_search.release_year,
                    item_search.normalized_search_text,
                    identifier,
                ),
            )

    def _rebuild_album_rows(self, identifier: str) -> None:
        item = self.get_item(identifier)
        if item is None:
            return
        files = self.get_files(identifier)
        album_paths = _derive_album_paths(files)
        item_search = _build_item_search_data(
            identifier=item["identifier"],
            title=item["title"],
            creator=item["creator"],
            date=item["date"],
            collection=item["collection"],
            mediatype=item["mediatype"],
            metadata_json=item["metadata_json"],
            files=files,
        )
        with self.conn:
            file_updates = [
                (album_paths.get(file.name), identifier, file.name)
                for file in files
                if file.album_path != album_paths.get(file.name)
            ]
            if file_updates:
                self.conn.executemany(
                    "UPDATE files SET album_path = ? WHERE identifier = ? AND name = ?",
                    file_updates,
                )
            self.conn.execute(
                """
                UPDATE items
                SET search_text = ?,
                    normalized_title = ?,
                    normalized_creator = ?,
                    release_year = ?,
                    normalized_search_text = ?
                WHERE identifier = ?
                """,
                (
                    item_search.search_text,
                    item_search.normalized_title,
                    item_search.normalized_creator,
                    item_search.release_year,
                    item_search.normalized_search_text,
                    identifier,
                ),
            )
            self.conn.execute("DELETE FROM albums WHERE identifier = ?", (identifier,))
            album_rows = self._build_album_rows(
                identifier=identifier,
                item_title=item["title"],
                creator=item["creator"],
                date=item["date"],
                fetched_at=item["fetched_at"],
                files=files,
                album_paths=album_paths,
                item_search_text=item_search.normalized_search_text,
            )
            if album_rows:
                self.conn.executemany(
                    """
                    INSERT INTO albums (
                      identifier,
                      album_path,
                      album_title,
                      item_title,
                      creator,
                      date,
                      file_count,
                      total_size,
                      fetched_at,
                      search_text,
                      album_artist,
                      album_name,
                      release_year,
                      normalized_album_path,
                      normalized_artist,
                      normalized_title,
                      normalized_search_text
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    album_rows,
                )
                self.conn.execute(
                    """
                    INSERT INTO albums_fts(rowid, normalized_album_path, normalized_title, normalized_artist, normalized_search_text)
                    SELECT rowid, normalized_album_path, normalized_title, normalized_artist, normalized_search_text
                    FROM albums
                    WHERE identifier = ?
                    """,
                    (identifier,),
                )

    def _build_album_rows(
        self,
        *,
        identifier: str,
        item_title: str | None,
        creator: str | None,
        date: str | None,
        fetched_at: str,
        files: list[FileRecord],
        album_paths: dict[str, str | None],
        item_search_text: str,
    ) -> list[tuple[object, ...]]:
        buckets: dict[str, dict[str, object]] = defaultdict(
            lambda: {"file_count": 0, "total_size": 0, "names": []}
        )
        for file in files:
            album_path = album_paths.get(file.name)
            if not album_path or not is_original_flac(file):
                continue
            bucket = buckets[album_path]
            bucket["file_count"] = int(bucket["file_count"]) + 1
            bucket["total_size"] = int(bucket["total_size"]) + (file.size or 0)
            bucket["names"].append(file.name)

        rows: list[tuple[object, ...]] = []
        for album_path in sorted(buckets):
            bucket = buckets[album_path]
            album_title = f"{item_title or identifier} / {album_path}"
            album_search = _build_album_search_data(
                identifier=identifier,
                album_path=album_path,
                item_title=item_title,
                creator=creator,
                date=date,
                item_search_text=item_search_text,
            )
            rows.append(
                (
                    identifier,
                    album_path,
                    album_title,
                    item_title,
                    creator,
                    date,
                    bucket["file_count"],
                    bucket["total_size"],
                    fetched_at,
                    album_search.search_text,
                    album_search.album_artist,
                    album_search.album_name,
                    album_search.release_year,
                    album_search.normalized_album_path,
                    album_search.normalized_artist,
                    album_search.normalized_title,
                    album_search.normalized_search_text,
                )
            )
        return rows

    def _append_item_filters(
        self,
        clauses: list[str],
        params: list[object],
        filters: Mapping[str, tuple[str, ...]],
    ) -> None:
        for field, tokens in filters.items():
            if field == "artist":
                _append_token_filter(clauses, params, "normalized_creator", tokens, match_all=True)
            elif field == "title":
                _append_token_filter(clauses, params, "normalized_title", tokens, match_all=True)
            elif field == "year":
                _append_year_filter(clauses, params, tokens)
            elif field == "identifier":
                _append_token_filter(clauses, params, "identifier", tokens, match_all=True)
            elif field in {"genre", "collection"}:
                _append_token_filter(clauses, params, "normalized_search_text", tokens, match_all=True)

    def _append_album_filters(
        self,
        clauses: list[str],
        params: list[object],
        filters: Mapping[str, tuple[str, ...]],
    ) -> None:
        for field, tokens in filters.items():
            if field == "artist":
                _append_token_filter(clauses, params, "normalized_artist", tokens, match_all=True)
            elif field == "title":
                _append_token_filter(clauses, params, "normalized_title", tokens, match_all=True)
            elif field == "path":
                _append_token_filter(clauses, params, "normalized_album_path", tokens, match_all=True)
            elif field == "year":
                _append_year_filter(clauses, params, tokens)
            elif field == "identifier":
                _append_token_filter(clauses, params, "identifier", tokens, match_all=True)
            elif field == "genre":
                _append_token_filter(clauses, params, "normalized_search_text", tokens, match_all=True)

    def _build_item_score_sql(self, plan: SearchPlan) -> tuple[str, list[object]]:
        terms = ["0"]
        params: list[object] = []
        if plan.phrase:
            terms.extend(
                [
                    "CASE WHEN normalized_title = ? THEN 700 ELSE 0 END",
                    "CASE WHEN normalized_creator = ? THEN 500 ELSE 0 END",
                    "CASE WHEN normalized_title LIKE ? THEN 260 ELSE 0 END",
                    "CASE WHEN normalized_search_text LIKE ? THEN 140 ELSE 0 END",
                ]
            )
            params.extend([plan.phrase, plan.phrase, f"{plan.phrase}%", f"%{plan.phrase}%"])
        for token in plan.tokens:
            terms.extend(
                [
                    "CASE WHEN release_year = ? THEN 180 ELSE 0 END",
                    "CASE WHEN normalized_title = ? THEN 150 ELSE 0 END",
                    "CASE WHEN normalized_title LIKE ? THEN 90 ELSE 0 END",
                    "CASE WHEN normalized_creator = ? THEN 120 ELSE 0 END",
                    "CASE WHEN normalized_creator LIKE ? THEN 70 ELSE 0 END",
                    "CASE WHEN normalized_search_text LIKE ? THEN 35 ELSE 0 END",
                ]
            )
            params.extend([token, token, f"{token}%", token, f"{token}%", f"%{token}%"])
        return " + ".join(terms), params

    def _build_album_score_sql(self, plan: SearchPlan) -> tuple[str, list[object]]:
        terms = ["0"]
        params: list[object] = []
        if plan.phrase:
            terms.extend(
                [
                    "CASE WHEN normalized_album_path = ? THEN 900 ELSE 0 END",
                    "CASE WHEN normalized_title = ? THEN 780 ELSE 0 END",
                    "CASE WHEN normalized_artist = ? THEN 620 ELSE 0 END",
                    "CASE WHEN normalized_album_path LIKE ? THEN 340 ELSE 0 END",
                    "CASE WHEN normalized_title LIKE ? THEN 280 ELSE 0 END",
                    "CASE WHEN normalized_search_text LIKE ? THEN 150 ELSE 0 END",
                ]
            )
            params.extend(
                [
                    plan.phrase,
                    plan.phrase,
                    plan.phrase,
                    f"{plan.phrase}%",
                    f"{plan.phrase}%",
                    f"%{plan.phrase}%",
                ]
            )
        for token in plan.tokens:
            terms.extend(
                [
                    "CASE WHEN release_year = ? THEN 220 ELSE 0 END",
                    "CASE WHEN normalized_title = ? THEN 210 ELSE 0 END",
                    "CASE WHEN normalized_title LIKE ? THEN 130 ELSE 0 END",
                    "CASE WHEN normalized_artist = ? THEN 180 ELSE 0 END",
                    "CASE WHEN normalized_artist LIKE ? THEN 120 ELSE 0 END",
                    "CASE WHEN normalized_album_path = ? THEN 150 ELSE 0 END",
                    "CASE WHEN normalized_album_path LIKE ? THEN 90 ELSE 0 END",
                    "CASE WHEN normalized_search_text LIKE ? THEN 45 ELSE 0 END",
                ]
            )
            params.extend(
                [
                    token,
                    token,
                    f"{token}%",
                    token,
                    f"{token}%",
                    token,
                    f"{token}%",
                    f"%{token}%",
                ]
            )
        return " + ".join(terms), params

def _derive_album_paths(files: list[FileRecord]) -> dict[str, str | None]:
    path_parts: dict[str, tuple[str, ...]] = {}
    first_segments: set[str] = set()
    for file in files:
        parts = tuple(part for part in PurePosixPath(file.name).parts if part not in {".", ""})
        path_parts[file.name] = parts
        if is_original_flac(file) and len(parts) >= 3:
            first_segments.add(parts[0])

    use_second_level = len(first_segments) == 1
    album_paths: dict[str, str | None] = {}
    for file in files:
        parts = path_parts[file.name]
        if len(parts) < 2:
            album_paths[file.name] = None
        elif use_second_level and len(parts) >= 3 and parts[0] in first_segments:
            album_paths[file.name] = parts[1]
        else:
            album_paths[file.name] = parts[0]
    return album_paths


def _build_item_search_data(
    *,
    identifier: str,
    title: str | None,
    creator: str | None,
    date: str | None,
    collection: str | None,
    mediatype: str | None,
    metadata_json: str,
    files: list[FileRecord],
) -> ItemSearchData:
    payload = _safe_json_dict(metadata_json)
    description = str(payload.get("description", "")) if payload else ""
    subjects = _metadata_values(payload.get("subject")) if payload else []
    raw_parts = [identifier, title or "", creator or "", date or "", collection or "", mediatype or "", description]
    raw_parts.extend(subjects)
    release_year = _extract_year(date, title, description, *subjects)
    return ItemSearchData(
        search_text=" ".join(part for part in raw_parts if part).lower(),
        normalized_title=_normalize_text(title),
        normalized_creator=_normalize_text(creator),
        release_year=release_year,
        normalized_search_text=_normalize_text(" ".join(part for part in raw_parts if part)),
    )


def _build_album_search_data(
    *,
    identifier: str,
    album_path: str,
    item_title: str | None,
    creator: str | None,
    date: str | None,
    item_search_text: str,
) -> AlbumSearchData:
    album_artist, album_name, release_year = _parse_album_path(album_path)
    raw_parts = [identifier, item_title or "", creator or "", date or "", album_path]
    if album_artist:
        raw_parts.append(album_artist)
    if album_name:
        raw_parts.append(album_name)
    if release_year:
        raw_parts.append(release_year)
    normalized_parts = [*raw_parts, item_search_text]
    return AlbumSearchData(
        album_artist=album_artist,
        album_name=album_name,
        release_year=release_year or _extract_year(date),
        normalized_album_path=_normalize_text(album_path),
        normalized_artist=_normalize_text(album_artist),
        normalized_title=_normalize_text(album_name or album_path),
        normalized_search_text=_normalize_text(" ".join(part for part in normalized_parts if part)),
        search_text=" ".join(part for part in raw_parts if part).lower(),
    )


def _parse_album_path(album_path: str) -> tuple[str | None, str | None, str]:
    parts = [part.strip() for part in re.split(r"\s+-\s+", album_path) if part.strip()]
    release_year = _extract_year(album_path)
    if len(parts) >= 2:
        # handle year-first format: "1999 - Artist - Album"
        if YEAR_RE.fullmatch(parts[0]) and len(parts) >= 3:
            cleaned_last = _clean_fragment(parts[-1], remove_year=True)
            # case: YEAR - TITLE - noise -> treat as title only
            if len(parts) == 3 and not cleaned_last:
                return None, _clean_fragment(parts[1], remove_year=True) or None, release_year

            album_artist = _clean_fragment(parts[1])
            remainder = parts[2:]
        else:
            album_artist = _clean_fragment(parts[0])
            remainder = parts[1:]

        if remainder and YEAR_RE.fullmatch(remainder[0]):
            remainder = remainder[1:]

        album_name = _clean_fragment(" - ".join(remainder), remove_year=True)
        return album_artist or None, album_name or None, release_year
    return None, _clean_fragment(album_path, remove_year=True) or None, release_year


def _build_search_plan(
    query: str,
    *,
    filters: Mapping[str, str] | None,
    scope: str,
    match: str,
) -> SearchPlan:
    aliases = ITEM_FIELD_ALIASES if scope == "item" else ALBUM_FIELD_ALIASES
    free_parts: list[str] = []
    field_values: dict[str, list[str]] = defaultdict(list)
    for part in _split_query_terms(query):
        key, separator, value = part.partition(":")
        canonical = aliases.get(key.lower()) if separator else None
        if canonical and value:
            field_values[canonical].append(value)
        elif part:
            free_parts.append(part)
    for key, value in (filters or {}).items():
        canonical = aliases.get(key.lower())
        if canonical and value:
            field_values[canonical].append(value)
    normalized_filters = {
        field: _unique_tokens(value for raw_value in values for value in _tokenize(raw_value))
        for field, values in field_values.items()
        if values
    }
    phrase_source = " ".join(free_parts)
    return SearchPlan(
        phrase=_normalize_text(phrase_source),
        tokens=_tokenize(phrase_source),
        filters=normalized_filters,
        match_all=match != "any",
    )


def _split_query_terms(query: str) -> list[str]:
    if not query.strip():
        return []
    try:
        return shlex.split(query)
    except ValueError:
        return query.split()


def _append_token_filter(
    clauses: list[str],
    params: list[object],
    column: str,
    tokens: tuple[str, ...],
    *,
    match_all: bool,
) -> None:
    if not tokens:
        return
    comparator = [f"{column} LIKE ?" for _ in tokens]
    if match_all:
        clauses.extend(comparator)
    else:
        clauses.append("(" + " OR ".join(comparator) + ")")
    params.extend(f"%{token}%" for token in tokens)


def _append_token_filter_fast(
    clauses: list[str],
    params: list[object],
    tokens: tuple[str, ...],
    *,
    match_all: bool,
) -> None:
    """Hybrid token filter: fast indexed checks + fallback to search_text for recall."""
    if not tokens:
        return
    conditions = []
    for token in tokens:
        # Hybrid: indexed fields for speed + normalized_search_text for recall
        subconds = [
            "normalized_title = ?",
            "normalized_title LIKE ?",
            "normalized_artist = ?",
            "normalized_artist LIKE ?",
            "normalized_album_path LIKE ?",
            "normalized_search_text LIKE ?",
        ]
        conditions.append("(" + " OR ".join(subconds) + ")")
        params.extend([
            token,
            f"{token}%",
            token,
            f"{token}%",
            f"%{token}%",
            f"%{token}%",
        ])
    if match_all:
        clauses.extend(conditions)
    else:
        clauses.append("(" + " OR ".join(conditions) + ")")


def _append_year_filter(clauses: list[str], params: list[object], tokens: tuple[str, ...]) -> None:
    years = tuple(token for token in tokens if YEAR_RE.fullmatch(token))
    if not years:
        return
    clauses.append("(" + " OR ".join(["release_year = ?"] * len(years)) + ")")
    params.extend(years)


def _safe_json_dict(raw: str) -> dict:
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return payload if isinstance(payload, dict) else {}


def _metadata_values(value: object) -> list[str]:
    if isinstance(value, list):
        return [str(entry) for entry in value if entry]
    if value:
        return [str(value)]
    return []


def _extract_year(*values: str | None) -> str:
    for value in values:
        if not value:
            continue
        match = YEAR_RE.search(value)
        if match:
            return match.group(1)
    return ""


def _clean_fragment(value: str | None, *, remove_year: bool = False) -> str:
    if not value:
        return ""
    cleaned = value
    if remove_year:
        cleaned = YEAR_RE.sub(" ", cleaned)
    # remove common release noise tokens
    cleaned = re.sub(r"\b(FLAC|EAC[- ]?FLAC|REISSUE|QED)\b", " ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\(\s*\)", " ", cleaned)
    cleaned = re.sub(r"\[\s*\]", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned.strip(" -_/[](){}")


def _normalize_text(value: str | None) -> str:
    if not value:
        return ""
    normalized = unicodedata.normalize("NFKD", value)
    chars: list[str] = []
    in_space = False
    for char in normalized:
        if unicodedata.combining(char):
            continue
        lowered = char.lower()
        if lowered.isalnum():
            chars.append(lowered)
            in_space = False
        elif not in_space:
            chars.append(" ")
            in_space = True
    return "".join(chars).strip()


def _tokenize(value: str | None) -> tuple[str, ...]:
    return _unique_tokens(_normalize_text(value).split())


def _unique_tokens(values: list[str] | tuple[str, ...] | object) -> tuple[str, ...]:
    seen: set[str] = set()
    unique: list[str] = []
    for value in values:
        if value and value not in seen:
            seen.add(value)
            unique.append(value)
    return tuple(unique)
