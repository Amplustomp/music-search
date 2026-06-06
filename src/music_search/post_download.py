"""Post-download processing utilities.

Provides hooks to run after album downloads complete,
including FLAC tag normalization.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TypedDict

from .flac_normalization import normalize_album

logger = logging.getLogger(__name__)


class NormalizationResult(TypedDict):
    """Result of post-download normalization processing."""

    normalized: bool
    changes: dict[str, int]
    errors: list[str]
    album_dir: str


def process_download(album_dir: Path) -> NormalizationResult:
    """Process a downloaded album directory.

    Runs FLAC tag normalization and returns structured results.
    Errors are logged but don't fail the download.

    Args:
        album_dir: Path to the downloaded album directory

    Returns:
        NormalizationResult with status, changes, and any errors
    """
    result: NormalizationResult = {
        "normalized": False,
        "changes": {},
        "errors": [],
        "album_dir": str(album_dir),
    }

    if not album_dir.exists():
        result["errors"].append(f"Album directory does not exist: {album_dir}")
        logger.warning("Album directory does not exist: %s", album_dir)
        return result

    if not album_dir.is_dir():
        result["errors"].append(f"Path is not a directory: {album_dir}")
        logger.warning("Path is not a directory: %s", album_dir)
        return result

    try:
        changes = normalize_album(album_dir)
        total_changes = sum(changes.values())
        result["normalized"] = total_changes > 0
        result["changes"] = changes

        if total_changes > 0:
            logger.info(
                "Normalized %d tags in %s: %s",
                total_changes,
                album_dir,
                changes,
            )
        else:
            logger.debug("No normalization needed for %s", album_dir)

    except Exception as e:
        error_msg = f"Normalization failed: {e}"
        result["errors"].append(error_msg)
        logger.warning(error_msg, exc_info=True)

    return result


def format_normalization_summary(result: NormalizationResult) -> str:
    """Format normalization result as human-readable summary.

    Args:
        result: NormalizationResult from process_download()

    Returns:
        Formatted summary string
    """
    if not result["normalized"]:
        if result["errors"]:
            return f"Normalization skipped: {', '.join(result['errors'])}"
        return "No normalization needed"

    changes = result["changes"]
    parts = []

    if changes.get("albumartist", 0) > 0:
        parts.append(f"{changes['albumartist']} ALBUMARTIST")
    if changes.get("tracktotal", 0) > 0:
        parts.append(f"{changes['tracktotal']} TRACKTOTAL")

    if parts:
        total = sum(changes.values())
        return f"Normalized {total} tags: {', '.join(parts)}"

    return "Normalization completed"
