from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import logging
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET

from .backoff import RateLimiter, RetryPolicy, backoff_delay
from .models import FileRecord, ItemRecord


LOGGER = logging.getLogger(__name__)


@dataclass(slots=True)
class ArchiveItem:
    item: ItemRecord
    files: list[FileRecord]
    manifest_names: list[str]


class ArchiveClient:
    def __init__(
        self,
        base_url: str = "https://archive.org",
        user_agent: str = "music-search/0.1.0",
        policy: RetryPolicy | None = None,
        sleeper=time.sleep,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.user_agent = user_agent
        self.policy = policy or RetryPolicy()
        self._limiter = RateLimiter(self.policy.min_interval, sleeper=sleeper)
        self._sleep = sleeper

    def fetch_item(self, identifier: str) -> ArchiveItem:
        metadata = self.get_json(f"/metadata/{identifier}")
        files = self._files_from_metadata(identifier, metadata)
        manifest_names = self.get_manifest_names(identifier)
        if manifest_names:
            names = set(manifest_names)
            files = [record for record in files if record.name in names]
        return ArchiveItem(item=self._item_record(identifier, metadata), files=files, manifest_names=manifest_names)

    def get_manifest_names(self, identifier: str) -> list[str]:
        xml = self.get_text(f"/download/{identifier}/{identifier}_files.xml")
        root = ET.fromstring(xml)
        names: list[str] = []
        for node in root.findall(".//file"):
            name = node.attrib.get("name")
            if name:
                names.append(name)
        return names

    def get_json(self, path: str) -> dict:
        return json.loads(self._request(path).decode("utf-8"))

    def get_text(self, path: str) -> str:
        return self._request(path).decode("utf-8")

    def metadata_url(self, identifier: str) -> str:
        return f"{self.base_url}/metadata/{identifier}"

    def download_url(self, identifier: str, name: str) -> str:
        return f"{self.base_url}/download/{identifier}/{name}"

    def _request(self, path: str) -> bytes:
        url = urljoin(self.base_url + "/", path.lstrip("/"))
        last_error: Exception | None = None
        for attempt in range(self.policy.max_retries + 1):
            try:
                self._limiter.wait()
                request = Request(url, headers={"User-Agent": self.user_agent})
                with urlopen(request, timeout=30) as response:
                    return response.read()
            except HTTPError as exc:
                last_error = exc
                if exc.code not in {429, 500, 502, 503, 504} or attempt >= self.policy.max_retries:
                    raise
                retry_after = exc.headers.get("Retry-After")
                if retry_after:
                    try:
                        delay = float(retry_after)
                    except ValueError:
                        delay = backoff_delay(attempt, self.policy)
                else:
                    delay = backoff_delay(attempt, self.policy)
                LOGGER.warning("Archive request failed with %s, retrying in %.2fs", exc.code, delay)
                self._sleep(delay)
            except URLError as exc:
                last_error = exc
                if attempt >= self.policy.max_retries:
                    raise
                delay = backoff_delay(attempt, self.policy)
                LOGGER.warning("Archive request failed, retrying in %.2fs: %s", delay, exc)
                self._sleep(delay)
        if last_error is not None:
            raise last_error
        raise RuntimeError("archive request failed")

    def _item_record(self, identifier: str, payload: dict) -> ItemRecord:
        metadata = payload.get("metadata") or {}
        return ItemRecord(
            identifier=identifier,
            title=metadata.get("title"),
            creator=metadata.get("creator"),
            date=metadata.get("date") or metadata.get("publicdate"),
            collection=metadata.get("collection"),
            mediatype=metadata.get("mediatype"),
            metadata_json=json.dumps(metadata, ensure_ascii=False, sort_keys=True),
            fetched_at=datetime.now(timezone.utc).isoformat(),
        )

    def _files_from_metadata(self, identifier: str, payload: dict) -> list[FileRecord]:
        files: list[FileRecord] = []
        for entry in payload.get("files") or []:
            size = entry.get("size")
            files.append(
                FileRecord(
                    identifier=identifier,
                    name=entry.get("name") or "",
                    source=entry.get("source"),
                    format=entry.get("format"),
                    size=int(size) if isinstance(size, int) or (isinstance(size, str) and size.isdigit()) else None,
                    md5=entry.get("md5"),
                    sha1=entry.get("sha1"),
                    original=entry.get("original"),
                    file_json=json.dumps(entry, ensure_ascii=False, sort_keys=True),
                    album_path=None,
                )
            )
        return [record for record in files if record.name]


def expand_series(prefix: str, start: int, end: int, width: int = 2) -> list[str]:
    return [f"{prefix}-{number:0{width}d}" for number in range(start, end + 1)]
