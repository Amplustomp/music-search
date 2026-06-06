from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from contextlib import closing
import json
from pathlib import Path
import subprocess
import sys
import threading
from typing import Any

from .archive_client import ArchiveClient, expand_series
from .backoff import RetryPolicy
from .config import Config
from .downloader import AlbumDownloader
from .filters import is_original_flac
from .index import ArchiveIndex
from .manifest import create_manifest
from .post_download import process_download, format_normalization_summary


class MusicSearchService:
    def __init__(self, db_path: str | Path, *, base_url: str = "https://archive.org") -> None:
        self.db_path: Path = Path(db_path)
        self.base_url: str = base_url.rstrip("/")
        self._downloads: dict[str, dict] = {}
        self._download_counter = 0
        self._downloads_lock = threading.Lock()
        self._sync_status: dict[str, Any] = {"status": "idle"}
        self._sync_lock = threading.Lock()
        self._download_path_cache: Path | None = None

    def get_summary(self) -> dict[str, Any]:
        with closing(ArchiveIndex(self.db_path)) as index:
            return {
                "db_path": str(self.db_path),
                "counts": {
                    "items": self._count(index, "items"),
                    "albums": self._count(index, "albums"),
                    "files": self._count(index, "files"),
                    "enrichment": self._count(index, "album_enrichment"),
                },
            }

    def search(
        self,
        *,
        scope: str,
        query: str = "",
        limit: int = 25,
        filters: Mapping[str, str] | None = None,
        match: str = "all",
    ) -> dict[str, Any]:
        with closing(ArchiveIndex(self.db_path)) as index:
            if scope == "album":
                data = index.search_albums_with_total(query, limit=limit, filters=filters, match=match)
                return {
                    "scope": scope,
                    "query": query,
                    "limit": limit,
                    "match": match,
                    "total": data["total"],
                    "total_exact": data["total_exact"],
                    "has_more": data["has_more"],
                    "results": [self._serialize_album_row(row, index) for row in data["results"]],
                }

            data = index.search_with_total(query, limit=limit, filters=filters, match=match)
            return {
                "scope": "item",
                "query": query,
                "limit": limit,
                "match": match,
                "total": data["total"],
                "total_exact": data["total_exact"],
                "has_more": data["has_more"],
                "results": [self._serialize_item_row(row) for row in data["results"]],
            }

    def get_item_detail(self, identifier: str) -> dict[str, Any]:
        with closing(ArchiveIndex(self.db_path)) as index:
            row = index.get_item(identifier)
            if row is None:
                raise KeyError(identifier)

            files = index.get_files(identifier)
            album_groups: dict[str, dict[str, Any]] = defaultdict(lambda: {"file_count": 0, "total_size": 0})
            for file_record in files:
                album_path = file_record.album_path or "(root)"
                group = album_groups[album_path]
                group["album_path"] = album_path
                group["file_count"] += 1
                group["total_size"] += file_record.size or 0

            manifest = self._build_manifest(index, scope="item", targets=[identifier])
            return {
                "scope": "item",
                "item": self._serialize_item_row(row),
                "metadata": self._safe_json_loads(row["metadata_json"]),
                "album_groups": sorted(album_groups.values(), key=lambda group: str(group["album_path"])),
                "files": [self._serialize_file(file_record) for file_record in files],
                "manifest": manifest,
            }

    def get_album_detail(self, identifier: str, album_path: str) -> dict[str, Any]:
        with closing(ArchiveIndex(self.db_path)) as index:
            row = index.conn.execute(
                "SELECT * FROM albums WHERE identifier = ? AND album_path = ?",
                (identifier, album_path),
            ).fetchone()
            if row is None:
                raise KeyError(f"{identifier}:{album_path}")

            files = index.get_album_files(identifier, album_path)
            manifest = self._build_manifest(index, scope="album", targets=[f"{identifier}:{album_path}"])
            enrichment = index.get_album_enrichment(identifier, album_path)
            return {
                "scope": "album",
                "album": self._serialize_album_row(row, index),
                "enrichment": dict(enrichment) if enrichment is not None else None,
                "files": [self._serialize_file(file_record) for file_record in files],
                "manifest": manifest,
            }

    def start_download(
        self,
        identifier: str,
        album_path: str,
        output_dir: str | Path = "./downloads",
        *,
        resume: bool = True,
    ) -> str:
        """Start album download in background thread. Returns download ID."""
        with self._downloads_lock:
            self._download_counter += 1
            download_id = f"dl_{self._download_counter}"

        def do_download():
            target = f"{identifier}:{album_path}"
            output_path = Path(output_dir)
            output_path.mkdir(parents=True, exist_ok=True)

            with closing(ArchiveIndex(self.db_path)) as index:
                client = ArchiveClient(base_url=self.base_url)
                downloader = AlbumDownloader(
                    index,
                    client,
                    output_path,
                    resume=resume,
                    on_file_progress=lambda name, downloaded, total: None,
                )

                with self._downloads_lock:
                    self._downloads[download_id] = {
                        "id": download_id,
                        "identifier": identifier,
                        "album_path": album_path,
                        "downloader": downloader,
                        "status": "running",
                        "result": None,
                        "error": None,
                    }

                try:
                    result = downloader.download_album(target)
                    
                    normalization = None
                    if result.get("status") == "ok" and result.get("album_dir"):
                        norm_result = process_download(Path(result["album_dir"]))
                        normalization = {
                            "normalized": norm_result["normalized"],
                            "summary": format_normalization_summary(norm_result),
                            "changes": norm_result["changes"],
                        }
                    
                    with self._downloads_lock:
                        self._downloads[download_id]["status"] = result.get("status", "completed")
                        self._downloads[download_id]["result"] = result
                        self._downloads[download_id]["normalization"] = normalization
                except Exception as e:
                    with self._downloads_lock:
                        self._downloads[download_id]["status"] = "error"
                        self._downloads[download_id]["error"] = str(e)

        thread = threading.Thread(target=do_download, daemon=True)
        thread.start()
        return download_id

    def get_download_status(self, download_id: str) -> dict[str, Any] | None:
        """Get status of a download. Returns None if not found."""
        with self._downloads_lock:
            dl = self._downloads.get(download_id)
            if dl is None:
                return None

            result = {
                "id": dl["id"],
                "identifier": dl["identifier"],
                "album_path": dl["album_path"],
                "status": dl["status"],
            }

            downloader = dl.get("downloader")
            if downloader and dl["status"] in ("running", "waiting"):
                progress = downloader.get_progress()
                result["progress"] = progress

            if dl["result"]:
                result["result"] = dl["result"]
            if dl["error"]:
                result["error"] = dl["error"]

            return result

    def cancel_download(self, download_id: str) -> bool:
        """Cancel a running download. Returns True if cancelled."""
        with self._downloads_lock:
            dl = self._downloads.get(download_id)
            if dl is None or dl["status"] != "running":
                return False

            downloader = dl.get("downloader")
            if downloader:
                downloader.cancel()
                dl["status"] = "cancelling"
                return True
            return False

    def _build_manifest(self, index: ArchiveIndex, *, scope: str, targets: list[str]) -> list[dict[str, Any]]:
        payload = create_manifest(
            targets,
            index,
            ArchiveClient(base_url=self.base_url),
            output_format="json",
            scope=scope,
        )
        return json.loads(payload)

    @staticmethod
    def _count(index: ArchiveIndex, table: str) -> int:
        return int(index.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])

    def _serialize_file(self, file_record: Any) -> dict[str, Any]:
        return {
            "name": file_record.name,
            "album_path": file_record.album_path,
            "source": file_record.source,
            "format": file_record.format,
            "size": file_record.size,
            "url": f"{self.base_url}/download/{file_record.identifier}/{file_record.name}",
        }

    @staticmethod
    def _serialize_item_row(row: Any) -> dict[str, Any]:
        item = dict(row)
        item["display_title"] = item.get("title") or item.get("identifier")
        return item

    def _get_download_path(self) -> Path:
        if self._download_path_cache is None:
            cfg = Config()
            self._download_path_cache = Path(cfg.get("download_path", "./downloads"))
        return self._download_path_cache

    def _serialize_album_row(self, row: Any, index: ArchiveIndex | None = None) -> dict[str, Any]:
        album = dict(row)
        display_title = album.get("album_title") or album.get("album_path")
        if album.get("album_artist") and album.get("album_name"):
            display_title = f"{album['album_artist']} - {album['album_name']}"
        album["display_title"] = display_title
        download_path = self._get_download_path()
        safe_name = AlbumDownloader._safe_filename(album.get("album_path", ""))
        album_dir = download_path / safe_name

        if index is not None and album_dir.is_dir():
            expected_files = index.get_album_files(album["identifier"], album["album_path"])
            expected_flacs = [Path(f.name).name for f in expected_files if is_original_flac(f)]
            if expected_flacs:
                existing_flacs = sum(1 for name in expected_flacs if (album_dir / name).is_file())
                has_part_files = any(p.suffix == ".part" for p in album_dir.iterdir())
                album["downloaded"] = existing_flacs == len(expected_flacs) and not has_part_files
                album["download_partial"] = (existing_flacs > 0 and existing_flacs < len(expected_flacs)) or has_part_files
            else:
                album["downloaded"] = False
                album["download_partial"] = False
        elif album_dir.is_dir():
            has_flacs = any(p.suffix == ".flac" for p in album_dir.iterdir())
            has_part = any(p.suffix == ".part" for p in album_dir.iterdir())
            album["downloaded"] = has_flacs and not has_part
            album["download_partial"] = has_part
        else:
            album["downloaded"] = False
            album["download_partial"] = False

        album["normalized"] = album["downloaded"] and (album_dir / ".normalized").is_file()
        return album

    @staticmethod
    def _safe_json_loads(raw: str | None) -> dict[str, Any]:
        if not raw:
            return {}
        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            return {"raw": raw}
        if isinstance(value, dict):
            return value
        return {"value": value}

    def get_config(self) -> dict[str, Any]:
        cfg = Config()
        return cfg.list_all()

    def set_config(self, key: str, value: Any) -> dict[str, Any]:
        cfg = Config()
        cfg.set(key, value)
        return {"key": key, "value": value, "status": "saved"}

    def select_folder(self) -> dict[str, Any]:
        selected_path = None
        error_msg = None

        try:
            if sys.platform == "linux":
                try:
                    result = subprocess.run(
                        ["zenity", "--file-selection", "--directory", "--title=Select Download Folder"],
                        capture_output=True,
                        text=True,
                        timeout=30,
                    )
                    if result.returncode == 0:
                        selected_path = result.stdout.strip()
                except (subprocess.TimeoutExpired, FileNotFoundError):
                    pass

            if not selected_path:
                try:
                    import tkinter as tk
                    from tkinter import filedialog

                    root = tk.Tk()
                    root.withdraw()
                    root.attributes("-topmost", True)
                    selected_path = filedialog.askdirectory(title="Select Download Folder")
                    root.destroy()
                except ImportError:
                    error_msg = "tkinter not available"

        except Exception as e:
            error_msg = str(e)

        if selected_path:
            return {"path": selected_path, "cancelled": False}
        elif error_msg:
            return {"path": None, "cancelled": True, "error": error_msg}
        else:
            return {"path": None, "cancelled": True}

    def start_sync(self, sources_path: str = "sources.toml") -> dict[str, Any]:
        with self._sync_lock:
            if self._sync_status.get("status") == "running":
                return {"status": "already_running"}

        def do_sync() -> None:
            sources = Path(sources_path)
            if not sources.exists():
                with self._sync_lock:
                    self._sync_status = {"status": "error", "error": f"Sources file not found: {sources_path}"}
                return

            if sys.version_info >= (3, 11):
                import tomllib
            else:
                import tomli as tomllib

            with open(sources, "rb") as f:
                config = tomllib.load(f)

            series_list = config.get("series", [])
            all_identifiers: list[str] = []
            for series in series_list:
                prefix = series.get("prefix", "")
                start = series.get("start", 1)
                end = series.get("end", 1)
                width = series.get("width", 2)
                all_identifiers.extend(expand_series(prefix, start, end, width))

            total = len(all_identifiers)
            with self._sync_lock:
                self._sync_status = {"status": "running", "total": total, "synced": 0}

            client = ArchiveClient(policy=RetryPolicy(min_interval=1.5, max_retries=4))
            synced = 0
            for identifier in all_identifiers:
                try:
                    with closing(ArchiveIndex(self.db_path)) as index:
                        archive_item = client.fetch_item(identifier)
                        index.upsert_item(archive_item)
                    synced += 1
                    with self._sync_lock:
                        self._sync_status["synced"] = synced
                except Exception as e:
                    with self._sync_lock:
                        self._sync_status = {"status": "error", "error": str(e), "synced": synced}
                    return

            with self._sync_lock:
                self._sync_status = {"status": "completed", "total": total, "synced": synced}

        thread = threading.Thread(target=do_sync, daemon=True)
        thread.start()
        return {"status": "started"}

    def get_sync_status(self) -> dict[str, Any]:
        with self._sync_lock:
            return dict(self._sync_status)

    def get_pending_reviews(self, *, limit: int = 50) -> dict[str, Any]:
        with closing(ArchiveIndex(self.db_path)) as index:
            rows = index.list_pending_reviews(limit=limit)
            results = []
            for row in rows:
                item = dict(row)
                candidates = []
                if item.get("candidates_json"):
                    try:
                        candidates = json.loads(item["candidates_json"])
                    except (json.JSONDecodeError, TypeError):
                        pass
                results.append({
                    "identifier": item["identifier"],
                    "album_path": item["album_path"],
                    "source": item["source"],
                    "query_artist": item.get("query_artist"),
                    "query_title": item.get("query_title"),
                    "confidence_score": item.get("confidence_score", 0),
                    "canonical_artist": item.get("canonical_artist"),
                    "canonical_title": item.get("canonical_title"),
                    "album_title": item.get("album_title"),
                    "creator": item.get("creator"),
                    "candidates": candidates,
                })
            return {"total": len(results), "results": results}

    def get_possible_matches(self, *, limit: int = 50) -> dict[str, Any]:
        return self.get_pending_reviews(limit=limit)

    def review_enrichment(
        self, identifier: str, album_path: str, action: str, confirmed_release_id: str | None = None
    ) -> dict[str, Any]:
        review_status = "confirmed" if action == "confirm" else "rejected"
        with closing(ArchiveIndex(self.db_path)) as index:
            updated = index.update_review_status(identifier, album_path, review_status, confirmed_release_id)
        if not updated:
            raise KeyError(f"{identifier}:{album_path}")
        return {"identifier": identifier, "album_path": album_path, "review_status": review_status}
