# 🎵 Spotify YT-DLP Downloader

A fast, smart, and feature-rich Python tool to download songs from Spotify playlists, albums, and tracks using **yt-dlp** and YouTube Music matching.

---

## ✨ Features

- **Direct Song Name Search**: Just enter any song title (e.g. `Blinding Lights`, `The Weeknd - Starboy`, `Shape of You`) — the tool automatically searches, resolves high-definition album art & metadata, and downloads it!
- **Zero-Configuration Required**: Works right out of the box with Spotify playlists and tracks **without requiring any Spotify Developer API keys or login**.
- **Universal Text File Support (.txt / .csv / .tsv)**: Load tracks directly from any text file (e.g. `Artist - Title` per line, numbered lists, Spotify URLs, or YouTube links) with full iTunes metadata & cover art resolution!
- **Smart Audio Matching**: Uses duration comparison, artist & track title verification, and channel keywords (e.g. Official Topic / Audio vs live/covers/remixes) to pick the best matching YouTube audio.
- **High-Quality Audio & Format Support**: Convert to `mp3` (up to 320 kbps), `m4a`, `flac` (lossless), `opus`, or `wav`.
- **Automatic Metadata & Cover Art Tagging**: Automatically embeds Song Title, Artists, Album, Year, Track Number, and high-resolution album cover artwork into each downloaded file.
- **Multi-threaded Downloads**: Parallel downloading with configurable worker threads (`-t 2` to `-t 4`) for fast downloads without triggering YouTube rate limits.
- **Smart Skip (Deduplication)**: Skips already-downloaded tracks so you can safely re-run the tool to sync updated playlists.
- **M3U8 Playlist Generation**: Automatically creates a `.m3u8` playlist file in the download directory so you can import the entire playlist into VLC, Windows Media Player, Winamp, or Foobar2000.
- **Auto-Detection of FFmpeg**: Automatically locates FFmpeg on Windows (system PATH, Nickvision Parabolic, WinGet, Chocolatey, etc.) or accepts custom `--ffmpeg-path`.
- **Friendly Start Menu & CLI Modes**: Launch `start.py` for a guided menu with live autocomplete and remembered settings, or use full command-line arguments.
- **Large Playlist Support (>100 songs)**: Supports optional Spotify Developer API credentials (`client_id` & `client_secret`) to paginate through playlists of unlimited size.

---

## 🚀 Quick Start

### 1. Requirements

- Python 3.8+
- Dependencies:
  ```bash
  pip install -r requirements.txt
  ```
  *(Packages: `yt-dlp`, `mutagen`)*

- **FFmpeg**: Required for audio conversion (MP3/M4A/FLAC).
  - If you have Parabolic, FFmpeg is already detected automatically!
  - Or install via WinGet: `winget install Gyan.FFmpeg`
  - Or specify path manually: `--ffmpeg-path "C:\path\to\ffmpeg.exe"`

---

## 💻 Usage

### Start Menu (easiest)

Run the launcher without arguments:
```bash
python start.py
```

You get a small menu where you can:
1. Type a song name or paste a Spotify / YouTube Music link (with live autocomplete)
2. Pick a `.txt` / `.csv` / `.tsv` file with one song per line
3. Change the audio format, bitrate, parallel threads, save folder and YouTube cookies

Settings are remembered in `config.json`, and the menu returns after each download so you can queue up more music.

---

### Command-Line Mode

#### Download any song directly by name:
```bash
python main.py "Blinding Lights"
# Or with artist:
python main.py "The Weeknd - Starboy"
```

#### Download from any Text File (.txt):
```bash
python main.py "C:\Users\Mj\Downloads\TOP ENGLISH SONGS OF ALL TIME🔥♥️😍‼.txt"
```

#### Download a public Spotify Playlist:
```bash
python main.py "https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M"
```

#### Download in FLAC lossless quality to a custom folder:
```bash
python main.py "https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M" -f flac -o "D:/Music/TopHits"
```

#### Download with 4 parallel threads:
```bash
python main.py "https://open.spotify.com/playlist/..." -t 4
```

#### Download only the first 5 tracks:
```bash
python main.py "https://open.spotify.com/playlist/..." --limit 5
```

#### Dry-Run Mode (Preview matched YouTube songs without downloading):
```bash
python main.py "https://open.spotify.com/playlist/..." --dry-run
```

---

## ⚙️ Command-Line Flags

| Flag | Short | Default | Description |
|---|---|---|---|
| `url` | - | `None` | Spotify Playlist, Album, or Track URL / URI |
| `--output` | `-o` | `./downloads/<playlist>` | Target directory for saved songs |
| `--format` | `-f` | `flac` | Audio format (`mp3`, `m4a`, `flac`, `opus`, `wav`) |
| `--quality` | `-q` | `320` | Audio bitrate quality in kbps (`320`, `256`, `192`, `128`) |
| `--threads` | `-t` | `2` | Number of parallel download threads (recommended: 2-4) |
| `--limit` | - | `None` | Download only the first N songs |
| `--ffmpeg-path` | - | Auto | Custom path to FFmpeg binary or bin folder |
| `--dry-run` | - | `False` | Search & preview matches without downloading |
| `--overwrite` | - | `False` | Overwrite existing tracks instead of skipping |
| `--no-tags` | - | `False` | Disable ID3/M4A metadata & cover art embedding |
| `--no-m3u` | - | `False` | Disable `.m3u8` playlist file generation |
| `--client-id` | - | `None` | Spotify Developer Client ID (optional) |
| `--client-secret` | - | `None` | Spotify Developer Client Secret (optional) |

---

## 🔑 Optional: Spotify Developer API (For 100+ Track Playlists)

For standard playlists (up to 100 tracks), zero setup is required. For huge playlists (>100 tracks), you can optionally provide Spotify API credentials:

1. Create a free app at [Spotify Developer Dashboard](https://developer.spotify.com/dashboard).
2. Copy your **Client ID** and **Client Secret**.
3. Provide them via environment variables:
   ```bash
   set SPOTIPY_CLIENT_ID=your_client_id
   set SPOTIPY_CLIENT_SECRET=your_client_secret
   ```
   Or pass them directly:
   ```bash
   python main.py "https://open.spotify.com/playlist/..." --client-id "..." --client-secret "..."
   ```

---

## 📂 Project Architecture

```
spotify_downloader/
├── cli.py             # Argument parsing and shared download pipeline
├── ui.py              # Interactive start menu, settings and console styling
├── downloader.py      # Multi-threaded download engine & M3U8 generation
├── audio_matcher.py   # Intelligent YouTube search scoring & ranking
├── spotify_client.py  # Zero-auth embed scraper & official Spotify Web API
├── tagger.py          # ID3 / MP4 / FLAC metadata & cover art embedder
├── utils.py           # Filename sanitization, ffmpeg discovery, and colors
├── main.py            # CLI entry point
├── requirements.txt   # Dependencies
└── README.md          # Documentation
```
