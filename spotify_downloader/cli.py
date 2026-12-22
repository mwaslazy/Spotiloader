"""
Command line interface and shared download pipeline for the Spotify Downloader.

The interactive start screen lives in :mod:`spotify_downloader.ui`; both the
menu and the command-line flags feed into :func:`execute_download`.
"""

import argparse
import sys
from pathlib import Path
from typing import Optional, Tuple

from .spotify_client import SpotifyExtractor
from .downloader import SpotifyDownloader
from .ui import note, print_banner, print_status


def parse_args():
    parser = argparse.ArgumentParser(
        description="Download songs from Spotify (playlists, albums, tracks), direct song name queries, or local text files (.txt) using yt-dlp.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=r"""Examples:
  python start.py "Blinding Lights"
  python start.py "The Weeknd - Starboy"
  python start.py "https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M"
  python start.py "C:\Users\Mj\Downloads\songs.txt"
  python start.py "songs.txt" -f flac -o "./my_music"
  python start.py --dry-run "Shape of You"
  python start.py (opens the interactive start menu)
""",
    )

    parser.add_argument(
        "url",
        nargs="?",
        default=None,
        help="Spotify Playlist, Album, or Track URL / URI, song name (e.g. 'Blinding Lights'), or path to a local text file (.txt)",
    )
    parser.add_argument(
        "-o", "--output",
        default=None,
        help="Destination directory for downloaded tracks (default: ./downloads/<playlist_name>)",
    )
    parser.add_argument(
        "-f", "--format",
        default="flac",
        choices=["flac", "mp3", "m4a", "opus", "wav"],
        help="Audio format to encode to (default: flac)",
    )
    parser.add_argument(
        "-q", "--quality",
        default="320",
        help="Audio bitrate quality (e.g., 320, 256, 192, 128, best; default: 320)",
    )
    parser.add_argument(
        "-t", "--threads",
        type=int,
        default=2,
        help="Number of concurrent download threads (default: 2, recommended: 2-4)",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Download only the first N songs from the playlist or file",
    )
    parser.add_argument(
        "--ffmpeg-path",
        default=None,
        help="Custom path to ffmpeg executable or its bin folder",
    )
    parser.add_argument(
        "--client-id",
        default=None,
        help="Spotify Developer Client ID (optional, enables official API for >100 tracks)",
    )
    parser.add_argument(
        "--client-secret",
        default=None,
        help="Spotify Developer Client Secret (optional)",
    )
    parser.add_argument(
        "--no-tags",
        action="store_true",
        help="Do not embed metadata tags or cover art into files",
    )
    parser.add_argument(
        "--no-m3u",
        action="store_true",
        help="Do not generate .m3u8 playlist file",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Re-download and overwrite existing files instead of skipping",
    )
    parser.add_argument(
        "--cookies-from-browser",
        default=None,
        help="Load cookies from browser (e.g. chrome, edge, firefox, brave) to authenticate with YouTube",
    )
    parser.add_argument(
        "--cookies",
        default=None,
        help="Path to cookies.txt file for YouTube authentication",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Search and match tracks on YouTube without downloading",
    )

    return parser.parse_args()


def run_download(config: dict) -> Tuple[int, Optional[Path], Optional[Path]]:
    """Resolve a song, link or text file and download it.

    Returns ``(exit_code, open_file_path, output_dir)``.
    """
    url = str(config.get("url") or "").strip().strip("\"'")
    if not url:
        note("No song, link or text file was provided.", "error")
        return 2, None, None

    extractor = SpotifyExtractor(
        client_id=config.get("client_id"),
        client_secret=config.get("client_secret"),
    )

    is_file = extractor.is_file_target(url)
    is_spotify = extractor.is_spotify_target(url)
    is_ytmusic = extractor.is_youtube_music_target(url)

    if is_file:
        note(f"Reading tracks from {Path(url).name}...", "info")
    elif is_ytmusic:
        note("Reading the YouTube Music link...", "info")
    elif is_spotify:
        note("Reading Spotify track details...", "info")
    else:
        note(f'Searching for "{url}"...', "info")

    try:
        playlist = extractor.get_tracks(url)
    except Exception as exc:
        source_desc = (
            "text file"
            if is_file
            else ("YouTube Music playlist" if is_ytmusic else ("Spotify playlist" if is_spotify else "song"))
        )
        note(f"Could not load the {source_desc}: {exc}", "error")
        return 1, None, None

    if not playlist.tracks:
        source_desc = (
            "file"
            if is_file
            else ("YouTube Music playlist" if is_ytmusic else ("playlist" if is_spotify else "song search"))
        )
        note(f"No tracks were found in this {source_desc}.", "error")
        return 1, None, None

    if playlist.type == "track" or len(playlist.tracks) == 1:
        track = playlist.tracks[0]
        note(f"Found {track.artist_str} - {track.title}", "ok")
    else:
        note(f'Found {len(playlist.tracks)} tracks in "{playlist.title}"', "ok")

    if config.get("limit") and config["limit"] > 0:
        playlist.tracks = playlist.tracks[: config["limit"]]
        note(f"Downloading only the first {len(playlist.tracks)} tracks.", "info")

    # Decide where this download should live.
    base_out = config.get("output")
    is_single_song = playlist.type == "track" or len(playlist.tracks) == 1
    if not base_out:
        final_out = Path("./downloads") if is_single_song else Path("./downloads") / playlist.safe_title
    else:
        out_path = Path(str(base_out).strip().strip("\"'")).expanduser()
        if out_path.name.lower() in ("downloads", "music", "audio"):
            final_out = out_path if is_single_song else out_path / playlist.safe_title
        else:
            final_out = out_path

    downloader = SpotifyDownloader(
        output_dir=str(final_out),
        audio_format=config["format"],
        audio_quality=config["quality"],
        threads=config["threads"],
        ffmpeg_path=config.get("ffmpeg_path"),
        embed_tags=not config.get("no_tags", False),
        generate_m3u=not config.get("no_m3u", False),
        overwrite=config.get("overwrite", False),
        dry_run=config.get("dry_run", False),
        cookies_from_browser=config.get("cookies_from_browser"),
        cookie_file=config.get("cookies"),
    )

    try:
        downloader.download_playlist(playlist)
    except KeyboardInterrupt:
        raise
    except Exception as exc:
        note(f"Download failed: {exc}", "error")
        return 1, None, None

    folder = None if downloader.dry_run else downloader.output_dir
    return 0, downloader.last_open_target, folder


def execute_download(config: dict) -> int:
    """Resolve a song, link or text file and download it. Returns 0 on success."""
    code, _, _ = run_download(config)
    return code


def main() -> int:
    args = parse_args()

    if not args.url:
        from .ui import run_wizard

        return run_wizard()

    config = vars(args)
    print_banner()
    print_status(config)
    print()
    return execute_download(config)


if __name__ == "__main__":
    raise SystemExit(main())
