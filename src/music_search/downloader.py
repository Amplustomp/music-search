from __future__ import annotations

import os
import re
import sys
import threading
from pathlib import Path
from typing import Callable

import requests

from .archive_client import ArchiveClient
from .config import Config
from .index import ArchiveIndex
from .manifest import create_manifest

_default_semaphore: threading.Semaphore | None = None
_default_semaphore_lock = threading.Lock()


def get_download_semaphore() -> threading.Semaphore:
    global _default_semaphore
    with _default_semaphore_lock:
        if _default_semaphore is None:
            cfg = Config()
            max_concurrent = int(cfg.get("max_concurrent_downloads", 2))
            _default_semaphore = threading.Semaphore(max(1, max_concurrent))
        return _default_semaphore


def reset_download_semaphore() -> None:
    global _default_semaphore
    with _default_semaphore_lock:
        _default_semaphore = None


class AlbumDownloader:
    def __init__(
        self,
        index: ArchiveIndex,
        client: ArchiveClient,
        output_dir: Path,
        *,
        resume: bool = True,
        on_progress: Callable[[str, int, int], None] | None = None,
        on_file_progress: Callable[[str, int, int], None] | None = None,
        semaphore: threading.Semaphore | None = None,
    ):
        self.index = index
        self.client = client
        self.output_dir = Path(output_dir)
        self.resume = resume
        self.on_progress = on_progress
        self.on_file_progress = on_file_progress
        self.semaphore = semaphore or get_download_semaphore()
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": "music-search/0.1.0 (local download)",
        })
        self._cancelled = False
        self._cancel_lock = threading.Lock()
        self._current_file = ""
        self._files_total = 0
        self._files_done = 0
        self._bytes_total = 0
        self._bytes_done = 0

    def cancel(self) -> None:
        """Signal cancellation of the current download."""
        with self._cancel_lock:
            self._cancelled = True

    def is_cancelled(self) -> bool:
        """Check if download has been cancelled."""
        with self._cancel_lock:
            return self._cancelled

    def get_progress(self) -> dict:
        """Get current download progress."""
        return {
            "current_file": self._current_file,
            "files_done": self._files_done,
            "files_total": self._files_total,
            "bytes_done": self._bytes_done,
            "bytes_total": self._bytes_total,
            "cancelled": self.is_cancelled(),
        }

    def download_album(self, target: str) -> dict:
        with self.semaphore:
            return self._download_album_inner(target)

    def _download_album_inner(self, target: str) -> dict:
        identifier, album_path = self._parse_target(target)
        safe_name = self._safe_filename(album_path)
        album_dir = self.output_dir / safe_name
        album_dir.mkdir(parents=True, exist_ok=True)

        manifest_json = create_manifest(
            [target],
            self.index,
            self.client,
            output_format="json",
            scope="album",
        )
        import json
        entries = json.loads(manifest_json)

        if not entries:
            return {"status": "error", "error": "no files in manifest", "files": 0, "bytes": 0}

        self._files_total = len(entries)
        self._bytes_total = sum(e.get("size", 0) or 0 for e in entries)
        downloaded_files = []

        for i, entry in enumerate(entries):
            if self.is_cancelled():
                return {
                    "status": "cancelled",
                    "album_dir": str(album_dir),
                    "files": len(downloaded_files),
                    "files_total": self._files_total,
                    "bytes": self._bytes_done,
                    "bytes_total": self._bytes_total,
                }

            url = entry["url"]
            filename = Path(entry["name"]).name
            filepath = album_dir / filename
            self._current_file = filename

            bytes_downloaded = self._download_file(url, filepath, entry.get("size"))
            self._bytes_done += bytes_downloaded
            self._files_done = i + 1
            downloaded_files.append(str(filepath))

            if self.on_progress:
                self.on_progress(filename, bytes_downloaded, entry.get("size") or 0)

        return {
            "status": "ok",
            "album_dir": str(album_dir),
            "files": len(downloaded_files),
            "files_total": self._files_total,
            "bytes": self._bytes_done,
            "bytes_total": self._bytes_total,
        }

    def _download_file(self, url: str, filepath: Path, file_size: int | None = 0) -> int:
        file_size = file_size or 0
        temp_path = filepath.with_suffix(filepath.suffix + ".part")
        headers = {}
        resume_pos = 0

        if self.resume and temp_path.exists():
            local_size = temp_path.stat().st_size
            if file_size > 0 and local_size >= file_size:
                temp_path.rename(filepath)
                return local_size
            if file_size > 0 and local_size > 0:
                expected_remaining = file_size - local_size
                if expected_remaining > 0:
                    resume_pos = local_size
                    headers["Range"] = f"bytes={resume_pos}-"
                else:
                    resume_pos = 0
            elif local_size > 0:
                resume_pos = local_size
                headers["Range"] = f"bytes={resume_pos}-"

        if filepath.exists() and file_size > 0:
            local_size = filepath.stat().st_size
            if local_size == file_size:
                return local_size
            filepath.unlink()

        response = self.session.get(url, headers=headers, stream=True, timeout=30)
        response.raise_for_status()

        mode = "ab" if resume_pos > 0 else "wb"
        total_written = resume_pos

        with open(temp_path, mode) as f:
            for chunk in response.iter_content(chunk_size=8192):
                if self.is_cancelled():
                    break
                if chunk:
                    f.write(chunk)
                    total_written += len(chunk)
                    if self.on_file_progress:
                        self.on_file_progress(filepath.name, total_written, file_size)

        if not self.is_cancelled():
            temp_path.rename(filepath)
        return total_written

    def _parse_target(self, target: str) -> tuple[str, str]:
        """Parse identifier:album_path target."""
        parts = target.split(":", 1)
        if len(parts) != 2:
            raise ValueError(f"target must be '<identifier>:<album_path>': {target}")
        return parts[0], parts[1]

    @staticmethod
    def _safe_filename(name: str) -> str:
        """Convert album path to safe directory name."""
        safe = re.sub(r'[<>:"/\\|?*]', "_", name)
        safe = safe.strip("._ ")
        return safe or "album"
