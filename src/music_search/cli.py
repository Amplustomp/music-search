from __future__ import annotations

import argparse
import logging
import sys

from .archive_client import ArchiveClient, expand_series
from .backoff import RetryPolicy
from .config import Config
from .enrichment import MusicBrainzClient, MusicBrainzEnricher
from .gui import serve_gui
from .index import ArchiveIndex
from .manifest import create_manifest

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="music-search")
    parser.add_argument("--db", default="music-search.sqlite", help="SQLite database path")
    parser.add_argument("--log-level", default="WARNING", help="Logging level")
    parser.add_argument("--min-interval", type=float, default=1.5, help="Minimum seconds between requests")
    parser.add_argument("--max-retries", type=int, default=4, help="Retry count for transient HTTP errors")

    local_common = argparse.ArgumentParser(add_help=False)
    local_common.add_argument("--db", default=argparse.SUPPRESS, help="SQLite database path")
    local_common.add_argument("--log-level", default=argparse.SUPPRESS, help="Logging level")
    local_common.add_argument("--min-interval", type=float, default=argparse.SUPPRESS, help="Minimum seconds between requests")
    local_common.add_argument("--max-retries", type=int, default=argparse.SUPPRESS, help="Retry count for transient HTTP errors")

    sub = parser.add_subparsers(dest="command", required=True)

    ingest = sub.add_parser("ingest", parents=[local_common], help="Fetch and index one or more Archive.org identifiers")
    ingest.add_argument("identifiers", nargs="+", help="Archive.org item identifiers")

    series = sub.add_parser("ingest-series", parents=[local_common], help="Fetch and index a numeric identifier range")
    series.add_argument("--prefix", default="redtopia-flac", help="Identifier prefix")
    series.add_argument("--start", type=int, default=1, help="First series number")
    series.add_argument("--end", type=int, default=11, help="Last series number")
    series.add_argument("--width", type=int, default=2, help="Zero padding width")

    search = sub.add_parser("search", parents=[local_common], help="Search the local index")
    search.add_argument("query", nargs="?", default="", help="Search term (omit to list indexed records)")
    search.add_argument("--scope", choices=("item", "album"), default="item", help="Search items or derived albums")
    search.add_argument("--limit", type=int, default=20, help="Max results")
    search.add_argument("--artist", help="Filter by artist/creator tokens")
    search.add_argument("--title", help="Filter by album/item title tokens")
    search.add_argument("--year", help="Filter by release year")
    search.add_argument("--genre", help="Filter by local genre/subject tokens")
    search.add_argument("--identifier", help="Filter by identifier tokens")
    search.add_argument("--match", choices=("all", "any"), default="all", help="Require all or any free-text tokens")
    search.add_argument("--show-score", action="store_true", help="Print the internal relevance score")

    manifest = sub.add_parser("manifest", parents=[local_common], help="Generate a download manifest")
    manifest.add_argument("targets", nargs="+", help="Item identifiers or '<identifier>:<album_path>' targets")
    manifest.add_argument("--scope", choices=("item", "album"), default="item", help="Manifest scope")
    manifest.add_argument("--format", choices=("text", "json"), default="text", help="Output format")

    enrich = sub.add_parser("enrich-musicbrainz", parents=[local_common], help="Enrich a bounded pilot batch from MusicBrainz")
    enrich.add_argument("--limit", type=int, default=25, help="Max albums to enrich in one run")
    enrich.add_argument("--refresh", action="store_true", help="Refresh albums that already have enrichment rows")
    enrich.add_argument("--identifier", action="append", dest="identifiers", help="Restrict to one or more item identifiers")
    enrich.add_argument("--min-confidence", type=float, default=0.80, help="Minimum heuristic confidence to persist a match")
    enrich.add_argument("--mb-min-interval", type=float, default=1.1, help="Minimum seconds between MusicBrainz requests")
    enrich.add_argument("--mb-max-retries", type=int, default=4, help="Retry count for transient MusicBrainz HTTP errors")
    enrich.add_argument(
        "--mb-user-agent",
        default="music-search/0.1.0 (local enrichment)",
        help="User-Agent string sent to MusicBrainz",
    )

    gui = sub.add_parser("gui", parents=[local_common], help="Launch the local browser UI")
    gui.add_argument("--host", default="127.0.0.1", help="Host to bind the local GUI server")
    gui.add_argument("--port", type=int, default=8765, help="Port to bind the local GUI server")
    gui.add_argument("--no-browser", action="store_true", help="Do not open the browser automatically")

    sync = sub.add_parser("sync", parents=[local_common], help="Sync database from sources config (TOML)")
    sync.add_argument("--sources", default="sources.toml", help="Path to sources TOML config")
    sync.add_argument("--refresh", action="store_true", help="Force refresh/re-ingest existing items")

    download = sub.add_parser("download", parents=[local_common], help="Download album files from Archive.org")
    download.add_argument("targets", nargs="+", help="Album targets as '<identifier>:<album_path>'")
    download.add_argument("--output", "-o", default="downloads", help="Output directory for downloaded files")
    download.add_argument("--no-resume", action="store_true", help="Do not resume partial downloads")

    config_cmd = sub.add_parser("config", help="Manage configuration settings")
    config_sub = config_cmd.add_subparsers(dest="config_action", required=True)

    config_get = config_sub.add_parser("get", help="Get a configuration value")
    config_get.add_argument("key", help="Configuration key to retrieve")

    config_set = config_sub.add_parser("set", help="Set a configuration value")
    config_set.add_argument("key", help="Configuration key to set")
    config_set.add_argument("value", help="Value to set")

    config_sub.add_parser("list", help="List all configuration values")

    backfill = sub.add_parser("backfill-albums", parents=[local_common], help="Rebuild derived album fields from scratch")
    backfill.add_argument("--batch-size", type=int, default=1000, help="Progress report interval")
    backfill.add_argument("--dry-run", action="store_true", help="Report count only, do not modify database")

    rebuild_search = sub.add_parser("rebuild-search", parents=[local_common], help="Rebuild search data and FTS5 indexes")
    rebuild_search.add_argument("--batch-size", type=int, default=1000, help="Progress report interval")

    normalize = sub.add_parser("normalize", parents=[local_common], help="Normalize FLAC tags in a local directory")
    normalize.add_argument("directory", help="Path to the album directory to normalize")
    normalize.add_argument("--recursive", "-r", action="store_true", help="Recursively normalize all subdirectories containing FLAC files")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(level=getattr(logging, args.log_level.upper(), logging.WARNING))

    if args.command == "gui":
        return serve_gui(args.db, host=args.host, port=args.port, open_browser=not args.no_browser)

    index = ArchiveIndex(args.db)
    try:
        if args.command == "ingest":
            client = ArchiveClient(policy=RetryPolicy(min_interval=args.min_interval, max_retries=args.max_retries))
            return _cmd_ingest(index, client, args.identifiers)
        if args.command == "ingest-series":
            client = ArchiveClient(policy=RetryPolicy(min_interval=args.min_interval, max_retries=args.max_retries))
            identifiers = expand_series(args.prefix, args.start, args.end, args.width)
            return _cmd_ingest(index, client, identifiers)
        if args.command == "search":
            if not _check_db_populated(index):
                return _report_empty_db(args.db)
            return _cmd_search(
                index,
                args.query,
                args.limit,
                args.scope,
                artist=args.artist,
                title=args.title,
                year=args.year,
                genre=args.genre,
                identifier=args.identifier,
                match=args.match,
                show_score=args.show_score,
            )
        if args.command == "manifest":
            if not _check_db_populated(index):
                return _report_empty_db(args.db)
            client = ArchiveClient(policy=RetryPolicy(min_interval=args.min_interval, max_retries=args.max_retries))
            print(create_manifest(args.targets, index, client, output_format=args.format, scope=args.scope))
            return 0
        if args.command == "enrich-musicbrainz":
            if not _check_db_populated(index):
                return _report_empty_db(args.db)
            return _cmd_enrich_musicbrainz(
                index,
                limit=args.limit,
                refresh=args.refresh,
                identifiers=args.identifiers,
                min_confidence=args.min_confidence,
                min_interval=args.mb_min_interval,
                max_retries=args.mb_max_retries,
                user_agent=args.mb_user_agent,
            )
        if args.command == "sync":
            client = ArchiveClient(policy=RetryPolicy(min_interval=args.min_interval, max_retries=args.max_retries))
            return _cmd_sync(index, client, args.sources, refresh=args.refresh)
        if args.command == "download":
            if not _check_db_populated(index):
                return _report_empty_db(args.db)
            client = ArchiveClient(policy=RetryPolicy(min_interval=args.min_interval, max_retries=args.max_retries))
            return _cmd_download(index, client, args.targets, args.output, resume=not args.no_resume)
        if args.command == "config":
            return _cmd_config(args.config_action, args.key if hasattr(args, "key") else None, args.value if hasattr(args, "value") else None)
        if args.command == "backfill-albums":
            return _cmd_backfill(index, batch_size=args.batch_size, dry_run=args.dry_run)
        if args.command == "rebuild-search":
            return _cmd_rebuild_search(index, batch_size=args.batch_size)
        if args.command == "normalize":
            return _cmd_normalize(args.directory, recursive=args.recursive)
        parser.error("unknown command")
        return 2
    finally:
        index.close()


