"""
Interactive YouTube / YouTube Music live autocomplete prompt for Windows consoles.
Fetches non-blocking suggestions as the user types a song name and renders a
selectable dropdown underneath the input line using standard library modules only.
"""

from __future__ import annotations

import ctypes
import json
import re
import shutil
import sys
import threading
import time
import unicodedata
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

from .utils import Colors, colorize

if sys.platform == "win32":
    import msvcrt


_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_DRIVE_PATH_RE = re.compile(r"^[a-zA-Z]:[/\\]")

_YTM_SUGGEST_URL = "https://music.youtube.com/youtubei/v1/music/get_search_suggestions?prettyPrint=false"
_YT_FIREFOX_SUGGEST_URL = "https://suggestqueries.google.com/complete/search?client=firefox&ds=yt&q="


@dataclass(frozen=True)
class Suggestion:
    """Represents one autocomplete entry shown under the song prompt."""

    kind: str  # "song", "video", or "search"
    title: str
    artist: str = ""
    meta: str = ""
    video_id: str = ""
    query_text: str = ""

    @property
    def fill_text(self) -> str:
        """Text inserted into the prompt when pressing Tab / Right."""
        if self.kind == "song" and self.artist:
            return f"{self.artist} - {self.title}"
        return self.query_text or self.title

    @property
    def target_value(self) -> str:
        """Value passed to the downloader when this suggestion is confirmed."""
        if self.video_id:
            return f"https://music.youtube.com/watch?v={self.video_id}"
        return self.query_text or self.title

    @property
    def display_confirm(self) -> str:
        """Human-readable label shown on the prompt line after selection."""
        if self.kind == "song" and self.artist:
            return f"{self.artist} - {self.title}"
        return self.query_text or self.title


def _clean_text(text: str) -> str:
    """Strip control characters and ANSI escape sequences from external strings."""
    cleaned = _ANSI_ESCAPE_RE.sub("", text or "")
    return "".join(ch if ord(ch) >= 32 and ord(ch) != 127 else " " for ch in cleaned).strip()


def _char_width(ch: str) -> int:
    """Approximate terminal column width for a single Unicode character."""
    if not ch:
        return 0
    cat = unicodedata.category(ch)
    if cat in ("Mn", "Me", "Cf") or unicodedata.combining(ch):
        return 0
    if unicodedata.east_asian_width(ch) in ("W", "F"):
        return 2
    return 1


def _display_width(text: str) -> int:
    """Return total terminal column width of plain text."""
    return sum(_char_width(ch) for ch in text)


def _truncate_to_width(text: str, max_width: int) -> str:
    """Truncate text so its terminal column width does not exceed max_width."""
    if max_width <= 0:
        return ""
    if _display_width(text) <= max_width:
        return text
    if max_width <= 3:
        out = []
        w = 0
        for ch in text:
            cw = _char_width(ch)
            if w + cw > max_width:
                break
            out.append(ch)
            w += cw
        return "".join(out)

    limit = max_width - 3
    out = []
    w = 0
    for ch in text:
        cw = _char_width(ch)
        if w + cw > limit:
            break
        out.append(ch)
        w += cw
    return "".join(out) + "..."


def _slice_input_window(text: str, cursor_pos: int, max_width: int) -> Tuple[str, int]:
    """
    Slice input text horizontally so it fits within max_width columns on one row
    while keeping cursor_pos visible. Returns (visible_text, cursor_col_offset).
    """
    if max_width <= 4:
        return "", 0

    if _display_width(text) <= max_width:
        return text, _display_width(text[:cursor_pos])

    # Keep cursor near the right edge when scrolling long inputs (e.g. URLs)
    cursor_pos = max(0, min(cursor_pos, len(text)))
    left = text[:cursor_pos]
    right = text[cursor_pos:]

    # Reserve 1 column for '<' scroll prefix when trimmed from the left
    budget_left = max(1, max_width - 2)
    left_chars: List[str] = []
    lw = 0
    for ch in reversed(left):
        cw = _char_width(ch)
        if lw + cw > budget_left:
            break
        left_chars.append(ch)
        lw += cw
    left_chars.reverse()
    left_slice = "".join(left_chars)
    trimmed_left = len(left_slice) < len(left)
    prefix = "<" if trimmed_left else ""
    prefix_w = 1 if trimmed_left else 0

    rem_w = max_width - prefix_w - lw
    right_chars: List[str] = []
    rw = 0
    for ch in right:
        cw = _char_width(ch)
        if rw + cw > rem_w:
            break
        right_chars.append(ch)
        rw += cw
    visible = prefix + left_slice + "".join(right_chars)
    return visible, prefix_w + lw


