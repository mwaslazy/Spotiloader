"""
Intelligent YouTube / YouTube Music search and candidate ranking.
Scores candidates by:
- Duration proximity to the Spotify track
- Keyword analysis (Official Audio, Topic channel vs Live/Remix/Cover/1-hour loops)
- Artist and title presence
"""

import re
from typing import Optional, Tuple, Dict, Any, List
import yt_dlp

from .spotify_client import SpotifyTrack


class AudioMatcher:
    """Finds the optimal YouTube audio video for a given Spotify track."""

    POSITIVE_KEYWORDS = [
        "official audio", "topic", "provided to youtube by",
        "official music video", "audio", "lyrics", "lyric video"
    ]

    NEGATIVE_KEYWORDS = [
        "1 hour", "10 hour", "slowed", "reverb", "sped up", "nightcore",
        "live", "concert", "reaction", "cover", "karaoke", "instrumental",
        "bass boosted", "8d audio", "parody"
    ]

    def __init__(self, ydl_opts: Optional[Dict[str, Any]] = None):
        base_opts = {
            "quiet": True,
            "no_warnings": True,
            "extract_flat": True,
            "skip_download": True,
            "noplaylist": True,
            "extractor_args": {
                "youtube": {
                    "player_client": ["android", "web"]
                }
            }
        }
        if ydl_opts:
            base_opts.update(ydl_opts)
        self.ydl = yt_dlp.YoutubeDL(base_opts)

    def find_best_match(self, track: SpotifyTrack) -> Tuple[Optional[str], Optional[str]]:
        """
        Search YouTube for the track and return (video_url, video_title).
        Returns (None, None) if no viable candidate found.
        """
        # Direct URL check (e.g. YouTube URL specified in text file)
        direct = getattr(track, "direct_url", "")
        if direct and ("youtube.com" in direct or "youtu.be" in direct):
            return direct, track.title

        # Try primary query
        query = f"ytsearch5:{track.search_query}"
        candidates = self._search(query)

        # If primary failed or yielded nothing, try simple query
        if not candidates:
            simple_query = f"ytsearch5:{track.artist_str} {track.title}"
            candidates = self._search(simple_query)

        if not candidates:
            return None, None

        best_score = -9999
        best_candidate = None

        target_duration = track.duration_ms / 1000.0 if track.duration_ms else 0

        for entry in candidates:
            score = self._score_candidate(entry, track, target_duration)
            if score > best_score:
                best_score = score
                best_candidate = entry

        if best_candidate:
            url = best_candidate.get("url") or best_candidate.get("webpage_url")
            if not url and best_candidate.get("id"):
                url = f"https://www.youtube.com/watch?v={best_candidate['id']}"
            return url, best_candidate.get("title", "")

        return None, None

    def _search(self, query: str) -> List[Dict[str, Any]]:
        try:
            result = self.ydl.extract_info(query, download=False)
            if result and "entries" in result:
                return [e for e in result["entries"] if e]
        except Exception:
            pass
        return []

    def _score_candidate(self, entry: Dict[str, Any], track: SpotifyTrack, target_sec: float) -> float:
        score = 100.0
        v_title = (entry.get("title") or "").lower()
        channel = (entry.get("channel") or entry.get("uploader") or "").lower()
        duration = entry.get("duration")

        # 1. Duration check (Crucial for music tracks)
        if duration and target_sec > 0:
            diff = abs(duration - target_sec)
            if diff <= 3:
                score += 35  # Near perfect duration match
            elif diff <= 10:
                score += 20
            elif diff <= 25:
                score += 5
            elif diff > 60:
                score -= 100  # Likely 1-hour loop, live set, or wrong song
            else:
                score -= diff * 1.5

        # 2. Artist match
        artist_found = False
        for artist in track.artists:
            a_lower = artist.lower()
            if a_lower in v_title or a_lower in channel:
                score += 20
                artist_found = True
                break
        if not artist_found and track.artists:
            score -= 25

        # 3. Title match
        t_lower = track.title.lower()
        clean_track_title = re.sub(r"[\(\[].*?[\)\]]", "", t_lower).strip()
        if clean_track_title in v_title:
            score += 30
        else:
            # Word overlap ratio
            t_words = set(re.findall(r"\w+", clean_track_title))
            v_words = set(re.findall(r"\w+", v_title))
            if t_words:
                overlap = len(t_words & v_words) / len(t_words)
                score += overlap * 25

        # 4. Official Audio / Topic Bonus
        if "topic" in channel:
            score += 40  # YouTube Music Official Topic Channel
        for pos in self.POSITIVE_KEYWORDS:
            if pos in v_title:
                score += 12

        # 5. Penalties for unwanted types (unless present in original track title)
        for neg in self.NEGATIVE_KEYWORDS:
            if neg in v_title and neg not in t_lower:
                score -= 45

        return score
