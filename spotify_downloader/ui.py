"""
Friendly console interface for the Spotify Downloader.

The start screen is intentionally dependency-free and calm: a compact banner,
one clear menu, short prompts and settings that persist between runs.  It sits
on top of the existing download engine in ``cli.py`` so all command-line
behaviour keeps working exactly as before.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import unicodedata
import urllib.parse
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from .autocomplete import YouTubeSuggester, prompt_with_autocomplete
from .utils import find_ffmpeg

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_FILE = PROJECT_ROOT / "config.json"

DEFAULT_PREFS: Dict[str, object] = {
    "format": "flac",
    "quality": "320",
    "threads": 2,
    "output": "./downloads",
    "cookies_from_browser": "",
    "cookie_file": "",
}

FORMAT_CHOICES: List[Tuple[str, str, str]] = [
    ("flac", "FLAC", "lossless - best quality"),
    ("mp3", "MP3", "plays on almost anything"),
    ("m4a", "M4A", "Apple / iTunes friendly"),
    ("opus", "OPUS", "small files, great quality"),
    ("wav", "WAV", "uncompressed audio"),
]

QUALITY_CHOICES: List[Tuple[str, str, str]] = [
    ("320", "320 kbps", "best quality"),
    ("256", "256 kbps", "great quality"),
    ("192", "192 kbps", "good quality, smaller"),
    ("128", "128 kbps", "smallest files"),
]

BROWSER_CHOICES: List[Tuple[str, str]] = [
    ("", "Off"),
    ("chrome", "Chrome"),
    ("edge", "Edge"),
    ("firefox", "Firefox"),
    ("brave", "Brave"),
]

TEXT_SUFFIXES = (".txt", ".csv", ".tsv")


# ---------------------------------------------------------------------------
# Styling helpers (plain ANSI, no external dependencies)
# ---------------------------------------------------------------------------

class _C:
    ACCENT = "\033[92m"   # bright green
    WHITE = "\033[97m"
    MUTED = "\033[90m"
    FAINT = "\033[90m"
    WARN = "\033[93m"
    ERROR = "\033[91m"
    BOLD = "\033[1m"
    DIM = "\033[2m"
    UNDERLINE = "\033[4m"
    RESET = "\033[0m"


def _colors_enabled() -> bool:
    if os.environ.get("NO_COLOR"):
        return False
    try:
        return bool(sys.stdout and sys.stdout.isatty())
    except Exception:
        return False


def _links_enabled() -> bool:
    try:
        return bool(sys.stdout and sys.stdout.isatty())
    except Exception:
        return False


def _style(text: str, *codes: str) -> str:
    if not text or not codes or not _colors_enabled():
        return text
    return "".join(codes) + text + _C.RESET


def path_to_file_uri(path: str | Path) -> str:
    """Convert a local filesystem path into a clickable file:// URI."""
    resolved = Path(path).expanduser().resolve()
    if sys.platform != "win32":
        return resolved.as_uri()
    posix = resolved.as_posix()
    prefix = "file:" if posix.startswith("//") else "file:///"
    # Keep non-ASCII characters unescaped on Windows so ShellExecuteW /
    # PathCreateFromUrlW does not decode UTF-8 percent bytes as Latin-1.
    encoded = "".join(
        urllib.parse.quote(ch, safe="/:") if ord(ch) < 128 else ch
        for ch in posix
    )
    return prefix + encoded


def format_file_link(text: str, path: str | Path, *codes: str) -> str:
    """Wrap visible text in an OSC 8 file:// hyperlink when stdout is a TTY."""
    linked = text
    if text and _links_enabled():
        try:
            uri = path_to_file_uri(path)
            linked = f"\033]8;;{uri}\033\\{text}\033]8;;\033\\"
        except Exception:
            linked = text
    return _style(linked, *codes) if codes else linked