def _enable_vt_mode() -> bool:
    """Enable Windows Virtual Terminal Processing on stdout without losing flags."""
    if sys.platform != "win32":
        return True
    try:
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        mode = ctypes.c_uint32()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        # ENABLE_PROCESSED_OUTPUT (0x0001) | ENABLE_VIRTUAL_TERMINAL_PROCESSING (0x0004)
        new_mode = mode.value | 0x0001 | 0x0004
        return bool(kernel32.SetConsoleMode(handle, new_mode))
    except Exception:
        return False


def _read_clipboard_text() -> str:
    """Read single-line Unicode text from the Windows clipboard if available."""
    if sys.platform != "win32":
        return ""
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    cf_unicode_text = 13

    user32.OpenClipboard.argtypes = [ctypes.c_void_p]
    user32.OpenClipboard.restype = ctypes.c_int
    user32.GetClipboardData.argtypes = [ctypes.c_uint]
    user32.GetClipboardData.restype = ctypes.c_void_p
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = ctypes.c_int
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalUnlock.restype = ctypes.c_int

    if not user32.OpenClipboard(None):
        return ""
    try:
        handle = user32.GetClipboardData(cf_unicode_text)
        if not handle:
            return ""
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return ""
        try:
            raw = ctypes.wstring_at(ptr)
            # Collapse newlines for single-line song/URL prompt
            return raw.replace("\r\n", " ").replace("\n", " ").replace("\r", " ").strip()
        finally:
            kernel32.GlobalUnlock(handle)
    except Exception:
        return ""
    finally:
        try:
            user32.CloseClipboard()
        except Exception:
            pass