def _check_db_populated(index: ArchiveIndex) -> bool:
    """Return True if the database has any items or albums, False if empty."""
    items_count = index.conn.execute("SELECT COUNT(*) FROM items").fetchone()[0]
    albums_count = index.conn.execute("SELECT COUNT(*) FROM albums").fetchone()[0]
    return int(items_count) > 0 or int(albums_count) > 0


def _report_empty_db(db_path: str) -> int:
    """Print helpful message when database is empty and return exit code 1."""
    print(
        "Error: Database is empty. No items or albums have been indexed.\n"
        "Run the following command to populate the database:\n"
        f"  music-search sync --db {db_path} --sources sources.toml",
        file=sys.stderr,
    )
    return 1


def _cmd_ingest(index: ArchiveIndex, client: ArchiveClient, identifiers: list[str]) -> int:
    for identifier in identifiers:
        archive_item = client.fetch_item(identifier)
        index.upsert_item(archive_item)
        print(f"indexed {identifier}: {len(archive_item.files)} files")
    return 0


def _cmd_search(
    index: ArchiveIndex,
    query: str,
    limit: int,
    scope: str,
    *,
    artist: str | None,
    title: str | None,
    year: str | None,
    genre: str | None,
    identifier: str | None,
    match: str,
    show_score: bool,
) -> int:
    filters = {
        key: value
        for key, value in {
            "artist": artist,
            "title": title,
            "year": year,
            "genre": genre,
            "identifier": identifier,
        }.items()
        if value
    }
    if scope == "album":
        for row in index.search_albums(query, limit=limit, filters=filters, match=match):
            display = row["album_path"]
            if row["album_artist"] and row["album_name"]:
                display = f"{row['album_artist']} - {row['album_name']}"
            year_text = row["release_year"] or (row["date"] or "")[:4]
            prefix = f"{int(row['score'])}\t" if show_score else ""
            print(f"{prefix}{row['identifier']}:{row['album_path']}\t{display}\t{row['file_count']} files\t{year_text}")
        return 0
    for row in index.search(query, limit=limit, filters=filters, match=match):
        year_text = (row["date"] or "")[:4]
        creator_text = row["creator"] or ""
        prefix = f"{int(row['score'])}\t" if show_score else ""
        print(f"{prefix}{row['identifier']}\t{row['title'] or ''}\t{creator_text}\t{year_text}")
    return 0


