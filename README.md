# music-search

Local FLAC search engine and download manager for Archive.org music collections. Index, search, download, and normalize — all from a web GUI or CLI.

---

## What it does

| Feature | Description |
|---|---|
| **Index** | Fetches metadata from Archive.org and indexes FLAC collections into SQLite with FTS5 full-text search |
| **Search** | Sub-millisecond album/item search by artist, title, year, genre — purely local, no network calls |
| **Download** | Download full albums as FLAC with resume support and progress tracking |
| **Normalize** | Auto-fixes FLAC tags (ALBUMARTIST, TRACKTOTAL) after download |
| **Enrich** | Match albums against MusicBrainz for canonical metadata |
| **Web GUI** | Browser-based interface at `http://localhost:8765` with search, detail view, download, and normalization badges |

## Requirements

| Dependency | Version | Purpose | Install |
|---|---|---|---|
| Python | 3.11+ | Runtime | System package |
| [uv](https://docs.astral.sh/uv/) | latest | Package manager | `curl -LsSf https://astral.sh/uv/install.sh \| sh` |
| metaflac | any | FLAC tag normalization | `pacman -S flac` / `apt install flac` |
| ffmpeg | any | Format detection (optional) | `pacman -S ffmpeg` / `apt install ffmpeg` |

## Installation

### 1. Clone

```bash
git clone https://github.com/Amplustomp/music-search.git
cd music-search
```

### 2. Set up environment

```bash
uv venv
uv pip install -e .
```

### 3. Configure storage

The database and downloads can grow to multi-GB. If your home partition is limited, store them on a larger disk:

```bash
# Create directories on your large disk
mkdir -p /mnt/ssd-data/music-search/downloads

# Symlink from the project directory
ln -s /mnt/ssd-data/music-search/downloads ./downloads
ln -s /mnt/ssd-data/music-search/music-search.sqlite ./music-search.sqlite
```

### 4. Configure download path

```bash
mkdir -p ~/.config/music-search
cat > ~/.config/music-search/config.json << 'EOF'
{
  "download_path": "/mnt/ssd-data/music-search/downloads"
}
EOF
```

If you're using the default `./downloads` inside the project, skip this step.

### 5. Ingest data

```bash
# Index the Redtopia FLAC series (11 items, ~770k files)
music-search ingest-series \
  --db music-search.sqlite \
  --prefix redtopia-flac \
  --start 1 --end 11
```

This fetches metadata from Archive.org and stores it locally. Takes a few minutes depending on network speed.

### 6. Build search indexes

```bash
music-search rebuild-search --db music-search.sqlite
```

This is **required** after ingestion. It builds the FTS5 full-text indexes and normalizes search data. Without it, searches will be extremely slow.

### 7. Launch the GUI

```bash
python run_gui.py
```

Open **http://localhost:8765** in your browser.

---

## Quick verification

After setup, confirm everything works:

```bash
# CLI search — should return results in <5ms
music-search search --db music-search.sqlite --scope album "metallica"

# GUI — open in browser
python run_gui.py
# → http://localhost:8765
```

---

## Usage

### Web GUI

1. **Search** — Type an artist, album, or year in the search bar
2. **Inspect** — Click a result to see files, manifest, and metadata
3. **Download** — Click "Download album" to fetch FLAC files
4. **Normalize** — Tags are auto-fixed after download

Downloaded albums show a **Descargado** badge. Normalized albums show a **Normalizado** badge. The download button is disabled for albums you already have.

### CLI

```bash
# Search
music-search search --db music-search.sqlite "pink floyd"
music-search search --db music-search.sqlite --scope album --artist Saurom --title Vida
music-search search --db music-search.sqlite --scope album "artist:radiohead year:1997"

# Ingest
music-search ingest --db music-search.sqlite redtopia-flac-01
music-search ingest-series --db music-search.sqlite --prefix redtopia-flac --start 1 --end 11

# Rebuild indexes (run after ingestion or if search is slow)
music-search rebuild-search --db music-search.sqlite

# MusicBrainz enrichment
music-search enrich-musicbrainz --db music-search.sqlite --limit 25

# Generate download manifest
music-search manifest --db music-search.sqlite --scope album "redtopia-flac-06:Metallica - St. Anger (2003) CD FLAC"
```

---

## How search works

```
Archive.org ──ingest──► SQLite tables (items, albums, files)
                                │
                          rebuild-search
                                │
                         FTS5 indexes (albums_fts, items_fts)
                                │
                    ┌───────────┴───────────┐
                    │                       │
                 CLI search            Web GUI (:8765)
```

- **FTS5 with Porter tokenizer** — full-text search with English stemming
- **Content-less FTS** — indexes are rebuilt via `rebuild-search`, not auto-synced
- **Scoring** — results ranked by match quality: exact title > title prefix > artist > year > general text
- **No network calls during search** — everything is local after ingestion

---

## Project structure

```
music-search/
├── run_gui.py                  # GUI launcher
├── sources.toml                # Archive.org series definitions
├── pyproject.toml              # Python package config
├── src/music_search/
│   ├── index.py                # SQLite schema, FTS5, search logic
│   ├── archive_client.py       # Archive.org API client
│   ├── cli.py                  # CLI commands
│   ├── gui.py                  # HTTP server
│   ├── gui_service.py          # Business logic for the GUI
│   ├── gui_assets/             # Embedded HTML/CSS/JS
│   ├── downloader.py           # Album download with resume
│   ├── flac_normalization.py   # FLAC tag fixing
│   ├── post_download.py        # Post-download processing
│   ├── enrichment.py           # MusicBrainz matching
│   ├── manifest.py             # Download manifest generation
│   ├── filters.py              # File filtering (original FLAC only)
│   ├── config.py               # User preferences persistence
│   ├── backoff.py              # HTTP retry with backoff
│   └── models.py               # Data models
└── tests/                      # Test suite
```

---

## Configuration

### `sources.toml` — Archive.org series

```toml
[[series]]
name = "Redtopia FLAC Collection"
prefix = "redtopia-flac"
start = 1
end = 11
description = "Redtopia FLAC music archive series"
```

### `~/.config/music-search/config.json` — User preferences

```json
{
  "download_path": "/mnt/ssd-data/music-search/downloads",
  "max_concurrent_downloads": "2"
}
```

---

## Troubleshooting

| Problem | Solution |
|---|---|
| Search is slow (>1s) | Run `music-search rebuild-search --db music-search.sqlite` |
| GUI not detecting downloads | Restart the GUI — download path is cached on startup. Verify `download_path` in config |
| `database disk image is malformed` | Delete DB and re-ingest from Archive.org (see below) |
| Port 8765 in use | `fuser -k 8765/tcp` |
| `metaflac` not found | Install FLAC tools: `pacman -S flac` or `apt install flac` |

### Database recovery

If the database gets corrupted (e.g. interrupted during write):

```bash
rm music-search.sqlite
music-search ingest-series --db music-search.sqlite --prefix redtopia-flac --start 1 --end 11
music-search rebuild-search --db music-search.sqlite
```

### Storage note

The database grows with ingestion (~1 GB for 8k albums). The downloads directory grows with usage. Keep both on a partition with ample space. The `music-search.sqlite` and `downloads/` paths can be symlinked to a larger disk.

---

## License

[MIT](LICENSE) — Free to use, modify, and distribute. Credit the original source: [github.com/Amplustomp/music-search](https://github.com/Amplustomp/music-search)