class YouTubeSuggester:
    """Fetches and caches YouTube Music & YouTube search autocomplete suggestions."""

    def __init__(self, timeout: float = 3.0, max_cache: int = 128):
        self.timeout = timeout
        self.max_cache = max_cache
        self._cache: Dict[str, List[Suggestion]] = {}
        self._lock = threading.Lock()

    @staticmethod
    def should_suggest(query: str) -> bool:
        """Skip remote autocomplete for empty inputs, URLs, or local file paths."""
        stripped = query.strip().lstrip("\"'")
        if not stripped:
            return False
        low = stripped.lower()
        if low.startswith(("http://", "https://", "spotify:", "www.", "\\\\")):
            return False
        if _DRIVE_PATH_RE.match(stripped):
            return False
        if low.endswith((".txt", ".csv", ".tsv")):
            return False
        return True

    def get_cached(self, query: str) -> Optional[List[Suggestion]]:
        key = query.strip().lower()
        with self._lock:
            return self._cache.get(key)

    def fetch(self, query: str) -> List[Suggestion]:
        """Fetch suggestions for query, returning cached results when available."""
        clean_q = query.strip()
        if not self.should_suggest(clean_q):
            return []

        key = clean_q.lower()
        with self._lock:
            if key in self._cache:
                return self._cache[key]

        results = self._fetch_ytmusic(clean_q)
        if not results:
            results = self._fetch_youtube_fallback(clean_q)

        with self._lock:
            if len(self._cache) >= self.max_cache:
                # Evict oldest inserted key
                oldest = next(iter(self._cache))
                del self._cache[oldest]
            self._cache[key] = results

        return results

    def _fetch_ytmusic(self, query: str) -> List[Suggestion]:
        payload = json.dumps({
            "input": query,
            "context": {
                "client": {
                    "clientName": "WEB_REMIX",
                    "clientVersion": "1.20241120.01.00",
                    "hl": "en",
                }
            },
        }).encode("utf-8")

        req = urllib.request.Request(
            _YTM_SUGGEST_URL,
            data=payload,
            headers={
                "Content-Type": "application/json",
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/124.0.0.0 Safari/537.36"
                ),
                "Origin": "https://music.youtube.com",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except Exception:
            return []

        return self.parse_ytmusic_response(data)

    @staticmethod
    def parse_ytmusic_response(data: dict) -> List[Suggestion]:
        """Parse YouTube Music get_search_suggestions JSON into Suggestion items."""
        media_items: List[Suggestion] = []
        query_items: List[Suggestion] = []
        seen_media = set()
        seen_queries = set()

        for section in data.get("contents", []):
            renderer = section.get("searchSuggestionsSectionRenderer", {})
            for entry in renderer.get("contents", []):
                if "musicResponsiveListItemRenderer" in entry:
                    mr = entry["musicResponsiveListItemRenderer"]
                    nav = mr.get("navigationEndpoint", {})
                    video_id = (nav.get("watchEndpoint") or {}).get("videoId", "")
                    # Only include directly playable tracks/videos so picking a suggestion downloads one song
                    if not video_id or video_id in seen_media:
                        continue

                    cols: List[str] = []
                    for col in mr.get("flexColumns", []):
                        runs = (
                            col.get("musicResponsiveListItemFlexColumnRenderer", {})
                            .get("text", {})
                            .get("runs", [])
                        )
                        cols.append(_clean_text("".join(r.get("text", "") for r in runs)))

                    title = cols[0] if cols else ""
                    if not title:
                        continue

                    sub = cols[1] if len(cols) > 1 else ""
                    parts = [p.strip() for p in sub.split("•") if p.strip()]
                    head = parts[0].lower() if parts else ""

                    if head == "song":
                        kind = "song"
                        artist = parts[1] if len(parts) >= 2 else ""
                        meta = parts[2] if len(parts) >= 3 else ""
                    else:
                        kind = "video"
                        if len(parts) >= 3:
                            artist = parts[1]
                            meta = parts[2]
                        elif len(parts) == 2:
                            artist = ""
                            meta = parts[1]
                        else:
                            artist = ""
                            meta = ""

                    dedup_key = (title.lower(), artist.lower())
                    if dedup_key in seen_media:
                        continue
                    seen_media.add(video_id)
                    seen_media.add(dedup_key)

                    media_items.append(
                        Suggestion(
                            kind=kind,
                            title=title,
                            artist=artist,
                            meta=meta,
                            video_id=video_id,
                            query_text=f"{artist} - {title}" if artist else title,
                        )
                    )

                elif "searchSuggestionRenderer" in entry:
                    sr = entry["searchSuggestionRenderer"]
                    q_text = (
                        sr.get("navigationEndpoint", {})
                        .get("searchEndpoint", {})
                        .get("query", "")
                    )
                    if not q_text:
                        runs = sr.get("suggestion", {}).get("runs", [])
                        q_text = "".join(r.get("text", "") for r in runs)
                    q_text = _clean_text(q_text)
                    q_low = q_text.lower()
                    if not q_text or q_low in seen_queries:
                        continue
                    seen_queries.add(q_low)
                    query_items.append(
                        Suggestion(
                            kind="search",
                            title=q_text,
                            query_text=q_text,
                        )
                    )

        # Balance direct song/video picks (top) and search completions (bottom), up to 8 total
        max_total = 8
        if len(media_items) >= 4 and len(query_items) >= 4:
            return media_items[:4] + query_items[:4]
        combined = media_items[:max_total]
        remaining = max_total - len(combined)
        if remaining > 0:
            combined.extend(query_items[:remaining])
        return combined[:max_total]

    def _fetch_youtube_fallback(self, query: str) -> List[Suggestion]:
        url = _YT_FIREFOX_SUGGEST_URL + urllib.parse.quote(query)
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except Exception:
            return []

        if not isinstance(data, list) or len(data) < 2 or not isinstance(data[1], list):
            return []

        out: List[Suggestion] = []
        seen = set()
        for raw in data[1]:
            if not isinstance(raw, str):
                continue
            cleaned = _clean_text(raw)
            low = cleaned.lower()
            if cleaned and low not in seen:
                seen.add(low)
                out.append(Suggestion(kind="search", title=cleaned, query_text=cleaned))
            if len(out) >= 8:
                break
        return out


class _SuggestionWorker:
    """Debounced background worker that keeps keyboard input completely non-blocking."""

    def __init__(
        self,
        suggester: YouTubeSuggester,
        on_results: Callable[[int, str, List[Suggestion]], None],
        debounce_sec: float = 0.14,
    ):
        self._suggester = suggester
        self._on_results = on_results
        self._debounce_sec = debounce_sec
        self._cond = threading.Condition()
        self._pending_query: Optional[str] = None
        self._pending_gen = 0
        self._pending_at = 0.0
        self._stopped = False
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def request(self, query: str, generation: int) -> None:
        with self._cond:
            self._pending_query = query
            self._pending_gen = generation
            self._pending_at = time.monotonic()
            self._cond.notify()

    def cancel_pending(self, generation: int) -> None:
        with self._cond:
            self._pending_query = None
            self._pending_gen = generation
            self._cond.notify()

    def stop(self) -> None:
        with self._cond:
            self._stopped = True
            self._cond.notify()

    def _run(self) -> None:
        while True:
            with self._cond:
                while not self._stopped and self._pending_query is None:
                    self._cond.wait()
                if self._stopped:
                    return

                elapsed = time.monotonic() - self._pending_at
                wait_left = self._debounce_sec - elapsed
                if wait_left > 0:
                    self._cond.wait(timeout=wait_left)
                    continue

                query = self._pending_query
                gen = self._pending_gen
                self._pending_query = None

            if query is not None:
                results = self._suggester.fetch(query)
                self._on_results(gen, query, results)


def _format_suggestion_line(sug: Suggestion, is_selected: bool, max_width: int) -> str:
    """Format one suggestion row safely truncated to fit within max_width columns."""
    prefix = " > " if is_selected else "   "
    if sug.kind == "song":
        tag = "[Song]  "
        main = f"{sug.title} - {sug.artist}" if sug.artist else sug.title
        suffix = f" ({sug.meta})" if sug.meta else ""
    elif sug.kind == "video":
        tag = "[Video] "
        main = f"{sug.title} - {sug.artist}" if sug.artist and sug.artist.lower() not in sug.title.lower() else sug.title
        suffix = f" ({sug.meta})" if sug.meta else ""
    else:
        tag = "[Query] "
        main = sug.title
        suffix = ""

    plain = f"{prefix}{tag}{main}{suffix}"
    clipped = _truncate_to_width(plain, max_width)

    if is_selected:
        pad = " " if _display_width(clipped) < max_width else ""
        return f"\033[7m{Colors.BOLD}{clipped}{pad}{Colors.RESET}"

    # Reconstruct with colors while preserving the exact clipped length budget
    tag_end = len(prefix) + len(tag)
    if len(clipped) <= tag_end:
        return colorize(clipped, Colors.CYAN)

    rest = clipped[tag_end:]
    if sug.kind == "song":
        tag_colored = colorize(tag, Colors.GREEN)
    elif sug.kind == "video":
        tag_colored = colorize(tag, Colors.YELLOW)
    else:
        tag_colored = colorize(tag, Colors.CYAN)

    if suffix and rest.endswith(suffix):
        main_part = rest[: -len(suffix)]
        return f"{prefix}{tag_colored}{main_part}{colorize(suffix, Colors.DIM)}"
    return f"{prefix}{tag_colored}{rest}"


def prompt_with_autocomplete(
    prompt_text: str = "Enter song name (or Q to quit): ",
    prompt_color: str = "",
    suggester: Optional[YouTubeSuggester] = None,
) -> str:
    """
    Read a song name, URL, or file path with live YouTube Music suggestions
    displayed underneath the input line as the user types.

    Falls back to standard input() on non-Windows or non-interactive streams.
    """
    if (
        sys.platform != "win32"
        or not sys.stdin
        or not sys.stdout
        or not sys.stdin.isatty()
        or not sys.stdout.isatty()
        or not _enable_vt_mode()
    ):
        styled = colorize(prompt_text, prompt_color) if prompt_color else prompt_text
        return input(styled)

    suggester = suggester or YouTubeSuggester()
    while prompt_text.startswith("\n"):
        sys.stdout.write("\n")
        prompt_text = prompt_text[1:]
    prompt_plain = _ANSI_ESCAPE_RE.sub("", prompt_text)
    prompt_plain = "".join(ch if ord(ch) >= 32 and ord(ch) != 127 else " " for ch in prompt_plain)
    prompt_len = _display_width(prompt_plain)
    styled_prompt = colorize(prompt_text, prompt_color) if prompt_color else prompt_text

    text = ""
    cursor_pos = 0
    suggestions: List[Suggestion] = []
    selected_idx = -1
    dropdown_dismissed = False
    loading = False
    generation = 0

    state_lock = threading.Lock()
    wake_event = threading.Event()

    def on_results(gen: int, _query: str, results: List[Suggestion]) -> None:
        nonlocal suggestions, selected_idx, loading
        with state_lock:
            if gen != generation:
                return
            suggestions = results
            if selected_idx >= len(suggestions):
                selected_idx = -1
            loading = False
        wake_event.set()

    worker = _SuggestionWorker(suggester, on_results)

    def trigger_lookup(new_text: str) -> None:
        nonlocal generation, suggestions, selected_idx, loading, dropdown_dismissed
        if not suggester.should_suggest(new_text):
            with state_lock:
                dropdown_dismissed = False
                selected_idx = -1
                generation += 1
                suggestions = []
                loading = False
                gen = generation
            worker.cancel_pending(gen)
            return

        cached = suggester.get_cached(new_text)
        if cached is not None:
            with state_lock:
                dropdown_dismissed = False
                selected_idx = -1
                generation += 1
                suggestions = cached
                loading = False
                gen = generation
            worker.cancel_pending(gen)
            return

        with state_lock:
            dropdown_dismissed = False
            selected_idx = -1
            generation += 1
            loading = True
            gen = generation
        worker.request(new_text, gen)

    def insert_text(chunk: str) -> None:
        nonlocal text, cursor_pos
        if not chunk:
            return
        text = text[:cursor_pos] + chunk + text[cursor_pos:]
        cursor_pos += len(chunk)

    def render(final_line: Optional[str] = None) -> None:
        term_size = shutil.get_terminal_size((80, 24))
        cols = max(30, term_size.columns)
        rows = max(10, term_size.lines)
        max_input_w = max(12, cols - prompt_len - 1)

        if final_line is not None:
            vis_final, _ = _slice_input_window(final_line, len(final_line), max_input_w)
            sys.stdout.write(f"\r\033[J{styled_prompt}{vis_final}\n")
            sys.stdout.flush()
            return

        with state_lock:
            cur_suggestions = [] if dropdown_dismissed else list(suggestions)
            cur_selected = -1 if dropdown_dismissed else selected_idx
            is_loading = loading and not dropdown_dismissed

        max_items = max(2, min(8, rows - 5))
        visible_sugs = cur_suggestions[:max_items]

        vis_input, cursor_col_offset = _slice_input_window(text, cursor_pos, max_input_w)
        cursor_col = prompt_len + cursor_col_offset

        buf: List[str] = ["\033[?25l\r\033[J", styled_prompt, vis_input]

        lines_below = 0
        if visible_sugs or is_loading:
            for idx, sug in enumerate(visible_sugs):
                buf.append("\n")
                buf.append(_format_suggestion_line(sug, idx == cur_selected, cols - 1))
                lines_below += 1

            hint_raw = (
                "   Searching YouTube... (Enter to submit typed text)"
                if is_loading and not visible_sugs
                else (
                    "   [Up/Down] choose  [Tab/Right] fill  [Enter] download  [Esc] hide  (updating...)"
                    if is_loading
                    else "   [Up/Down] choose  [Tab/Right] fill  [Enter] download  [Esc] hide"
                )
            )
            buf.append("\n")
            buf.append(colorize(_truncate_to_width(hint_raw, cols - 1), Colors.DIM))
            lines_below += 1

        if lines_below > 0:
            buf.append(f"\033[{lines_below}A")
        buf.append("\r")
        if cursor_col > 0:
            buf.append(f"\033[{cursor_col}C")
        buf.append("\033[?25h")

        sys.stdout.write("".join(buf))
        sys.stdout.flush()

    try:
        render()
        while True:
            if not msvcrt.kbhit():
                wake_event.wait(timeout=0.025)
                if wake_event.is_set():
                    wake_event.clear()
                    render()
                continue

            text_changed = False
            needs_render = False

            # Drain queued characters (e.g. fast typing or clipboard paste) in a single frame
            while msvcrt.kbhit():
                ch = msvcrt.getwch()

                if ch in ("\x00", "\xe0"):
                    # Flush pending text lookup before navigation keys (e.g. Up/Down/Right)
                    if text_changed:
                        trigger_lookup(text)
                        text_changed = False
                    # Extended key prefix: read scan code
                    ext = msvcrt.getwch()
                    with state_lock:
                        cur_count = 0 if dropdown_dismissed else min(len(suggestions), max(2, min(8, shutil.get_terminal_size((80, 24)).lines - 5)))
                    if ext == "H":  # Up Arrow
                        if cur_count > 0:
                            with state_lock:
                                if selected_idx <= -1:
                                    selected_idx = cur_count - 1
                                elif selected_idx == 0:
                                    selected_idx = -1
                                else:
                                    selected_idx -= 1
                            needs_render = True
                    elif ext == "P":  # Down Arrow
                        if cur_count > 0:
                            with state_lock:
                                if selected_idx >= cur_count - 1:
                                    selected_idx = -1
                                else:
                                    selected_idx += 1
                            needs_render = True
                    elif ext == "K":  # Left Arrow
                        if cursor_pos > 0:
                            cursor_pos -= 1
                            needs_render = True
                    elif ext == "M":  # Right Arrow
                        if cursor_pos < len(text):
                            cursor_pos += 1
                            needs_render = True
                        else:
                            with state_lock:
                                chosen = suggestions[selected_idx] if (not dropdown_dismissed and 0 <= selected_idx < len(suggestions)) else None
                            if chosen is not None:
                                text = chosen.fill_text
                                cursor_pos = len(text)
                                text_changed = True
                                needs_render = True
                    elif ext == "G":  # Home
                        if cursor_pos != 0:
                            cursor_pos = 0
                            needs_render = True
                    elif ext == "O":  # End
                        if cursor_pos != len(text):
                            cursor_pos = len(text)
                            needs_render = True
                    elif ext == "S":  # Delete
                        if cursor_pos < len(text):
                            text = text[:cursor_pos] + text[cursor_pos + 1 :]
                            text_changed = True
                            needs_render = True
                    continue

                if ch == "\x03":  # Ctrl+C
                    render(final_line=text)
                    raise KeyboardInterrupt

                if ch in ("\x04", "\x1a"):  # Ctrl+D / Ctrl+Z
                    render(final_line=text)
                    raise EOFError

                if ch in ("\r", "\n"):  # Enter
                    with state_lock:
                        chosen = (
                            suggestions[selected_idx]
                            if (not dropdown_dismissed and 0 <= selected_idx < len(suggestions))
                            else None
                        )
                    if chosen is not None:
                        render(final_line=chosen.display_confirm)
                        return chosen.target_value
                    render(final_line=text)
                    return text

                if ch == "\t":  # Tab: fill highlighted suggestion (or first suggestion)
                    if text_changed:
                        trigger_lookup(text)
                        text_changed = False
                    with state_lock:
                        if not dropdown_dismissed and suggestions:
                            idx = selected_idx if 0 <= selected_idx < len(suggestions) else 0
                            chosen_fill = suggestions[idx].fill_text
                        else:
                            chosen_fill = None
                    if chosen_fill is not None:
                        text = chosen_fill
                        cursor_pos = len(text)
                        text_changed = True
                        needs_render = True
                    continue

                if ch == "\x1b":  # Escape
                    with state_lock:
                        if selected_idx != -1:
                            selected_idx = -1
                            needs_render = True
                        elif not dropdown_dismissed and (suggestions or loading):
                            dropdown_dismissed = True
                            needs_render = True
                        elif text:
                            text = ""
                            cursor_pos = 0
                            text_changed = True
                            needs_render = True
                    continue

                if ch == "\x08":  # Backspace
                    if cursor_pos > 0:
                        text = text[: cursor_pos - 1] + text[cursor_pos:]
                        cursor_pos -= 1
                        text_changed = True
                        needs_render = True
                    continue

                if ch == "\x7f":  # Ctrl+Backspace: delete previous word
                    if cursor_pos > 0:
                        i = cursor_pos
                        while i > 0 and text[i - 1].isspace():
                            i -= 1
                        while i > 0 and not text[i - 1].isspace():
                            i -= 1
                        text = text[:i] + text[cursor_pos:]
                        cursor_pos = i
                        text_changed = True
                        needs_render = True
                    continue

                if ch == "\x16":  # Ctrl+V: fallback clipboard paste
                    clip = _read_clipboard_text()
                    if clip:
                        insert_text(clip)
                        text_changed = True
                        needs_render = True
                    continue

                if ord(ch) >= 32:
                    insert_text(ch)
                    text_changed = True
                    needs_render = True

            if text_changed:
                trigger_lookup(text)
            if needs_render:
                render()
    finally:
        worker.stop()
        try:
            sys.stdout.write("\033[?25h")
            sys.stdout.flush()
        except Exception:
            pass


def run_quick_downloader() -> None:
    """Launch the interactive start screen (kept for backwards compatibility)."""
    from .ui import run_wizard

    raise SystemExit(run_wizard())


if __name__ == "__main__":
    run_quick_downloader()
