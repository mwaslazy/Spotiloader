#!/usr/bin/env python3
"""
Spotify Downloader launcher.

Run without arguments to open the interactive start menu:

    python start.py

Or pass a song, link or text file directly:

    python start.py "Blinding Lights"
    python start.py "The Weeknd - Starboy"
    python start.py "https://open.spotify.com/playlist/..."
    python start.py "songs.txt"
"""

from __future__ import annotations

import sys
from pathlib import Path


def _bootstrap() -> None:
    """Make sure the project root is importable when run from anywhere."""
    root_dir = Path(__file__).resolve().parent
    if str(root_dir) not in sys.path:
        sys.path.insert(0, str(root_dir))


def main() -> int:
    _bootstrap()

    # Any arguments keep the familiar command-line behaviour.
    if len(sys.argv) > 1:
        from spotify_downloader.cli import main as cli_main

        return cli_main()

    from spotify_downloader.ui import run_wizard

    return run_wizard()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\n  Cancelled.")
        raise SystemExit(130)
