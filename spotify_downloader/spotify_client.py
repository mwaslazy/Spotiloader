"""
Spotify metadata extraction module.
Supports:
1. Zero-credential public embed scraping (works out of the box for playlists & tracks).
2. Official Spotify Web API integration (Client Credentials flow) for large playlists with 100+ tracks.
3. Raw track / text file parsing (compatible with any .txt, .csv, or .tsv file).
"""

import os
import re
import json
import base64
import urllib.request
import urllib.parse
from dataclasses import dataclass, field
from typing import List, Optional, Tuple, Dict, Any
from pathlib import Path

from .utils import sanitize_filename, format_duration


@dataclass
class SpotifyTrack:
    title: str
    artists: List[str]
    album: str = ""
    genre: str = ""
    duration_ms: int = 0
    spotify_id: str = ""
    spotify_url: str = ""
    cover_url: str = ""
    track_number: int = 1
    release_date: str = ""
    direct_url: str = ""

    @property
    def artist_str(self) -> str:
        return ", ".join(self.artists) if self.artists else "Unknown Artist"

    @property
    def search_query(self) -> str:
        """Formatted search query tailored for YouTube Music / yt-dlp search."""
        main_artist = self.artists[0] if self.artists else ""
        # Clean title of annoying brackets like [Remastered] or (Official Video)
        clean_title = re.sub(r"[\(\[](?:Official|Remastered|Deluxe|Explicit)[^\)\]]*[\)\]]", "", self.title, flags=re.I).strip()
        if main_artist and main_artist.lower() not in clean_title.lower() and main_artist.lower() != "various artists":
            return f"{main_artist} - {clean_title} audio"
        return f"{clean_title} audio"

    @property
    def safe_filename(self) -> str:
        """Sanitized filename in 'Artist - Title' format."""
        main_artist = self.artists[0] if self.artists else ""
        if main_artist and main_artist.lower() != "various artists":
            raw = f"{main_artist} - {self.title}"
        else:
            raw = self.title
        return sanitize_filename(raw)

    def __str__(self) -> str:
        dur = format_duration(self.duration_ms)
        if self.artists and self.artists != ["Various Artists"]:
            return f"{self.artist_str} - {self.title} [{dur}]"
        return f"{self.title} [{dur}]"


@dataclass
class SpotifyPlaylist:
    id: str
    type: str  # "playlist", "album", "track", "text_file"
    title: str
    author: str
    cover_url: str = ""
    tracks: List[SpotifyTrack] = field(default_factory=list)

    @property
    def safe_title(self) -> str:
        return sanitize_filename(self.title or "Spotify_Download")