def _cmd_enrich_musicbrainz(
    index: ArchiveIndex,
    *,
    limit: int,
    refresh: bool,
    identifiers: list[str] | None,
    min_confidence: float,
    min_interval: float,
    max_retries: int,
    user_agent: str,
) -> int:
    client = MusicBrainzClient(
        index,
        user_agent=user_agent,
        policy=RetryPolicy(min_interval=min_interval, max_retries=max_retries),
    )
    enricher = MusicBrainzEnricher(index, client, min_confidence=min_confidence)
    result = enricher.enrich_batch(limit=limit, refresh=refresh, identifiers=identifiers)
    for outcome in result.outcomes:
        if outcome.match_state == "matched":
            print(
                f"matched\t{outcome.confidence_score:.2f}\t{outcome.identifier}:{outcome.album_path}\t"
                f"{outcome.canonical_artist or ''} - {outcome.canonical_title or ''}\t{outcome.release_id or ''}"
            )
            continue
        print(
            f"{outcome.match_state}\t{outcome.confidence_score:.2f}\t{outcome.identifier}:{outcome.album_path}\t"
            f"{outcome.query_artist or ''} - {outcome.query_title}"
        )
    print(
        f"summary\tprocessed={len(result.outcomes)}\tmatched={result.matched}\t"
        f"possible_match={result.possible_match}\tno_match={result.no_match}\terrors={result.errors}\tcache_hits={result.cache_hits}\t"
        f"live_requests={result.live_requests}"
    )
    return 0 if result.errors == 0 else 1


def _cmd_sync(index: ArchiveIndex, client: ArchiveClient, sources_path: str, *, refresh: bool) -> int:
    """Sync database from sources TOML config file."""
    import pathlib
    path = pathlib.Path(sources_path)
    if not path.exists():
        print(f"Error: sources file not found: {sources_path}")
        return 1

    with open(path, "rb") as f:
        config = tomllib.load(f)

    series_list = config.get("series", [])
    if not series_list:
        print("Warning: no series defined in sources config")
        return 0

    all_identifiers: list[str] = []
    for series in series_list:
        prefix = series.get("prefix", "")
        start = series.get("start", 1)
        end = series.get("end", 1)
        width = series.get("width", 2)
        name = series.get("name", prefix)
        print(f"Syncing series: {name} ({prefix}, {start}-{end})")
        identifiers = expand_series(prefix, start, end, width)
        all_identifiers.extend(identifiers)

    print(f"Total identifiers to sync: {len(all_identifiers)}")
    return _cmd_ingest(index, client, all_identifiers)


