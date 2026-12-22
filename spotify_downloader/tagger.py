"""
Metadata tagging and cover art embedding module.
Uses Mutagen to embed ID3 (MP3), MP4/M4A, and Vorbis (FLAC) tags with cover artwork.
"""

import os
import urllib.request
import urllib.parse
import json
import re
from pathlib import Path
from typing import Optional

from .spotify_client import SpotifyTrack

try:
    import mutagen
    from mutagen.id3 import ID3, TIT2, TPE1, TALB, TRCK, TDRC, APIC, TCON, ID3NoHeaderError
    from mutagen.mp4 import MP4, MP4Cover
    from mutagen.flac import FLAC, Picture
    MUTAGEN_AVAILABLE = True
except ImportError:
    MUTAGEN_AVAILABLE = False


class MetadataTagger:
    """Embeds track metadata and album artwork into downloaded audio files."""

    def __init__(self):
        self.enabled = MUTAGEN_AVAILABLE

    def resolve_track_metadata(self, track: SpotifyTrack, fallback_cover_url: Optional[str] = None):
        """
        Ensure track has its individual album name, release date, and cover artwork.
        If track belongs to a playlist and lacks its own album or cover art,
        resolves them via Spotify oEmbed and iTunes API.
        """
        # 1. Resolve Song Cover Art (Spotify oEmbed)
        if not track.cover_url and track.spotify_id:
            try:
                oembed_url = f"https://open.spotify.com/oembed?url=https://open.spotify.com/track/{track.spotify_id}"
                req = urllib.request.Request(oembed_url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=5) as res:
                    data = json.loads(res.read().decode("utf-8"))
                    thumb = data.get("thumbnail_url")
                    if thumb:
                        # Upgrade standard 300x300 Spotify thumbnail to 640x640 HD artwork
                        track.cover_url = thumb.replace("ab67616d00001e02", "ab67616d0000b273")
            except Exception:
                pass

        # 2. Resolve Album Name, Genre & Fallback Cover Art (iTunes Search API)
        if not track.album or not track.genre or not track.cover_url or not track.duration_ms:
            try:
                clean_title = re.sub(r"[\(\[].*?[\)\]]", "", track.title).strip()
                query = f"{track.artist_str} {clean_title}".strip()
                itunes_url = f"https://itunes.apple.com/search?term={urllib.parse.quote(query)}&media=music&entity=song&limit=1"
                req = urllib.request.Request(itunes_url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=5) as res:
                    data = json.loads(res.read().decode("utf-8"))
                    if data.get("results"):
                        item = data["results"][0]
                        if not track.album and item.get("collectionName"):
                            track.album = item.get("collectionName")
                        if not track.genre and item.get("primaryGenreName"):
                            track.genre = item.get("primaryGenreName")
                        if not track.release_date and item.get("releaseDate"):
                            track.release_date = item.get("releaseDate")[:10]
                        if not track.cover_url and item.get("artworkUrl100"):
                            # Upgrade 100x100 to 1000x1000 high-res artwork
                            track.cover_url = item["artworkUrl100"].replace("100x100bb", "1000x1000bb")
                        if not track.duration_ms and item.get("trackTimeMillis"):
                            track.duration_ms = int(item["trackTimeMillis"])
                        if (not track.artists or track.artists == ["Various Artists"]) and item.get("artistName"):
                            track.artists = [item["artistName"]]
            except Exception:
                pass

        # 3. Fallback album name if still blank
        if not track.album:
            track.album = f"{track.title} - Single"

        # 4. Fallback cover art if track artwork could not be found
        if not track.cover_url and fallback_cover_url:
            track.cover_url = fallback_cover_url

    def tag_file(self, file_path: str, track: SpotifyTrack, fallback_cover_url: Optional[str] = None) -> bool:
        """Apply metadata tags and cover art to the target audio file."""
        if not self.enabled:
            return False

        path = Path(file_path)
        if not path.is_file():
            return False

        # Resolve track-specific cover art and album name if missing
        self.resolve_track_metadata(track, fallback_cover_url)

        ext = path.suffix.lower()

        # Download cover image bytes if available
        cover_data: Optional[bytes] = None
        mime_type = "image/jpeg"
        if track.cover_url:
            cover_data, mime_type = self._download_cover(track.cover_url)

        try:
            if ext == ".mp3":
                self._tag_mp3(file_path, track, cover_data, mime_type)
                return True
            elif ext in [".m4a", ".mp4"]:
                self._tag_m4a(file_path, track, cover_data, mime_type)
                return True
            elif ext == ".flac":
                self._tag_flac(file_path, track, cover_data, mime_type)
                return True
        except Exception as e:
            print(f"[!] Warning: Failed to apply tags to {path.name}: {e}")
            return False

        return False

    def _download_cover(self, url: str) -> tuple[Optional[bytes], str]:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=10) as res:
                data = res.read()
                content_type = res.headers.get("Content-Type", "image/jpeg")
                return data, content_type
        except Exception:
            return None, "image/jpeg"

    def _tag_mp3(self, file_path: str, track: SpotifyTrack, cover_data: Optional[bytes], mime_type: str):
        try:
            audio = ID3(file_path)
        except ID3NoHeaderError:
            audio = ID3()

        # Title
        audio.add(TIT2(encoding=3, text=track.title))
        # Artist
        audio.add(TPE1(encoding=3, text=track.artist_str))
        # Album
        if track.album:
            audio.add(TALB(encoding=3, text=track.album))
        # Track Number
        if track.track_number:
            audio.add(TRCK(encoding=3, text=str(track.track_number)))
        # Year
        if track.release_date:
            year = track.release_date.split("-")[0]
            audio.add(TDRC(encoding=3, text=year))

        # Album Art

        if cover_data:
            audio.delall("APIC")
            audio.add(
                APIC(
                    encoding=3,
                    mime=mime_type,
                    type=3,  # Cover (front)
                    desc="Cover",
                    data=cover_data
                )
            )

        # Genre
        if track.genre:
            audio.add(TCON(encoding=3, text=track.genre))

        audio.save(file_path, v2_version=3)

    def _tag_m4a(self, file_path: str, track: SpotifyTrack, cover_data: Optional[bytes], mime_type: str):
        audio = MP4(file_path)
        audio["\xa9nam"] = track.title
        audio["\xa9ART"] = track.artist_str
        if track.album:
            audio["\xa9alb"] = track.album
        if track.track_number:
            audio["trkn"] = [(track.track_number, 0)]
        if track.release_date:
            audio["\xa9day"] = track.release_date.split("-")[0]


        if cover_data:
            image_format = MP4Cover.FORMAT_PNG if "png" in mime_type.lower() else MP4Cover.FORMAT_JPEG
            audio["covr"] = [MP4Cover(cover_data, image_format=image_format)]

        audio.save()

    def _tag_flac(self, file_path: str, track: SpotifyTrack, cover_data: Optional[bytes], mime_type: str):
        audio = FLAC(file_path)
        audio["title"] = track.title
        audio["artist"] = track.artist_str
        if track.album:
            audio["album"] = track.album
        if track.track_number:
            audio["tracknumber"] = str(track.track_number)
        if track.release_date:
            audio["date"] = track.release_date.split("-")[0]


        if cover_data:
            pic = Picture()
            pic.data = cover_data
            pic.type = 3  # front cover
            pic.mime = mime_type
            audio.clear_pictures()
            audio.add_picture(pic)

        audio.save()
