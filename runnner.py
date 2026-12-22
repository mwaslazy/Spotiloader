"""
Quick runner for Spotify, Song Name, & Text File YT-DLP Downloader.
You can run this directly in VS Code by clicking the Run / Play button.

Supports:
- Any song name (e.g. "Blinding Lights", "The Weeknd - Starboy")
- Any local text file (.txt, .csv, .tsv) containing song names or links
- Spotify Playlist, Album, or Track URLs
"""
import os
import sys
from pathlib import Path

# Add project root to sys.path
root_dir = Path(__file__).resolve().parent
if str(root_dir) not in sys.path:
    sys.path.insert(0, str(root_dir))

# Configure input source: can be a song name, local .txt file path, or Spotify URL
# --------------------------------------------------------------------------
# Song name example:
SOURCE = "The Weeknd - Blinding Lights"
# SOURCE = "Starboy"

# Text file example:
# SOURCE = r"C:\path\to\songs.txt"

# Spotify URL example:
# SOURCE = "https://open.spotify.com/playlist/5muSk2zfZQ3LI70S64jbrX7"
# --------------------------------------------------------------------------

# Optional Spotify Developer credentials.
# Leave empty to use the SPOTIPY_CLIENT_ID / SPOTIPY_CLIENT_SECRET environment
# variables or a local config.json file instead (see config.example.json).
CLIENT_ID = os.environ.get("SPOTIPY_CLIENT_ID", "")
CLIENT_SECRET = os.environ.get("SPOTIPY_CLIENT_SECRET", "")

# Download settings
FORMAT = "flac"      # options: flac, mp3, m4a, opus, wav
QUALITY = "320"      # options: 320, 256, 192, 128
THREADS = "2"        # parallel download threads (2 to 4 recommended)

sys.argv = [
    "runnner.py",
    SOURCE,
    "--format", FORMAT,
    "--quality", QUALITY,
    "--threads", THREADS,
]
if CLIENT_ID and CLIENT_SECRET:
    sys.argv += ["--client-id", CLIENT_ID, "--client-secret", CLIENT_SECRET]

from spotify_downloader.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