def open_local_path(path: str | Path) -> None:
    """Open a local file or folder with the OS default application."""
    target = Path(path).expanduser().resolve()
    if sys.platform == "win32":
        os.startfile(str(target))
    elif sys.platform == "darwin":
        subprocess.Popen(
            ["open", str(target)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    else:
        subprocess.Popen(
            ["xdg-open", str(target)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )


def _char_width(ch: str) -> int:
    if unicodedata.combining(ch):
        return 0
    if unicodedata.east_asian_width(ch) in ("W", "F"):
        return 2
    return 1


def _plain_width(text: str) -> int:
    return sum(_char_width(ch) for ch in text)


def _fit_plain(text: str, width: int) -> str:
    """Trim plain text to a terminal width, adding an ellipsis if needed."""
    if width <= 0:
        return ""
    if _plain_width(text) <= width:
        return text
    out: List[str] = []
    used = 0
    for ch in text:
        cw = _char_width(ch)
        if used + cw > width - 1:
            break
        out.append(ch)
        used += cw
    return "".join(out).rstrip() + "…"


def _term_width() -> int:
    cols = shutil.get_terminal_size((80, 24)).columns
    return max(38, min(72, cols - 2))


# ---------------------------------------------------------------------------
# Reusable presentation blocks
# ---------------------------------------------------------------------------

def _box_row(parts: Sequence[Tuple[str, str]], width: int) -> str:
    content = "".join(_style(text, codes) if codes else text for text, codes in parts)
    used = sum(_plain_width(text) for text, _ in parts)
    inner = max(0, width - 4)
    pad = " " * max(0, inner - used)
    return f"{_style('│', _C.FAINT)} {content}{pad} {_style('│', _C.FAINT)}"


def _box_line(
    left: Sequence[Tuple[str, str]],
    right: str,
    width: int,
    right_codes: str = "",
) -> str:
    inner = max(0, width - 4)
    used = sum(_plain_width(text) for text, _ in left)
    gap = inner - used - _plain_width(right)
    parts: List[Tuple[str, str]] = list(left)
    if right and gap >= 1:
        parts.append((" " * gap, ""))
        parts.append((right, right_codes))
    return _box_row(parts, width)


def print_banner() -> None:
    """Print the compact app banner."""
    width = _term_width()
    edge = _style("─" * (width - 2), _C.FAINT)
    print()
    print("  " + _style("╭", _C.FAINT) + edge + _style("╮", _C.FAINT))
    print("  " + _box_row([("", "")], width))
    print(
        "  "
        + _box_line(
            [
                ("♫  ", _C.ACCENT + _C.BOLD),
                ("SPOTIFY ", _C.WHITE + _C.BOLD),
                ("DOWNLOADER", _C.ACCENT + _C.BOLD),
            ],
            "powered by yt-dlp",
            width,
            _C.FAINT + _C.DIM,
        )
    )
    subtitle = _fit_plain(
        "Spotify playlists  ·  YouTube Music  ·  song search  ·  text files",
        width - 7,
    )
    print("  " + _box_row([("   " + subtitle, _C.MUTED)], width))
    print("  " + _box_row([("", "")], width))
    print("  " + _style("╰", _C.FAINT) + edge + _style("╯", _C.FAINT))


def print_status(prefs: Dict[str, object]) -> None:
    """One-line view of the settings that affect the next download."""
    fmt = str(prefs.get("format", "flac")).upper()
    quality = str(prefs.get("quality", "320"))
    try:
        threads = int(prefs.get("threads", 2))
    except (TypeError, ValueError):
        threads = 2
    out = _display_path(str(prefs.get("output") or "./downloads"))
    out = _fit_plain(out, max(12, _term_width() - 35))
    quality_text = " lossless" if fmt in ("FLAC", "WAV") else f" {quality} kbps"
    sep = _style("  │  ", _C.FAINT)
    print(
        "  "
        + _style(fmt, _C.ACCENT + _C.BOLD)
        + _style(quality_text, _C.MUTED)
        + sep
        + _style(f"{threads} thread{'s' if threads != 1 else ''}", _C.MUTED)
        + sep
        + _style(out, _C.MUTED)
    )


def section(title: str) -> None:
    """Print a titled divider line."""
    width = _term_width()
    used = _plain_width(title) + 6  # two spaces + dashes + spaces
    trailing = max(4, width - used)
    print(
        "  "
        + _style("──", _C.FAINT)
        + " "
        + _style(title, _C.WHITE + _C.BOLD)
        + " "
        + _style("─" * trailing, _C.FAINT)
    )


def meta(label: str, value: str) -> None:
    """Print an aligned label/value row used in summaries."""
    value = _fit_plain(value, max(12, _term_width() - 18))
    print(f"  {_style(label.ljust(12), _C.MUTED)}{_style(value, _C.WHITE)}")


def meta_link(
    label: str,
    display_value: str,
    target_path: str | Path,
    hint: str = "",
    short_hint: str = "",
    emphasize: bool = False,
) -> None:
    """Print an aligned label/value row whose value is a clickable file:// link."""
    max_w = max(12, _term_width() - 18)
    hint_text = ""
    if _links_enabled() and hint:
        value_w = _plain_width(display_value)
        if value_w + _plain_width(hint) <= max_w:
            hint_text = hint
        elif short_hint and value_w + _plain_width(short_hint) <= max_w:
            hint_text = short_hint
        elif max_w - _plain_width(short_hint or hint) >= 18:
            hint_text = short_hint or hint
    fitted = _fit_plain(display_value, max(12, max_w - _plain_width(hint_text)))
    codes = (_C.ACCENT, _C.UNDERLINE) if emphasize else (_C.WHITE,)
    linked = format_file_link(fitted, target_path, *codes)
    suffix = _style(hint_text, _C.FAINT) if hint_text else ""
    print(f"  {_style(label.ljust(12), _C.MUTED)}{linked}{suffix}")


_SYMBOLS = {
    "info": ("·", _C.MUTED),
    "ok": ("✓", _C.ACCENT),
    "warn": ("!", _C.WARN),
    "error": ("×", _C.ERROR),
}


def note(message: str, kind: str = "info") -> None:
    """Print a short inline message with a status symbol."""
    symbol, color = _SYMBOLS.get(kind, _SYMBOLS["info"])
    print(f"  {_style(symbol, color + _C.BOLD)} {message}")


# ---------------------------------------------------------------------------
# Input helpers
# ---------------------------------------------------------------------------

def _prompt(label: str, default: str = "") -> str:
    hint = _style(f" [{default}]", _C.FAINT) if default else ""
    sys.stdout.write(f"  {_style(label, _C.MUTED)}{hint} {_style('›', _C.ACCENT)} ")
    sys.stdout.flush()
    return input()


def _clean_source(raw: str) -> str:
    text = (raw or "").lstrip("\ufeff").strip()
    while len(text) >= 2 and text[0] == text[-1] and text[0] in ("'", '"'):
        text = text[1:-1].strip()
    return text


def _display_path(raw: str) -> str:
    """Make a path short enough to display nicely."""
    text = (raw or "").strip().strip("'\"")
    try:
        path = Path(os.path.expandvars(text)).expanduser()
        if path.is_absolute():
            try:
                relative = path.relative_to(Path.cwd())
                text = "." + os.sep + str(relative) if str(relative) else "."
            except ValueError:
                text = str(path)
        elif not text:
            text = "."
    except Exception:
        pass
    return text


def _menu_row(key: str, label: str, description: str, width: int) -> str:
    label_width = 20 if width >= 60 else 14
    line = (
        "  "
        + _style(f"[{key}]", _C.ACCENT + _C.BOLD)
        + "  "
        + _style(label.ljust(label_width), _C.WHITE + _C.BOLD)
    )
    if description:
        available = width - (2 + 3 + 2 + label_width + 1)
        line += " " + _style(_fit_plain(description, max(4, available)), _C.MUTED)
    return line


def _main_menu() -> str:
    width = _term_width()
    print()
    section("What would you like to do?")
    print()
    print(_menu_row("1", "Song or link", "type a name or paste a URL", width))
    print(_menu_row("2", "Text file", "download a list from a file", width))
    print(_menu_row("3", "Settings", "format, quality & save folder", width))
    print(_menu_row("4", "Exit", "close the downloader", width))
    print()
    while True:
        answer = _prompt("Select", "1").strip().lower()
        if not answer:
            return "1"
        if answer in ("1", "2", "3", "4"):
            return answer
        if answer in ("q", "quit", "exit"):
            return "4"
        note("Please choose 1, 2, 3 or 4.", "warn")


def _ask_song(suggester: YouTubeSuggester) -> str:
    print()
    section("Song or link")
    print("  " + _style("Paste a Spotify / YouTube Music link, or type a song name.", _C.MUTED))
    hint = _fit_plain(
        "Tab autocomplete  ·  ↑/↓ choose  ·  Enter confirm  ·  blank goes back",
        max(10, _term_width() - 2),
    )
    print("  " + _style(hint, _C.FAINT))
    print()
    prompt = f"  {_style('Song or link', _C.WHITE + _C.BOLD)} {_style('›', _C.ACCENT)} "
    raw = prompt_with_autocomplete(
        prompt_text=prompt,
        prompt_color="",
        suggester=suggester,
    )
    return _clean_source(raw)


def _recent_text_files(limit: int = 6) -> List[Path]:
    folders = [Path.cwd(), Path.home() / "Downloads", PROJECT_ROOT]
    found: List[Path] = []
    seen = set()
    for folder in folders:
        try:
            entries = list(folder.iterdir())
        except Exception:
            continue
        for item in entries:
            try:
                if not item.is_file() or item.suffix.lower() not in TEXT_SUFFIXES:
                    continue
                if item.name.lower() in ("cookies.txt", "cookie.txt"):
                    continue
                resolved = item.resolve()
                if resolved in seen:
                    continue
                seen.add(resolved)
                found.append(item)
            except Exception:
                continue

    def modified(path: Path) -> float:
        try:
            return path.stat().st_mtime
        except OSError:
            return 0.0

    found.sort(key=modified, reverse=True)
    return found[:limit]


def _folder_label(path: Path) -> str:
    try:
        parent = path.resolve().parent
        if parent == Path.cwd().resolve():
            return "current folder"
        return parent.name or str(parent)
    except Exception:
        return ""


def _ask_file() -> str:
    print()
    section("Text file")
    hint = "One song per line. Drag & drop works. Leave blank to go back."
    print("  " + _style(_fit_plain(hint, max(10, _term_width() - 2)), _C.MUTED))
    files = _recent_text_files()
    if files:
        print()
        print("  " + _style("Recent files", _C.WHITE + _C.BOLD))
        for index, path in enumerate(files, start=1):
            name = _fit_plain(path.name, max(18, _term_width() - 34))
            where = _style(_fit_plain(_folder_label(path), 16), _C.FAINT)
            print(f"  {_style(f'[{index}]', _C.ACCENT + _C.BOLD)}  {name}  {where}")
    print()
    while True:
        raw = _prompt("File", "").strip()
        if not raw:
            return ""
        if raw.isdigit() and files and 1 <= int(raw) <= len(files):
            path = files[int(raw) - 1]
        else:
            path = Path(_clean_source(raw)).expanduser()
        try:
            if not path.is_file():
                note(f"File not found: {path}", "error")
                continue
            if path.suffix.lower() not in TEXT_SUFFIXES:
                note("That is not a .txt, .csv or .tsv file.", "warn")
                continue
        except OSError as exc:
            note(f"Could not use that path: {exc}", "error")
            continue
        return str(path)


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

def load_preferences() -> Dict[str, object]:
    prefs = dict(DEFAULT_PREFS)
    try:
        if CONFIG_FILE.exists():
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            saved = data.get("preferences") if isinstance(data, dict) else None
            if isinstance(saved, dict):
                valid_formats = {key for key, _, _ in FORMAT_CHOICES}
                valid_qualities = {key for key, _, _ in QUALITY_CHOICES}
                if saved.get("format") in valid_formats:
                    prefs["format"] = saved["format"]
                if str(saved.get("quality")) in valid_qualities:
                    prefs["quality"] = str(saved["quality"])
                try:
                    threads = int(saved.get("threads"))
                    if 1 <= threads <= 8:
                        prefs["threads"] = threads
                except (TypeError, ValueError):
                    pass
                output = saved.get("output")
                if isinstance(output, str) and output.strip():
                    prefs["output"] = output.strip()
                browser = saved.get("cookies_from_browser")
                if isinstance(browser, str) and browser in {key for key, _ in BROWSER_CHOICES}:
                    prefs["cookies_from_browser"] = browser
                cookie_file = saved.get("cookie_file")
                if isinstance(cookie_file, str) and cookie_file.strip():
                    prefs["cookie_file"] = cookie_file.strip()
    except Exception:
        pass
    return prefs


def _save_preferences(prefs: Dict[str, object]) -> None:
    data: Dict[str, object] = {}
    try:
        if CONFIG_FILE.exists():
            loaded = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        data["preferences"] = {
            key: prefs.get(key, DEFAULT_PREFS[key]) for key in DEFAULT_PREFS
        }
        temp = CONFIG_FILE.with_name(CONFIG_FILE.name + ".tmp")
        temp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        temp.replace(CONFIG_FILE)
    except (OSError, ValueError) as exc:
        note(f"Could not save settings: {exc}", "error")


def _settings_row(key: str, label: str, value: str, width: int) -> None:
    key_text = _style(f"[{key}]", _C.ACCENT + _C.BOLD)
    label_text = label.ljust(20)
    value = _fit_plain(value, max(8, width - 29))
    print(f"  {key_text}  {label_text}{_style(value, _C.MUTED)}")


def _format_label(prefs: Dict[str, object]) -> str:
    return str(prefs.get("format", "flac")).upper()


def _quality_label(prefs: Dict[str, object]) -> str:
    if str(prefs.get("format", "")).lower() in ("flac", "wav"):
        return "not used (lossless)"
    return f"{prefs.get('quality', '320')} kbps"


def _cookies_label(prefs: Dict[str, object]) -> str:
    browser = str(prefs.get("cookies_from_browser") or "")
    if browser:
        names = dict(BROWSER_CHOICES)
        return f"From {names.get(browser, browser.title())}"
    cookie_file = str(prefs.get("cookie_file") or "")
    if cookie_file:
        return Path(cookie_file).name or "cookies.txt"
    return "Off"


def _choose_format(prefs: Dict[str, object]) -> None:
    print()
    section("Audio format")
    print()
    current = str(prefs.get("format", "flac")).lower()
    current_index = 1
    for index, (key, label, description) in enumerate(FORMAT_CHOICES, start=1):
        if key == current:
            current_index = index
        marker = "  " + _style("← current", _C.ACCENT) if key == current else ""
        print(
            f"  {_style(f'[{index}]', _C.ACCENT + _C.BOLD)}  "
            f"{_style(label.ljust(6), _C.WHITE + _C.BOLD)}"
            f"{_style(description, _C.MUTED)}{marker}"
        )
    print()
    answer = _prompt(f"Choose 1-{len(FORMAT_CHOICES)}", str(current_index)).strip().lower()
    if answer in ("0", "", "q"):
        return
    if answer.isdigit() and 1 <= int(answer) <= len(FORMAT_CHOICES):
        prefs["format"] = FORMAT_CHOICES[int(answer) - 1][0]
    else:
        note("Keeping the current format.", "info")


def _choose_quality(prefs: Dict[str, object]) -> None:
    print()
    section("Bitrate")
    print()
    if str(prefs.get("format", "")).lower() in ("flac", "wav"):
        note("This is a lossless format, so bitrate does not apply.", "info")
        print()
    current = str(prefs.get("quality", "320"))
    current_index = next(
        (i for i, (key, _, _) in enumerate(QUALITY_CHOICES, start=1) if key == current),
        1,
    )
    for index, (key, label, description) in enumerate(QUALITY_CHOICES, start=1):
        marker = "  " + _style("← current", _C.ACCENT) if key == current else ""
        print(
            f"  {_style(f'[{index}]', _C.ACCENT + _C.BOLD)}  "
            f"{_style(label.ljust(10), _C.WHITE + _C.BOLD)}"
            f"{_style(description, _C.MUTED)}{marker}"
        )
    print()
    answer = _prompt(f"Choose 1-{len(QUALITY_CHOICES)}", str(current_index)).strip().lower()
    if answer in ("0", "", "q"):
        return
    if answer.isdigit() and 1 <= int(answer) <= len(QUALITY_CHOICES):
        prefs["quality"] = QUALITY_CHOICES[int(answer) - 1][0]
    else:
        note("Keeping the current bitrate.", "info")


def _choose_threads(prefs: Dict[str, object]) -> None:
    print()
    section("Parallel downloads")
    print()
    print("  " + _style("How many songs should download at the same time?", _C.MUTED))
    print("  " + _style("2-4 is a safe balance; higher values may hit YouTube limits.", _C.FAINT))
    print()
    answer = _prompt("Threads 1-8", str(prefs.get("threads", 2))).strip().lower()
    if answer in ("0", "", "q"):
        return
    if answer.isdigit() and 1 <= int(answer) <= 8:
        prefs["threads"] = int(answer)
    else:
        note("Keeping the current setting.", "warn")


def _choose_output(prefs: Dict[str, object]) -> None:
    print()
    section("Save folder")
    print()
    print("  " + _style(f"Current: {_display_path(str(prefs.get('output', './downloads')))}", _C.MUTED))
    print("  " + _style("Enter keeps the current folder. A new folder is created automatically.", _C.FAINT))
    print()
    answer = _clean_source(_prompt("Folder", ""))
    if not answer:
        return
    try:
        candidate = Path(answer).expanduser()
        if candidate.exists() and not candidate.is_dir():
            note("That path points to a file, not a folder.", "error")
            return
    except OSError as exc:
        note(f"Could not use that folder: {exc}", "error")
        return
    prefs["output"] = answer
    note(f"Downloads will be saved to {_display_path(answer)}", "ok")


def _choose_cookies(prefs: Dict[str, object]) -> None:
    print()
    section("YouTube cookies")
    print()
    print(
        "  "
        + _style(
            "Useful for age-restricted videos or “confirm you’re not a bot” errors.",
            _C.MUTED,
        )
    )
    print()
    browser = str(prefs.get("cookies_from_browser") or "")
    has_cookie_file = bool(prefs.get("cookie_file"))
    for index, (key, label) in enumerate(BROWSER_CHOICES):
        marker = ""
        if key == browser or (key == "" and not browser and not has_cookie_file):
            marker = "  " + _style("← current", _C.ACCENT)
        print(f"  {_style(f'[{index}]', _C.ACCENT + _C.BOLD)}  {label}{marker}")
    file_marker = "  " + _style("← current", _C.ACCENT) if has_cookie_file else ""
    print(f"  {_style('[5]', _C.ACCENT + _C.BOLD)}  cookies.txt file{file_marker}")
    print()
    if has_cookie_file:
        default = "5"
    else:
        default = str(
            next(
                (index for index, (key, _label) in enumerate(BROWSER_CHOICES) if key == browser),
                0,
            )
        )
    answer = _prompt("Choose", default).strip().lower()
    if answer in ("q",):
        return
    if not answer:
        answer = default
    if not answer.isdigit() or not 0 <= int(answer) <= 5:
        note("Keeping the current cookie setting.", "warn")
        return
    choice = int(answer)
    if choice == 5:
        print()
        path_raw = _clean_source(_prompt("cookies.txt path", str(prefs.get("cookie_file") or "")))
        if not path_raw:
            return
        path = Path(path_raw).expanduser()
        if not path.is_file():
            note(f"File not found: {path}", "error")
            return
        prefs["cookies_from_browser"] = ""
        prefs["cookie_file"] = str(path)
        note("Cookies will be loaded from the file.", "ok")
    else:
        key = BROWSER_CHOICES[choice][0]
        prefs["cookies_from_browser"] = key
        prefs["cookie_file"] = ""
        if key:
            note(f"Cookies will be loaded from {BROWSER_CHOICES[choice][1]}.", "ok")
        else:
            note("Cookies are off.", "ok")


def _settings_menu(prefs: Dict[str, object]) -> None:
    width = _term_width()
    while True:
        print()
        section("Settings")
        print()
        _settings_row("1", "Audio format", _format_label(prefs), width)
        _settings_row("2", "Bitrate", _quality_label(prefs), width)
        _settings_row("3", "Parallel downloads", f"{prefs.get('threads', 2)} at a time", width)
        _settings_row("4", "Save folder", _display_path(str(prefs.get("output", "./downloads"))), width)
        _settings_row("5", "YouTube cookies", _cookies_label(prefs), width)
        _settings_row("6", "Reset to defaults", "", width)
        _settings_row("0", "Back", "", width)
        print()
        answer = _prompt("Change", "0").strip().lower()
        if answer in ("", "0", "b", "back", "q"):
            return
        if answer == "1":
            _choose_format(prefs)
        elif answer == "2":
            _choose_quality(prefs)
        elif answer == "3":
            _choose_threads(prefs)
        elif answer == "4":
            _choose_output(prefs)
        elif answer == "5":
            _choose_cookies(prefs)
        elif answer == "6":
            prefs.clear()
            prefs.update(DEFAULT_PREFS)
            note("Defaults restored.", "ok")
        else:
            note("Please choose a number from the list.", "warn")
            continue
        _save_preferences(prefs)
        if answer != "6":
            note("Settings saved.", "ok")


# ---------------------------------------------------------------------------
# Wizard
# ---------------------------------------------------------------------------

def _download_config(source: str, prefs: Dict[str, object]) -> Dict[str, object]:
    return {
        "url": source,
        "format": prefs["format"],
        "quality": prefs["quality"],
        "output": prefs["output"],
        "threads": int(prefs["threads"]),
        "limit": None,
        "ffmpeg_path": None,
        "client_id": None,
        "client_secret": None,
        "no_tags": False,
        "no_m3u": False,
        "overwrite": False,
        "cookies_from_browser": prefs.get("cookies_from_browser") or None,
        "cookies": prefs.get("cookie_file") or None,
        "dry_run": False,
    }


def _pause(
    message: str = "Press Enter to return to the menu",
    play_path: Optional[Path] = None,
    folder_path: Optional[Path] = None,
) -> None:
    has_play = bool(play_path and play_path.exists())
    has_folder = bool(folder_path and folder_path.exists())
    if has_play:
        prompt_msg = (
            "Press P to play, O to open folder, or Enter for menu"
            if has_folder
            else "Press P to play, or Enter for menu"
        )
    elif has_folder:
        prompt_msg = "Press O to open folder, or Enter for menu"
    else:
        prompt_msg = message

    while True:
        sys.stdout.write(f"  {_style(prompt_msg, _C.MUTED)} ")
        sys.stdout.flush()
        answer = input().strip().lower()
        if answer in ("p", "play") and play_path and play_path.exists():
            try:
                open_local_path(play_path)
                note(f"Opening {play_path.name}...", "ok")
            except Exception as exc:
                note(f"Could not open file: {exc}", "error")
            continue
        if answer in ("o", "open") and folder_path and folder_path.exists():
            try:
                open_local_path(folder_path)
                note(f"Opening {_display_path(str(folder_path))}...", "ok")
            except Exception as exc:
                note(f"Could not open folder: {exc}", "error")
            continue
        return


def _goodbye() -> None:
    print()
    print("  " + _style("♫", _C.ACCENT + _C.BOLD) + "  " + _style("Thanks for listening. See you next time!", _C.WHITE))
    print()


def run_wizard() -> int:
    """Run the interactive start menu until the user exits."""
    prefs = load_preferences()
    print_banner()
    print_status(prefs)
    if find_ffmpeg() is None:
        note(
            "FFmpeg was not found. Install it or use Parabolic's bundled copy for conversions.",
            "warn",
        )

    suggester = YouTubeSuggester()
    try:
        while True:
            choice = _main_menu()
            if choice == "4":
                _goodbye()
                return 0
            if choice == "3":
                _settings_menu(prefs)
                print_status(prefs)
                continue

            source = _ask_file() if choice == "2" else _ask_song(suggester)
            if not source:
                continue
            print()
            play_path: Optional[Path] = None
            folder_path: Optional[Path] = None
            try:
                from .cli import run_download

                code, play_path, folder_path = run_download(_download_config(source, prefs))
            except KeyboardInterrupt:
                print()
                note("Download cancelled.", "warn")
                _pause()
                continue
            except Exception as exc:
                print()
                note(f"Something went wrong: {exc}", "error")
                _pause()
                continue

            if code != 0:
                _pause("Press Enter to return to the menu")
            else:
                _pause(play_path=play_path, folder_path=folder_path if play_path else None)
    except (EOFError, KeyboardInterrupt):
        print()
        _goodbye()
        return 0