def _cmd_download(
    index: ArchiveIndex,
    client: ArchiveClient,
    targets: list[str],
    output_dir: str,
    *,
    resume: bool,
) -> int:
    from pathlib import Path
    from .downloader import AlbumDownloader
    from .post_download import process_download, format_normalization_summary

    effective_output_dir = output_dir
    
    if sys.stdin.isatty() and output_dir == "downloads":
        cfg = Config()
        default_path = cfg.get("download_path", "./downloads")
        try:
            user_input = input(f"Download to [{default_path}]: ").strip()
            if user_input:
                effective_output_dir = user_input
                cfg.set("download_path", effective_output_dir)
            else:
                effective_output_dir = default_path
        except (EOFError, KeyboardInterrupt):
            print("\nDownload cancelled", file=sys.stderr)
            return 1
    elif not sys.stdin.isatty() and output_dir == "downloads":
        cfg = Config()
        effective_output_dir = cfg.get("download_path", "./downloads")

    output_path = Path(effective_output_dir)
    output_path.mkdir(parents=True, exist_ok=True)

    downloader = AlbumDownloader(
        index,
        client,
        output_path,
        resume=resume,
        on_progress=lambda name, downloaded, total: print(f"  {name}: {downloaded}/{total} bytes", file=sys.stderr),
    )

    for target in targets:
        print(f"Downloading: {target}")
        result = downloader.download_album(target)
        if result["status"] == "ok":
            print(f"  Saved to: {result['album_dir']}")
            print(f"  Files: {result['files']}, Bytes: {result['bytes']}")
            
            norm_result = process_download(Path(result['album_dir']))
            summary = format_normalization_summary(norm_result)
            print(f"  {summary}")
        else:
            print(f"  Error: {result.get('error', 'unknown')}")
            return 1

    return 0


def _cmd_config(action: str, key: str | None, value: str | None) -> int:
    cfg = Config()

    if action == "get":
        if not key:
            print("Error: key is required for 'get'", file=sys.stderr)
            return 1
        val = cfg.get(key)
        if val is not None:
            print(val)
        else:
            print(f"Key '{key}' not found", file=sys.stderr)
            return 1

    elif action == "set":
        if not key or value is None:
            print("Error: both key and value are required for 'set'", file=sys.stderr)
            return 1
        cfg.set(key, value)
        print(f"Set {key} = {value}")

    elif action == "list":
        all_cfg = cfg.list_all()
        if all_cfg:
            for k, v in sorted(all_cfg.items()):
                print(f"{k} = {v}")
        else:
            print("No configuration values set")

    return 0


def _cmd_backfill(index: ArchiveIndex, *, batch_size: int, dry_run: bool) -> int:
    items, albums = index.backfill_all_albums(batch_size=batch_size, dry_run=dry_run)
    if dry_run:
        print(f"Dry run: {items} identifiers would be processed")
    else:
        print(f"Backfill completed: {items} identifiers, {albums} albums updated")
    return 0


def _cmd_rebuild_search(index: ArchiveIndex, *, batch_size: int) -> int:
    items, albums = index.backfill_all_albums(batch_size=batch_size)
    print(f"Backfill completed: {items} identifiers, {albums} albums updated")
    print("Rebuilding FTS5 indexes...")
    index.rebuild_fts()
    print("FTS5 indexes rebuilt")
    print("Running VACUUM...")
    index.conn.execute("VACUUM")
    print("VACUUM completed")
    return 0


def _cmd_normalize(directory: str, recursive: bool = False) -> int:
    from pathlib import Path
    from .post_download import process_download, format_normalization_summary
    path = Path(directory)
    if not path.exists():
        print(f"Error: Directory does not exist: {directory}", file=sys.stderr)
        return 1

    if recursive:
        flac_dirs = sorted(list({p.parent for p in path.rglob("*.flac")}))
        if not flac_dirs:
            print(f"No FLAC files found in {directory}", file=sys.stderr)
            return 0

        print(f"Found {len(flac_dirs)} directories with FLAC files. Normalizing...")
        total_changes = {}
        errors = []
        for d in flac_dirs:
            rel_path = d.relative_to(path) if d != path else d.name
            print(f"  Processing: {rel_path}")
            result = process_download(d)
            if result["errors"]:
                errors.extend(result["errors"])
            for k, v in result["changes"].items():
                total_changes[k] = total_changes.get(k, 0) + v

        print(f"\nRecursive normalization complete. Total changes: {total_changes}")
        if errors:
            print(f"Errors encountered:\n" + "\n".join(errors), file=sys.stderr)
            return 1
        return 0
    else:
        result = process_download(path)
        print(format_normalization_summary(result))
        return 0 if not result["errors"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
