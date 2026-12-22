"""
Core Spotify-to-YouTube audio download manager.
Handles:
- Parallel downloads via ThreadPoolExecutor
- yt-dlp audio extraction & ffmpeg conversion
- Skip already existing tracks
- Metadata and cover art tagging
- M3U8 playlist generation
"""

import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Optional, List, Dict, Any, Callable

import yt_dlp

from .spotify_client import SpotifyTrack, SpotifyPlaylist
from .audio_matcher import AudioMatcher
from .tagger import MetadataTagger
from .utils import find_ffmpeg, sanitize_filename, format_duration, colorize, Colors
from .ui import meta, meta_link, note, section


class DownloadResult:
    def __init__(self, track: SpotifyTrack, status: str, file_path: Optional[str] = None, error: Optional[str] = None):
        self.track = track
        self.status = status  # "downloaded", "skipped", "failed"
        self.file_path = file_path
        self.error = error


class SpotifyDownloader:
    """Manages audio fetching, conversion, and playlist management."""

    def __init__(
        self,
        output_dir: str = "./downloads",
        audio_format: str = "flac",
        audio_quality: str = "320",
        threads: int = 2,
        ffmpeg_path: Optional[str] = None,
        embed_tags: bool = True,
        generate_m3u: bool = True,
        overwrite: bool = False,
        dry_run: bool = False,
        cookies_from_browser: Optional[str] = None,
        cookie_file: Optional[str] = None,
    ):
        self.output_dir = Path(output_dir)
        self.audio_format = audio_format.lower()
        self.audio_quality = audio_quality.replace("k", "")
        self.threads = max(1, min(threads, 8))
        self.embed_tags = embed_tags
        self.generate_m3u = generate_m3u
        self.overwrite = overwrite
        self.dry_run = dry_run
        self.cookies_from_browser = cookies_from_browser
        self.cookie_file = cookie_file

        self.ffmpeg_location = find_ffmpeg(ffmpeg_path)
        self.matcher = AudioMatcher()
        self.tagger = MetadataTagger()
        self._lock = threading.Lock()
        self.last_open_target: Optional[Path] = None

        # Ensure destination directory exists
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def _log(self, index: int, total: int, status: str, message: str, color: str) -> None:
        """Print one aligned progress line (call while holding self._lock)."""
        prefix = colorize(f"  [{index:>3}/{total}]", Colors.DIM)
        label = colorize(f"{status:<10}", color)
        print(f"{prefix}  {label} {message}")

    def download_playlist(self, playlist: SpotifyPlaylist) -> List[DownloadResult]:
        """Download all tracks in a playlist concurrently."""
        self.last_open_target = None
        total = len(playlist.tracks)
        section("Preview" if self.dry_run else "Download")
        if getattr(playlist, "type", "") == "text_file":
            meta("Source", f"Text file · {playlist.title}")
        elif getattr(playlist, "type", "") == "track" or len(playlist.tracks) == 1:
            t = playlist.tracks[0]
            meta("Song", f"{t.artist_str} - {t.title}")
        else:
            author = f" by {playlist.author}" if playlist.author else ""
            meta("Playlist", f"{playlist.title}{author}")
        meta("Tracks", str(total))
        quality = "lossless" if self.audio_format in ("flac", "wav") else f"{self.audio_quality} kbps"
        meta("Format", f"{self.audio_format.upper()} · {quality}")
        meta("Threads", str(self.threads))
        meta("Save to", str(self.output_dir))
        if self.ffmpeg_location:
            meta("FFmpeg", self.ffmpeg_location)
        else:
            note("FFmpeg was not found - audio conversion may fail.", "warn")
        print()

        results: List[DownloadResult] = []
        completed_count = 0

        # We keep track of successful files in track order for M3U8
        track_files: Dict[int, str] = {}

        with ThreadPoolExecutor(max_workers=self.threads) as executor:
            future_to_track = {
                executor.submit(self._process_single_track, track, idx, total, playlist.cover_url): (idx, track)
                for idx, track in enumerate(playlist.tracks, start=1)
            }

            for future in as_completed(future_to_track):
                idx, track = future_to_track[future]
                try:
                    res = future.result()
                except Exception as e:
                    res = DownloadResult(track, "failed", error=str(e))
                    with self._lock:
                        self._log(idx, total, "Failed", f"{track} ({e})", Colors.RED)

                results.append(res)
                if res.status in ["downloaded", "skipped"] and res.file_path:
                    track_files[idx] = res.file_path

                with self._lock:
                    completed_count += 1

        # Generate M3U8 playlist file if requested (for playlists with multiple tracks)
        m3u_path: Optional[Path] = None
        if self.generate_m3u and not self.dry_run and track_files and len(playlist.tracks) > 1:
            m3u_path = self._create_m3u8(playlist, track_files)

        open_target = self._resolve_open_target(track_files, m3u_path)
        self.last_open_target = open_target
        self._print_summary(playlist, results, open_target=open_target)
        return results

    def _process_single_track(self, track: SpotifyTrack, index: int, total: int, fallback_cover_url: Optional[str] = None) -> DownloadResult:
        """Download, convert, and tag an individual track."""
        ext = self.audio_format
        target_filename = f"{track.safe_filename}.{ext}"
        target_path = self.output_dir / target_filename

        # 1. Skip if already exists
        if target_path.exists() and not self.overwrite:
            with self._lock:
                self._log(index, total, "Skipped", f"{track.safe_filename} (already exists)", Colors.DIM)
            return DownloadResult(track, "skipped", str(target_path))

        # Pre-resolve metadata (album, duration, cover art) if missing (e.g. from text file)
        if not track.duration_ms or not track.cover_url:
            self.tagger.resolve_track_metadata(track, fallback_cover_url=fallback_cover_url)

        # 2. Find YouTube Match
        with self._lock:
            self._log(index, total, "Searching", f"{track}...", Colors.YELLOW)

        video_url, video_title = self.matcher.find_best_match(track)
        if not video_url:
            with self._lock:
                self._log(index, total, "No match", f"{track} - no YouTube match found", Colors.RED)
            return DownloadResult(track, "failed", error="No YouTube match found")

        if self.dry_run:
            with self._lock:
                self._log(index, total, "Preview", f"{track.title} -> {video_title}", Colors.GREEN)
            return DownloadResult(track, "downloaded", str(target_path))

        # 3. Download via yt-dlp
        temp_base = self.output_dir / f"temp_{index}_{track.safe_filename}"
        ydl_opts: Dict[str, Any] = {
            "format": "bestaudio/best",
            "outtmpl": f"{temp_base}.%(ext)s",
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "extractor_args": {
                "youtube": {
                    "player_client": ["android", "web"]
                }
            }
        }

        if self.cookies_from_browser:
            ydl_opts["cookiesfrombrowser"] = (self.cookies_from_browser,)
        elif self.cookie_file and os.path.exists(self.cookie_file):
            ydl_opts["cookiefile"] = self.cookie_file

        if self.ffmpeg_location:
            ydl_opts["ffmpeg_location"] = self.ffmpeg_location

        # Post-processor for audio conversion
        if self.audio_format in ["mp3", "m4a", "flac", "wav", "opus", "aac"]:
            ydl_opts["postprocessors"] = [{
                "key": "FFmpegExtractAudio",
                "preferredcodec": self.audio_format,
                "preferredquality": self.audio_quality,
            }]

        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                ydl.download([video_url])
        except Exception as e:
            # Fallback attempt with web_creator client if android had an issue
            fallback_opts = dict(ydl_opts)
            fallback_opts["extractor_args"] = {"youtube": {"player_client": ["web_creator", "mweb"]}}
            try:
                with yt_dlp.YoutubeDL(fallback_opts) as ydl:
                    ydl.download([video_url])
            except Exception as e2:
                with self._lock:
                    self._log(index, total, "Failed", f"{track.safe_filename} ({e2})", Colors.RED)
                return DownloadResult(track, "failed", error=str(e2))

        # Locate the output file
        downloaded_file = Path(f"{temp_base}.{self.audio_format}")
        if not downloaded_file.exists():
            # Check if downloaded with another extension
            candidates = list(self.output_dir.glob(f"temp_{index}_{track.safe_filename}.*"))
            if candidates:
                downloaded_file = candidates[0]
            else:
                with self._lock:
                    self._log(index, total, "Failed", f"{track.safe_filename} - output file not found", Colors.RED)
                return DownloadResult(track, "failed", error="Downloaded file not found")

        # Rename temp file to final target filename
        try:
            if target_path.exists():
                target_path.unlink()
            downloaded_file.rename(target_path)
        except Exception as e:
            # Fallback if rename fails
            target_path = downloaded_file

        # 4. Apply Metadata & Cover Art Tags
        if self.embed_tags:
            self.tagger.tag_file(str(target_path), track, fallback_cover_url=fallback_cover_url)

        with self._lock:
            dur = format_duration(track.duration_ms)
            self._log(index, total, "Downloaded", f"{track.safe_filename}  [{dur}]", Colors.GREEN)

        return DownloadResult(track, "downloaded", str(target_path))

    def _create_m3u8(self, playlist: SpotifyPlaylist, track_files: Dict[int, str]) -> Optional[Path]:
        """Generate an M3U8 playlist file inside the download directory."""
        m3u_name = f"{playlist.safe_title}.m3u8"
        m3u_path = self.output_dir / m3u_name

        try:
            with open(m3u_path, "w", encoding="utf-8") as f:
                f.write("#EXTM3U\n")
                f.write(f"#PLAYLIST:{playlist.title}\n")
                for idx in sorted(track_files.keys()):
                    file_path = Path(track_files[idx])
                    track_obj = playlist.tracks[idx - 1]
                    duration_sec = int(track_obj.duration_ms / 1000) if track_obj.duration_ms else -1
                    f.write(f"#EXTINF:{duration_sec},{track_obj.artist_str} - {track_obj.title}\n")
                    f.write(f"{file_path.name}\n")
            note(f"Created playlist file {m3u_name}", "ok")
            return m3u_path
        except Exception as e:
            note(f"Could not create the playlist file: {e}", "warn")
            return None

    def _resolve_open_target(
        self,
        track_files: Dict[int, str],
        m3u_path: Optional[Path] = None,
    ) -> Optional[Path]:
        """Pick the best existing local file to open/play after downloading."""
        if self.dry_run:
            return None
        existing_tracks = [
            Path(track_files[idx])
            for idx in sorted(track_files.keys())
            if Path(track_files[idx]).is_file()
        ]
        if len(existing_tracks) == 1:
            return existing_tracks[0]
        if m3u_path and m3u_path.is_file():
            return m3u_path
        if existing_tracks:
            return existing_tracks[0]
        return None

    def _print_summary(
        self,
        playlist: SpotifyPlaylist,
        results: List[DownloadResult],
        open_target: Optional[Path] = None,
    ):
        """Print download session statistics."""
        downloaded = sum(1 for r in results if r.status == "downloaded")
        skipped = sum(1 for r in results if r.status == "skipped")
        failed = sum(1 for r in results if r.status == "failed")
        total = len(results)

        print()
        section("Preview complete" if self.dry_run else "Download complete")
        print()
        meta("Downloaded", f"{downloaded} / {total}")
        meta("Skipped", f"{skipped} / {total}")
        meta("Failed", f"{failed} / {total}")
        if self.dry_run:
            meta("Save folder", str(self.output_dir))
        else:
            meta_link("Save folder", str(self.output_dir), self.output_dir)
            if open_target is not None:
                meta_link(
                    "Open file",
                    open_target.name,
                    open_target,
                    hint="  (Ctrl+Click to play)",
                    short_hint="  (Ctrl+Click)",
                    emphasize=True,
                )
        if failed:
            note("Some tracks could not be downloaded. Scroll up to see why.", "warn")
        print()
