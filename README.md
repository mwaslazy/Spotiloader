# Spotiloader

A Python tool to download songs from Spotify playlists, albums, tracks, text files, or plain song names using **yt-dlp** and smart YouTube Music matching, with automatic metadata and cover-art tagging.

## Quick Start

1. Install the dependencies (Python 3.8+ and FFmpeg are required):

   ```bash
   pip install -r spotify_downloader/requirements.txt
   ```

2. Launch the interactive start menu:

   ```bash
   python start.py
   ```

   Or double-click `Download Song.bat` on Windows.

3. Or run from the command line:

   ```bash
   python start.py "The Weeknd - Blinding Lights"
   python start.py "https://open.spotify.com/playlist/..."
   python start.py "songs.txt"
   ```

## Optional: Spotify Developer Credentials

Public playlists with up to 100 tracks work without any credentials. For larger playlists, copy `config.example.json` to `config.json` and fill in your own **Client ID** and **Client Secret** from the [Spotify Developer Dashboard](https://developer.spotify.com/dashboard). You can also set the `SPOTIPY_CLIENT_ID` and `SPOTIPY_CLIENT_SECRET` environment variables.

`config.json` is git-ignored and should never be committed.

## Documentation

See [`spotify_downloader/README.md`](spotify_downloader/README.md) for the full feature list, command-line flags, and project architecture.

## Disclaimer

This tool is intended for personal use with content you are legally entitled to download. Please respect copyright laws and the terms of service of the platforms involved.
