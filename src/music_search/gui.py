from __future__ import annotations

from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, HTTPServer
from importlib import resources
import json
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse
import webbrowser

from .gui_service import MusicSearchService


ASSET_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "application/javascript; charset=utf-8"),
}


def serve_gui(
    db_path: str | Path,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = True,
) -> int:
    handler = _build_handler(Path(db_path))
    server = HTTPServer((host, port), handler)
    bound_host, bound_port = server.server_address[:2]
    browser_host = "127.0.0.1" if bound_host in {"0.0.0.0", "::"} else bound_host
    url = f"http://{browser_host}:{bound_port}/"
    print(f"music-search GUI listening on {url}")

    if open_browser:
        _ = webbrowser.open(url)

    try:
        _ = server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopping GUI server")
    finally:
        server.server_close()
    return 0


def _build_handler(db_path: Path) -> type[BaseHTTPRequestHandler]:
    assets = _load_assets()

    class MusicSearchGUIHandler(BaseHTTPRequestHandler):
        service: MusicSearchService = MusicSearchService(db_path)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path.startswith("/api/"):
                self._handle_api(parsed.path, parse_qs(parsed.query))
                return

            asset = assets.get(parsed.path)
            if asset is None:
                self.send_error(HTTPStatus.NOT_FOUND, "Asset not found")
                return

            body, content_type = asset
            self._write_response(HTTPStatus.OK, body, content_type)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path.startswith("/api/"):
                self._handle_api_post(parsed.path)
                return
            self.send_error(HTTPStatus.NOT_FOUND, "API endpoint not found")

        def log_message(self, format: str, *args: Any) -> None:
            return

        def _handle_api(self, path: str, query: dict[str, list[str]]) -> None:
            try:
                if path == "/api/summary":
                    payload = self.service.get_summary()
                elif path == "/api/search":
                    payload = self.service.search(
                        scope=self._get_param(query, "scope", "album"),
                        query=self._get_param(query, "query", ""),
                        limit=self._get_int_param(query, "limit", 25),
                        match=self._get_param(query, "match", "all"),
                        filters={
                            key: value
                            for key in ("artist", "title", "year", "genre", "identifier")
                            if (value := self._get_param(query, key, ""))
                        },
                    )
                elif path == "/api/item":
                    identifier = self._require_param(query, "identifier")
                    payload = self.service.get_item_detail(identifier)
                elif path == "/api/album":
                    identifier = self._require_param(query, "identifier")
                    album_path = self._require_param(query, "album_path")
                    payload = self.service.get_album_detail(identifier, album_path)
                elif path == "/api/download/status":
                    download_id = self._get_param(query, "download_id", "")
                    if not download_id:
                        self._write_json(HTTPStatus.BAD_REQUEST, {"error": "Missing download_id"})
                        return
                    status = self.service.get_download_status(download_id)
                    if status is None:
                        self._write_json(HTTPStatus.NOT_FOUND, {"error": "Download not found"})
                        return
                    payload = status
                elif path == "/api/config":
                    payload = self.service.get_config()
                elif path == "/api/sync/status":
                    payload = self.service.get_sync_status()
                elif path == "/api/enrichment/pending":
                    limit = self._get_int_param(query, "limit", 50)
                    payload = self.service.get_pending_reviews(limit=limit)
                elif path == "/api/enrichment/possible-matches":
                    limit = self._get_int_param(query, "limit", 50)
                    payload = self.service.get_possible_matches(limit=limit)
                else:
                    self.send_error(HTTPStatus.NOT_FOUND, "API endpoint not found")
                    return
            except KeyError as error:
                self._write_json(HTTPStatus.NOT_FOUND, {"error": str(error)})
                return
            except ValueError as error:
                self._write_json(HTTPStatus.BAD_REQUEST, {"error": str(error)})
                return

            self._write_json(HTTPStatus.OK, payload)

        def _handle_api_post(self, path: str) -> None:
            content_length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(content_length).decode("utf-8")
            try:
                data = json.loads(body) if body else {}
            except json.JSONDecodeError as error:
                self._write_json(HTTPStatus.BAD_REQUEST, {"error": f"Invalid JSON: {error}"})
                return

            try:
                if path == "/api/download":
                    identifier = data.get("identifier") or ""
                    album_path = data.get("album_path") or ""
                    if not identifier or not album_path:
                        self._write_json(HTTPStatus.BAD_REQUEST, {"error": "Missing identifier or album_path"})
                        return
                    output_dir = data.get("output_dir", "./downloads")
                    resume = data.get("resume", True)
                    download_id = self.service.start_download(
                        identifier, album_path, output_dir, resume=resume
                    )
                    payload = {"download_id": download_id, "status": "started"}
                elif path == "/api/download/cancel":
                    download_id = data.get("download_id") or ""
                    if not download_id:
                        self._write_json(HTTPStatus.BAD_REQUEST, {"error": "Missing download_id"})
                        return
                    cancelled = self.service.cancel_download(download_id)
                    payload = {"download_id": download_id, "cancelled": cancelled}
                elif path == "/api/config":
                    key = data.get("key")
                    value = data.get("value")
                    if key is None or value is None:
                        self._write_json(HTTPStatus.BAD_REQUEST, {"error": "Missing key or value"})
                        return
                    payload = self.service.set_config(key, value)
                elif path == "/api/select-folder":
                    payload = self.service.select_folder()
                elif path == "/api/sync":
                    sources_path = data.get("sources_path", "sources.toml")
                    payload = self.service.start_sync(sources_path)
                elif path == "/api/enrichment/review":
                    identifier = data.get("identifier") or ""
                    album_path = data.get("album_path") or ""
                    action = data.get("action") or ""
                    if not identifier or not album_path or not action:
                        self._write_json(HTTPStatus.BAD_REQUEST, {"error": "Missing identifier, album_path, or action"})
                        return
                    if action not in ("confirm", "reject"):
                        self._write_json(HTTPStatus.BAD_REQUEST, {"error": "Action must be 'confirm' or 'reject'"})
                        return
                    confirmed_release_id = data.get("release_id")
                    payload = self.service.review_enrichment(identifier, album_path, action, confirmed_release_id)
                else:
                    self.send_error(HTTPStatus.NOT_FOUND, "API endpoint not found")
                    return
            except KeyError as error:
                self._write_json(HTTPStatus.NOT_FOUND, {"error": str(error)})
                return
            except Exception as error:
                self._write_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(error)})
                return

            self._write_json(HTTPStatus.OK, payload)

        @staticmethod
        def _get_param(query: dict[str, list[str]], key: str, default: str) -> str:
            values = query.get(key)
            if not values:
                return default
            return values[0]

        def _get_int_param(self, query: dict[str, list[str]], key: str, default: int) -> int:
            raw_value = self._get_param(query, key, str(default))
            try:
                return int(raw_value)
            except ValueError as error:
                raise ValueError(f"invalid integer for {key}: {raw_value}") from error

        def _require_param(self, query: dict[str, list[str]], key: str) -> str:
            value = self._get_param(query, key, "")
            if not value:
                raise ValueError(f"missing required parameter: {key}")
            return value

        def _write_json(self, status: HTTPStatus, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
            self._write_response(status, body, "application/json; charset=utf-8")

        def _write_response(self, status: HTTPStatus, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            _ = self.wfile.write(body)

    return MusicSearchGUIHandler


def _load_assets() -> dict[str, tuple[bytes, str]]:
    asset_root = resources.files("music_search").joinpath("gui_assets")
    return {
        route: (asset_root.joinpath(filename).read_bytes(), content_type)
        for route, (filename, content_type) in ASSET_FILES.items()
    }
