from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(slots=True)
class ItemRecord:
    identifier: str
    title: str | None
    creator: str | None
    date: str | None
    collection: str | None
    mediatype: str | None
    metadata_json: str
    fetched_at: str


@dataclass(slots=True)
class FileRecord:
    identifier: str
    name: str
    source: str | None
    format: str | None
    size: int | None
    md5: str | None
    sha1: str | None
    original: str | None
    file_json: str
    album_path: str | None = None


@dataclass(slots=True)
class AlbumRecord:
    identifier: str
    album_path: str
    album_title: str
    item_title: str | None
    creator: str | None
    date: str | None
    file_count: int
    total_size: int
    fetched_at: str


@dataclass(slots=True)
class ManifestEntry:
    kind: str
    name: str
    url: str
    source: str | None = None
    format: str | None = None
    size: int | None = None
    metadata: dict[str, Any] | None = None
