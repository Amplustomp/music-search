from __future__ import annotations

from collections import defaultdict
import json
from dataclasses import asdict

from .archive_client import ArchiveClient
from .filters import build_manifest_entries
from .index import ArchiveIndex


def create_manifest(
    targets: list[str],
    index: ArchiveIndex | None,
    client: ArchiveClient,
    output_format: str = "text",
    scope: str = "item",
) -> str:
    if scope == "item":
        entries = _create_item_manifest(targets, index, client)
    elif scope == "album":
        if index is None:
            raise ValueError("album manifests require a local index")
        entries = _create_album_manifest(targets, index, client.base_url)
    else:
        raise ValueError(f"unknown manifest scope: {scope}")
    if output_format == "json":
        return json.dumps(entries, indent=2, ensure_ascii=False)
    return "\n".join(entry["url"] for entry in entries)


def _create_item_manifest(targets: list[str], index: ArchiveIndex | None, client: ArchiveClient) -> list[dict]:
    entries: list[dict] = []
    for identifier in targets:
        file_records = index.get_files(identifier) if index and index.get_item(identifier) else []
        if not file_records:
            file_records = client.fetch_item(identifier).files
        entries.extend(asdict(entry) for entry in build_manifest_entries(identifier, file_records, client.base_url))
    return entries


def _create_album_manifest(targets: list[str], index: ArchiveIndex, base_url: str) -> list[dict]:
    grouped: dict[str, dict[str, object]] = defaultdict(dict)
    for target in targets:
        identifier, album_path = _parse_album_target(target)
        files = index.get_album_files(identifier, album_path)
        if not files:
            raise ValueError(f"album not found in local index: {target}")
        for file in files:
            grouped[identifier][file.name] = file

    entries: list[dict] = []
    for identifier in sorted(grouped):
        files = sorted(grouped[identifier].values(), key=lambda file: file.name)
        entries.extend(asdict(entry) for entry in build_manifest_entries(identifier, files, base_url))
    return entries


def _parse_album_target(target: str) -> tuple[str, str]:
    identifier, separator, album_path = target.partition(":")
    if not separator or not album_path:
        raise ValueError(f"album targets must use '<identifier>:<album_path>': {target}")
    return identifier, album_path
