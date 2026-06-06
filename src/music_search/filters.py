from __future__ import annotations

from .models import FileRecord, ManifestEntry


META_SUFFIXES = ("_meta.xml", "_meta.sqlite", "_files.xml")


def is_original_flac(file_record: FileRecord) -> bool:
    name = file_record.name.lower()
    format_name = (file_record.format or "").lower()
    source = (file_record.source or "").lower()
    return source == "original" and name.endswith(".flac") and format_name == "flac"


def is_album_metadata(name: str) -> bool:
    lower = name.lower()
    return lower.endswith(META_SUFFIXES)


def build_manifest_entries(identifier: str, files: list[FileRecord], base_url: str) -> list[ManifestEntry]:
    entries: list[ManifestEntry] = []
    entries.append(
        ManifestEntry(
            kind="metadata",
            name=f"{identifier}_meta.xml",
            url=f"{base_url}/download/{identifier}/{identifier}_meta.xml",
        )
    )
    entries.append(
        ManifestEntry(
            kind="metadata",
            name=f"{identifier}_meta.sqlite",
            url=f"{base_url}/download/{identifier}/{identifier}_meta.sqlite",
        )
    )
    entries.append(
        ManifestEntry(
            kind="metadata",
            name=f"{identifier}_files.xml",
            url=f"{base_url}/download/{identifier}/{identifier}_files.xml",
        )
    )
    for file_record in files:
        if is_original_flac(file_record):
            entries.append(
                ManifestEntry(
                    kind="flac",
                    name=file_record.name,
                    url=f"{base_url}/download/{identifier}/{file_record.name}",
                    source=file_record.source,
                    format=file_record.format,
                    size=file_record.size,
                )
            )
    return entries