class SpotifyExtractor:
    """Extracts track metadata from Spotify playlists, albums, tracks, and local text files."""

    SPOTIFY_URL_REGEX = re.compile(
        r"(?:https?://open\.spotify\.com/(?:intl-[a-z]{2}/)?|spotify:)(?P<type>playlist|album|track)[/:](?P<id>[a-zA-Z0-9]+)"
    )

    YOUTUBE_MUSIC_REGEX = re.compile(
        r"https?://(?:music\.youtube\.com|(?:www\.)?youtube\.com)/"
        r"(?:playlist\?list=|watch\?v=|channel/)"
    )

    def __init__(self, client_id: Optional[str] = None, client_secret: Optional[str] = None):
        # Auto-load from config.json if not provided
        cfg_id, cfg_sec = None, None
        cfg_file = Path(__file__).resolve().parent.parent / "config.json"
        if cfg_file.exists():
            try:
                with open(cfg_file, "r", encoding="utf-8") as f:
                    cfg = json.load(f)
                    cfg_id = cfg.get("client_id")
                    cfg_sec = cfg.get("client_secret")
            except Exception:
                pass

        self.client_id = client_id or cfg_id or os.environ.get("SPOTIPY_CLIENT_ID") or os.environ.get("SPOTIFY_CLIENT_ID")
        self.client_secret = client_secret or cfg_sec or os.environ.get("SPOTIPY_CLIENT_SECRET") or os.environ.get("SPOTIFY_CLIENT_SECRET")
        self._access_token: Optional[str] = None

    def is_file_target(self, target: str) -> bool:
        """Check if target represents a local file (e.g. .txt, .csv, .tsv)."""
        clean = target.strip().strip("\"'")
        p = Path(clean)
        try:
            if p.is_file():
                return True
        except Exception:
            pass
        if clean.lower().endswith((".txt", ".csv", ".tsv")):
            return True
        return False

    def is_spotify_target(self, target: str) -> bool:
        """Check if target represents a Spotify URL or bare Spotify 22-char ID."""
        clean = target.strip().strip("\"'")
        if self.SPOTIFY_URL_REGEX.search(clean):
            return True
        if re.match(r"^[a-zA-Z0-9]{22}$", clean):
            return True
        return False

    def is_youtube_music_target(self, target: str) -> bool:
        """Check if target represents a YouTube Music or YouTube playlist/album URL."""
        clean = target.strip().strip("\"'")
        return bool(self.YOUTUBE_MUSIC_REGEX.search(clean))

    def parse_track_line(self, raw_line: str, index: int = 1) -> Optional[SpotifyTrack]:
        """
        Parse a single line from a text file into a SpotifyTrack.
        Supports:
        - "Artist - Title" (e.g. "Trevor Daniel - Falling", "Luis Fonsi,Daddy Yankee - Despacito - Remix")
        - "Artist – Title" or "Artist — Title"
        - "Artist : Title" or "Artist | Title"
        - "Title by Artist"
        - Numbered lines: "1. Artist - Title", "01 - Artist - Title", "[1] Artist - Title"
        - Lines with trailing duration: "Artist - Title (3:45)"
        - Spotify URLs: "https://open.spotify.com/track/..."
        - YouTube URLs: "https://www.youtube.com/watch?v=..."
        - Plain song titles: "Bohemian Rhapsody"
        """
        line = raw_line.strip().strip("\"'")
        if not line or line.startswith("#") or line.startswith("//"):
            return None

        # Check if line is a Spotify Track URL
        spotify_match = self.SPOTIFY_URL_REGEX.search(line)
        if spotify_match:
            ent_type = spotify_match.group("type")
            ent_id = spotify_match.group("id")
            if ent_type == "track":
                if self.client_id and self.client_secret:
                    try:
                        p = self._fetch_from_api("track", ent_id)
                        if p.tracks:
                            t = p.tracks[0]
                            t.track_number = index
                            return t
                    except Exception:
                        pass
                return SpotifyTrack(
                    title=f"Track {ent_id}",
                    artists=[],
                    spotify_id=ent_id,
                    spotify_url=f"https://open.spotify.com/track/{ent_id}",
                    track_number=index
                )

        # Check if line is a YouTube URL
        if "youtube.com/watch" in line or "youtu.be/" in line:
            return SpotifyTrack(
                title=f"YouTube Track {index}",
                artists=[],
                direct_url=line,
                track_number=index
            )

        # Strip track numbering prefix like "1. ", "01 - ", "[1] ", "• "
        cleaned = re.sub(r"^\s*(?:\[?\d+[\.\)\:\-\]]\s*|[-*•]\s*)", "", line).strip()
        if not cleaned:
            return None

        # Extract optional trailing duration like (03:45) or [3:45]
        duration_ms = 0
        dur_match = re.search(r"[\(\[](\d{1,2}):(\d{2})[\)\]]\s*$", cleaned)
        if dur_match:
            mins, secs = int(dur_match.group(1)), int(dur_match.group(2))
            duration_ms = (mins * 60 + secs) * 1000
            cleaned = cleaned[:dur_match.start()].strip()

        # Split artist and title
        dash_match = re.search(r"\s+[-–—]\s+", cleaned)
        if dash_match:
            artist_part = cleaned[:dash_match.start()].strip()
            title_part = cleaned[dash_match.end():].strip()
        elif " | " in cleaned:
            parts = cleaned.split(" | ", 1)
            artist_part, title_part = parts[0].strip(), parts[1].strip()
        elif ":" in cleaned and not cleaned.startswith("http"):
            parts = cleaned.split(":", 1)
            artist_part, title_part = parts[0].strip(), parts[1].strip()
        elif " by " in cleaned.lower():
            by_idx = cleaned.lower().rfind(" by ")
            title_part = cleaned[:by_idx].strip()
            artist_part = cleaned[by_idx + 4:].strip()
        else:
            artist_part = ""
            title_part = cleaned

        # Parse artists if comma / slash / feat separated
        artists: List[str] = []
        if artist_part:
            raw_artists = [a.strip() for a in re.split(r"[,;/]|\s+feat\.?\s+|\s+ft\.?\s+", artist_part, flags=re.I) if a.strip()]
            artists = raw_artists if raw_artists else [artist_part]
        else:
            artists = ["Various Artists"]

        return SpotifyTrack(
            title=title_part,
            artists=artists,
            duration_ms=duration_ms,
            track_number=index
        )

    def load_from_text_file(self, file_path_str: str) -> SpotifyPlaylist:
        """
        Parse tracks from any local text file (.txt, .csv, .tsv).
        Automatically handles various encodings (UTF-8, UTF-8-sig, CP1252, Latin-1).
        """
        clean_path = Path(file_path_str.strip().strip("\"'"))
        if not clean_path.exists():
            raise FileNotFoundError(f"Text file not found: '{clean_path}'")

        content = None
        for enc in ["utf-8-sig", "utf-8", "cp1252", "latin-1"]:
            try:
                with open(clean_path, "r", encoding=enc) as f:
                    content = f.read()
                break
            except UnicodeDecodeError:
                continue

        if content is None:
            with open(clean_path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()

        lines = content.splitlines()
        tracks: List[SpotifyTrack] = []
        idx = 1

        for line in lines:
            parsed = self.parse_track_line(line, index=idx)
            if parsed:
                tracks.append(parsed)
                idx += 1

        playlist_title = clean_path.stem or "Text_Playlist"
        return SpotifyPlaylist(
            id=playlist_title,
            type="text_file",
            title=playlist_title,
            author="Local File",
            cover_url="",
            tracks=tracks
        )

    def parse_url(self, url_or_uri: str) -> Tuple[str, str]:
        """
        Extract entity type ('playlist', 'album', 'track') and ID.
        """
        match = self.SPOTIFY_URL_REGEX.search(url_or_uri.strip())
        if match:
            return match.group("type"), match.group("id")

        # Check if user passed a bare 22-char ID
        clean = url_or_uri.strip()
        if re.match(r"^[a-zA-Z0-9]{22}$", clean):
            return "playlist", clean

        raise ValueError(
            f"Invalid Spotify URL, ID, or file path: '{url_or_uri}'. "
            "Expected Spotify URL (e.g. https://open.spotify.com/playlist/...) or path to a .txt file."
        )

    def _search_spotify_api(self, query: str) -> Optional[SpotifyTrack]:
        """Search Spotify Web API for a track by query."""
        token = self._get_api_token()
        headers = {"Authorization": f"Bearer {token}"}
        encoded_q = urllib.parse.quote(query)
        url = f"https://api.spotify.com/v1/search?q={encoded_q}&type=track&limit=1"
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=8) as res:
            data = json.loads(res.read().decode("utf-8"))

        items = data.get("tracks", {}).get("items", [])
        if not items:
            return None

        item = items[0]
        artists = [a["name"] for a in item.get("artists", [])]
        album_name = item.get("album", {}).get("name", "")
        images = item.get("album", {}).get("images", [])
        cover_url = images[0]["url"] if images else ""

        return SpotifyTrack(
            title=item.get("name", query),
            artists=artists or ["Unknown Artist"],
            album=album_name,
            duration_ms=item.get("duration_ms", 0),
            spotify_id=item.get("id", ""),
            spotify_url=item.get("external_urls", {}).get("spotify", ""),
            cover_url=cover_url,
            track_number=item.get("track_number", 1),
            release_date=item.get("album", {}).get("release_date", "")
        )

    def _search_itunes_api(self, query: str) -> Optional[SpotifyTrack]:
        """Search Apple iTunes Search API for a song query with intelligent candidate ranking."""
        clean_q = re.sub(r"[\(\[].*?[\)\]]", "", query).strip()
        encoded_q = urllib.parse.quote(clean_q)
        url = f"https://itunes.apple.com/search?term={encoded_q}&media=music&entity=song&limit=5"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=8) as res:
            data = json.loads(res.read().decode("utf-8"))

        results = data.get("results", [])
        if not results:
            return None

        q_lower = query.lower()

        def score_candidate(item: Dict[str, Any]) -> float:
            t_name = (item.get("trackName") or "").lower()
            a_name = (item.get("artistName") or "").lower()
            score = 100.0

            # Penalize unwanted alterations unless user asked for them
            for neg in ["remix", "cover", "karaoke", "instrumental", "tribute", "acoustic"]:
                if neg in t_name and neg not in q_lower:
                    score -= 35.0

            # Check for artist match in query
            if a_name and a_name in q_lower:
                score += 40.0
            else:
                parts = [p.strip() for p in re.split(r"[-–—:]|\s+by\s+", q_lower) if len(p.strip()) > 2]
                if any(p in a_name for p in parts):
                    score += 25.0

            # Check title match
            if t_name in q_lower or q_lower in t_name:
                score += 30.0

            return score

        best_item = max(results, key=score_candidate)

        track_title = best_item.get("trackName") or query
        artist_name = best_item.get("artistName") or "Unknown Artist"
        artists = [a.strip() for a in artist_name.split(",")] if "," in artist_name else [artist_name]
        album_name = best_item.get("collectionName") or f"{track_title} - Single"
        genre = best_item.get("primaryGenreName") or ""
        release_date = (best_item.get("releaseDate") or "")[:10]
        duration_ms = int(best_item.get("trackTimeMillis") or 0)

        artwork = best_item.get("artworkUrl100") or ""
        cover_url = artwork.replace("100x100bb", "1000x1000bb") if artwork else ""

        return SpotifyTrack(
            title=track_title,
            artists=artists,
            album=album_name,
            genre=genre,
            duration_ms=duration_ms,
            cover_url=cover_url,
            track_number=1,
            release_date=release_date
        )

    def _discover_artist_and_title(self, query: str) -> Tuple[str, str]:
        """
        Discovers artist and title if query is a bare song name (e.g. 'Blinding Lights').
        Uses fast flat YouTube extraction.
        """
        q = query.strip()
        # If artist delimiter is already present, split directly
        if " - " in q or " – " in q or " — " in q:
            parts = re.split(r"\s+[-–—]\s+", q, maxsplit=1)
            return parts[0].strip(), parts[1].strip()
        if " by " in q.lower():
            by_idx = q.lower().rfind(" by ")
            return q[by_idx + 4:].strip(), q[:by_idx].strip()
        if ":" in q:
            parts = q.split(":", 1)
            return parts[0].strip(), parts[1].strip()

        # Bare title: quick query via yt-dlp flat extraction
        try:
            import yt_dlp
            ydl = yt_dlp.YoutubeDL({
                "quiet": True,
                "no_warnings": True,
                "extract_flat": True,
                "skip_download": True,
                "noplaylist": True,
                "extractor_args": {"youtube": {"player_client": ["android", "web"]}}
            })
            res = ydl.extract_info(f"ytsearch1:{q} audio", download=False)
            if res and res.get("entries"):
                e = res["entries"][0]
                v_title = e.get("title", "")
                channel = (e.get("channel") or e.get("uploader") or "").replace(" - Topic", "").replace("VEVO", "").strip()
                if " - " in v_title:
                    parts = v_title.split(" - ", 1)
                    clean_t = re.sub(r"[\(\[].*?[\)\]]", "", parts[1]).strip()
                    return parts[0].strip(), clean_t or q
                elif channel:
                    return channel, q
        except Exception:
            pass

        return "", q

    def search_single_song(self, query: str) -> SpotifyPlaylist:
        """
        Search for a single song by name or keyword query.
        Tries:
        1. Discover artist if bare song name provided
        2. Spotify API search (if credentials are configured and authorized)
        3. iTunes Search API (rich metadata: title, artist, album, duration, HD cover art)
        4. Local parsing fallback via parse_track_line
        """
        clean_query = query.strip().strip("\"'")

        # Direct YouTube URL support
        if "youtube.com/watch" in clean_query or "youtu.be/" in clean_query:
            track = SpotifyTrack(
                title="YouTube Audio",
                artists=[],
                direct_url=clean_query,
                track_number=1
            )
            return SpotifyPlaylist(
                id="youtube_track",
                type="track",
                title=track.title,
                author="YouTube",
                cover_url="",
                tracks=[track]
            )

        # Check if artist is specified; if bare song name, discover artist
        artist_hint, title_hint = self._discover_artist_and_title(clean_query)
        search_target = f"{artist_hint} - {title_hint}" if artist_hint else clean_query

        track: Optional[SpotifyTrack] = None

        # 1. Try Spotify Search API (if credentials present)
        if self.client_id and self.client_secret:
            try:
                track = self._search_spotify_api(search_target)
            except Exception:
                track = None

        # 2. Try iTunes Search API with artist-aware target
        if not track:
            try:
                track = self._search_itunes_api(search_target)
            except Exception:
                track = None

        # Fallback iTunes search with raw query if needed
        if not track and search_target != clean_query:
            try:
                track = self._search_itunes_api(clean_query)
            except Exception:
                track = None

        # 3. Fallback to parsing query string locally
        if not track:
            track = self.parse_track_line(search_target)

        # 4. Ultimate safety fallback
        if not track:
            track = SpotifyTrack(
                title=clean_query,
                artists=["Various Artists"],
                track_number=1
            )

        return SpotifyPlaylist(
            id="song",
            type="track",
            title=track.title,
            author=track.artist_str,
            cover_url=track.cover_url,
            tracks=[track]
        )

    def _fetch_from_youtube_music(self, url: str) -> SpotifyPlaylist:
        """
        Extract all tracks from a YouTube Music or YouTube playlist/album URL
        using yt-dlp's flat extraction. Returns a SpotifyPlaylist with track metadata.
        """
        import yt_dlp

        ydl_opts = {
            "quiet": True,
            "no_warnings": True,
            "extract_flat": True,
            "skip_download": True,
            "extractor_args": {
                "youtube": {
                    "player_client": ["android", "web"]
                }
            }
        }

        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            result = ydl.extract_info(url, download=False)

        if not result:
            raise RuntimeError(f"Could not extract data from YouTube URL: {url}")

        entries = result.get("entries", [])
        playlist_title = result.get("title") or result.get("playlist_title") or "YouTube Music Playlist"
        playlist_author = result.get("uploader") or result.get("channel") or "YouTube Music"
        playlist_id = result.get("id") or result.get("playlist_id") or "yt_playlist"
        cover_url = ""
        thumbnails = result.get("thumbnails", [])
        if thumbnails:
            cover_url = thumbnails[-1].get("url", "")

        # If it's a single video (not a playlist), wrap in entries
        if not entries and result.get("id"):
            entries = [result]

        tracks: List[SpotifyTrack] = []
        for idx, entry in enumerate(entries, start=1):
            if not entry:
                continue

            video_title = entry.get("title") or ""
            raw_url = entry.get("url") or ""
            webpage_url = entry.get("webpage_url") or ""
            video_id = entry.get("id") or ""
            if "youtube.com" in webpage_url or "youtu.be" in webpage_url:
                video_url = webpage_url
            elif "youtube.com" in raw_url or "youtu.be" in raw_url:
                video_url = raw_url
            elif video_id:
                video_url = f"https://www.youtube.com/watch?v={video_id}"
            else:
                video_url = raw_url or webpage_url

            duration_ms = int((entry.get("duration") or 0) * 1000)
            channel = (entry.get("channel") or entry.get("uploader") or "").replace(" - Topic", "").strip()

            # Prefer explicit yt-dlp music metadata when available (e.g. YouTube Music Songs)
            explicit_track = (entry.get("track") or "").strip()
            explicit_artist = (entry.get("artist") or "").strip()
            explicit_album = (entry.get("album") or "").strip()

            if explicit_track:
                track_title = explicit_track
                artist_name = explicit_artist or channel
            elif " - " in video_title:
                parts = video_title.split(" - ", 1)
                artist_name = parts[0].strip()
                cleaned_title = re.sub(
                    r"[\(\[](?:Official|Music\s*Video|Lyric(?:s|\s*Video)?|Audio|HD|4K|Visualizer)[^\)\]]*[\)\]]",
                    "",
                    parts[1],
                    flags=re.I,
                ).strip()
                track_title = cleaned_title or parts[1].strip()
            else:
                artist_name = explicit_artist or channel
                track_title = video_title

            artists = [a.strip() for a in artist_name.split(",") if a.strip()] if artist_name else []
            if not artists:
                artists = [channel] if channel else ["Unknown Artist"]

            # Track thumbnail
            track_cover = ""
            t_thumbs = entry.get("thumbnails", [])
            if t_thumbs:
                track_cover = t_thumbs[-1].get("url", "")

            tracks.append(
                SpotifyTrack(
                    title=track_title,
                    artists=artists,
                    album=explicit_album,
                    duration_ms=duration_ms,
                    direct_url=video_url,
                    cover_url=track_cover or cover_url,
                    track_number=idx
                )
            )

        playlist_type = "playlist" if len(tracks) > 1 else "track"

        return SpotifyPlaylist(
            id=playlist_id,
            type=playlist_type,
            title=playlist_title,
            author=playlist_author,
            cover_url=cover_url,
            tracks=tracks
        )

    def get_tracks(self, url_or_uri: str) -> SpotifyPlaylist:
        """
        Main entry point to fetch tracks from either:
        1. A local text file (.txt, .csv, .tsv) containing track names or URLs.
        2. A Spotify Playlist, Album, or Track URL.
        3. A YouTube Music or YouTube playlist/album URL.
        4. A single song name or search query (e.g. "Blinding Lights", "The Weeknd - Starboy").
        """
        clean_target = url_or_uri.strip().strip("\"'")
        if self.is_file_target(clean_target):
            return self.load_from_text_file(clean_target)

        if self.is_youtube_music_target(clean_target):
            try:
                return self._fetch_from_youtube_music(clean_target)
            except Exception as e:
                raise RuntimeError(f"Failed to extract YouTube Music playlist: {e}")

        if self.is_spotify_target(clean_target):
            try:
                entity_type, entity_id = self.parse_url(clean_target)

                if self.client_id and self.client_secret:
                    try:
                        return self._fetch_from_api(entity_type, entity_id)
                    except Exception as e:
                        # Log and fallback to embed
                        print(f"[!] Official Spotify API failed ({e}), falling back to embed scraper...")

                return self._fetch_from_embed(entity_type, entity_id)
            except Exception:
                # If Spotify lookup fails, try searching it as a song name
                pass

        # Otherwise, treat as a single song name / search query
        return self.search_single_song(clean_target)

    # -------------------------------------------------------------
    # Method 1: Zero-Credential Embed Scraping
    # -------------------------------------------------------------
    def _fetch_from_embed(self, entity_type: str, entity_id: str) -> SpotifyPlaylist:
        embed_url = f"https://open.spotify.com/embed/{entity_type}/{entity_id}"
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "en-US,en;q=0.9",
        }

        req = urllib.request.Request(embed_url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=15) as res:
                html = res.read().decode("utf-8")
        except Exception as e:
            raise RuntimeError(f"Failed to fetch Spotify embed page: {e}")

        # Extract __NEXT_DATA__ JSON
        m = re.search(r'<script id="__NEXT_DATA__" type="application/json">([^<]+)</script>', html)
        if not m:
            raise RuntimeError(
                "Could not extract metadata from Spotify embed page. "
                "The playlist may be private or deleted."
            )

        try:
            next_data = json.loads(m.group(1))
        except Exception as e:
            raise RuntimeError(f"Failed to parse Spotify embed JSON: {e}")

        entity = (
            next_data.get("props", {})
            .get("pageProps", {})
            .get("state", {})
            .get("data", {})
            .get("entity", {})
        )

        if not entity:
            raise RuntimeError(
                f"No metadata found for Spotify {entity_type} {entity_id}. "
                "Check that the playlist is public."
            )

        title = entity.get("name") or entity.get("title") or "Spotify Playlist"
        author = entity.get("subtitle") or entity.get("authors", [{}])[0].get("name", "Spotify") if entity.get("authors") else "Spotify"
        
        # Cover Art
        cover_url = ""
        cover_sources = entity.get("coverArt", {}).get("sources", [])
        if cover_sources:
            cover_url = cover_sources[0].get("url", "")
        if not cover_url:
            # Fallback to visualIdentity
            images = entity.get("visualIdentity", {}).get("image", [])
            if images:
                cover_url = images[0].get("url", "")

        tracks: List[SpotifyTrack] = []

        if entity_type == "track":
            # Single track entity
            track_name = entity.get("title") or entity.get("name") or "Unknown"
            raw_artists = entity.get("artists", [])
            artists = [a.get("name") for a in raw_artists if a.get("name")]
            if not artists and entity.get("subtitle"):
                artists = [s.strip() for s in entity.get("subtitle").split(",")]
            if not artists:
                artists = ["Unknown Artist"]

            duration_ms = entity.get("duration", 0)
            spotify_id = entity.get("id", entity_id)
            spotify_url = f"https://open.spotify.com/track/{spotify_id}"

            tracks.append(
                SpotifyTrack(
                    title=track_name,
                    artists=artists,
                    album=title,
                    duration_ms=duration_ms,
                    spotify_id=spotify_id,
                    spotify_url=spotify_url,
                    cover_url=cover_url,
                    track_number=1
                )
            )

        else:
            # Playlist or Album entity
            track_list = entity.get("trackList", [])
            for idx, item in enumerate(track_list, start=1):
                track_title = item.get("title", "")
                if not track_title:
                    continue

                subtitle = item.get("subtitle", "")
                artists = [s.strip() for s in subtitle.split(",")] if subtitle else ["Unknown Artist"]
                dur = item.get("duration", 0)
                t_uri = item.get("uri", "")
                t_id = t_uri.split(":")[-1] if ":" in t_uri else ""
                t_url = f"https://open.spotify.com/track/{t_id}" if t_id else ""

                track_album = title if entity_type == "album" else ""
                track_cover = cover_url if entity_type == "album" else ""

                tracks.append(
                    SpotifyTrack(
                        title=track_title,
                        artists=artists,
                        album=track_album,
                        duration_ms=dur,
                        spotify_id=t_id,
                        spotify_url=t_url,
                        cover_url=track_cover,
                        track_number=idx
                    )
                )

        return SpotifyPlaylist(
            id=entity_id,
            type=entity_type,
            title=title,
            author=author,
            cover_url=cover_url,
            tracks=tracks
        )

    # -------------------------------------------------------------
    # Method 2: Official Spotify Web API (Handles 100+ tracks)
    # -------------------------------------------------------------
    def _get_api_token(self) -> str:
        if self._access_token:
            return self._access_token

        auth_str = f"{self.client_id}:{self.client_secret}"
        auth_b64 = base64.b64encode(auth_str.encode()).decode()

        data = urllib.parse.urlencode({"grant_type": "client_credentials"}).encode()
        req = urllib.request.Request(
            "https://accounts.spotify.com/api/token",
            data=data,
            headers={
                "Authorization": f"Basic {auth_b64}",
                "Content-Type": "application/x-www-form-urlencoded"
            }
        )

        with urllib.request.urlopen(req, timeout=10) as res:
            resp_data = json.loads(res.read().decode())
            self._access_token = resp_data.get("access_token")
            return self._access_token

    def _fetch_from_api(self, entity_type: str, entity_id: str) -> SpotifyPlaylist:
        token = self._get_api_token()
        headers = {"Authorization": f"Bearer {token}"}

        if entity_type == "track":
            url = f"https://api.spotify.com/v1/tracks/{entity_id}"
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=10) as res:
                item = json.loads(res.read().decode())
                
            artists = [a["name"] for a in item.get("artists", [])]
            album_name = item.get("album", {}).get("name", "")
            images = item.get("album", {}).get("images", [])
            cover_url = images[0]["url"] if images else ""

            track = SpotifyTrack(
                title=item.get("name", ""),
                artists=artists,
                album=album_name,
                duration_ms=item.get("duration_ms", 0),
                spotify_id=item.get("id", entity_id),
                spotify_url=item.get("external_urls", {}).get("spotify", ""),
                cover_url=cover_url,
                track_number=item.get("track_number", 1),
                release_date=item.get("album", {}).get("release_date", "")
            )
            return SpotifyPlaylist(
                id=entity_id,
                type="track",
                title=track.title,
                author=track.artist_str,
                cover_url=cover_url,
                tracks=[track]
            )

        elif entity_type == "playlist":
            url = f"https://api.spotify.com/v1/playlists/{entity_id}"
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=15) as res:
                p_data = json.loads(res.read().decode())

            title = p_data.get("name", "Spotify Playlist")
            author = p_data.get("owner", {}).get("display_name", "Spotify")
            images = p_data.get("images", [])
            cover_url = images[0]["url"] if images else ""

            tracks: List[SpotifyTrack] = []
            next_url = f"https://api.spotify.com/v1/playlists/{entity_id}/tracks?limit=100"
            idx = 1

            while next_url:
                req = urllib.request.Request(next_url, headers=headers)
                with urllib.request.urlopen(req, timeout=15) as res:
                    page = json.loads(res.read().decode())

                for item in page.get("items", []):
                    t = item.get("track")
                    if not t or not t.get("name"):
                        continue
                    t_artists = [a["name"] for a in t.get("artists", [])]
                    t_album = t.get("album", {}).get("name", "")
                    t_images = t.get("album", {}).get("images", [])
                    t_cover = t_images[0]["url"] if t_images else cover_url

                    tracks.append(
                        SpotifyTrack(
                            title=t.get("name", ""),
                            artists=t_artists,
                            album=t_album,
                            duration_ms=t.get("duration_ms", 0),
                            spotify_id=t.get("id", ""),
                            spotify_url=t.get("external_urls", {}).get("spotify", ""),
                            cover_url=t_cover,
                            track_number=idx,
                            release_date=t.get("album", {}).get("release_date", "")
                        )
                    )
                    idx += 1

                next_url = page.get("next")

            return SpotifyPlaylist(
                id=entity_id,
                type="playlist",
                title=title,
                author=author,
                cover_url=cover_url,
                tracks=tracks
            )

        elif entity_type == "album":
            url = f"https://api.spotify.com/v1/albums/{entity_id}"
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=15) as res:
                a_data = json.loads(res.read().decode())

            title = a_data.get("name", "Spotify Album")
            artists_str = ", ".join(a["name"] for a in a_data.get("artists", []))
            images = a_data.get("images", [])
            cover_url = images[0]["url"] if images else ""
            release_date = a_data.get("release_date", "")

            tracks: List[SpotifyTrack] = []
            next_url = f"https://api.spotify.com/v1/albums/{entity_id}/tracks?limit=50"
            idx = 1

            while next_url:
                req = urllib.request.Request(next_url, headers=headers)
                with urllib.request.urlopen(req, timeout=15) as res:
                    page = json.loads(res.read().decode())

                for t in page.get("items", []):
                    if not t or not t.get("name"):
                        continue
                    t_artists = [a["name"] for a in t.get("artists", [])]
                    tracks.append(
                        SpotifyTrack(
                            title=t.get("name", ""),
                            artists=t_artists,
                            album=title,
                            duration_ms=t.get("duration_ms", 0),
                            spotify_id=t.get("id", ""),
                            spotify_url=t.get("external_urls", {}).get("spotify", ""),
                            cover_url=cover_url,
                            track_number=t.get("track_number", idx),
                            release_date=release_date
                        )
                    )
                    idx += 1

                next_url = page.get("next")

            return SpotifyPlaylist(
                id=entity_id,
                type="album",
                title=title,
                author=artists_str,
                cover_url=cover_url,
                tracks=tracks
            )

        raise ValueError(f"Unsupported entity type: {entity_type}")
