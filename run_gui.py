#!/usr/bin/env python3
"""Start the music-search GUI server.

Usage:
    python run_gui.py [--host HOST] [--port PORT] [--db DB_PATH]
"""

import argparse
import sys
from pathlib import Path

project_root = Path(__file__).resolve().parent
sys.path.insert(0, str(project_root / "src"))

from music_search.gui import serve_gui


def main() -> int:
    parser = argparse.ArgumentParser(description="music-search GUI server")
    parser.add_argument("--host", default="0.0.0.0", help="Bind address (default: 0.0.0.0)")
    parser.add_argument("--port", type=int, default=8765, help="Port (default: 8765)")
    parser.add_argument("--db", default=str(project_root / "music-search.sqlite"), help="SQLite database path")
    parser.add_argument("--open-browser", action="store_true", help="Open browser on start")
    args = parser.parse_args()

    serve_gui(args.db, host=args.host, port=args.port, open_browser=args.open_browser)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
