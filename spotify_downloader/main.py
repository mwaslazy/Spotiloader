#!/usr/bin/env python3
"""
Spotify YT-DLP Downloader Entry Point
Run directly with:
    python main.py
or with arguments:
    python main.py "https://open.spotify.com/playlist/..."
"""

import sys
from pathlib import Path

# Ensure the package root is in sys.path
package_dir = Path(__file__).resolve().parent
if str(package_dir.parent) not in sys.path:
    sys.path.insert(0, str(package_dir.parent))

from spotify_downloader.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
