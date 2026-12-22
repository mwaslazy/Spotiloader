"""
Utility functions for Spotify YT-DLP Downloader:
- Path and filename sanitization (Windows safe)
- Terminal color styling
- FFmpeg auto-detection
- Duration formatting
"""

import os
import re
import sys
import shutil
from pathlib import Path
from typing import Optional

# ANSI color codes
class Colors:
    HEADER = "\033[95m"
    BLUE = "\033[94m"
    CYAN = "\033[96m"
    GREEN = "\033[92m"
    YELLOW = "\033[93m"
    RED = "\033[91m"
    BOLD = "\033[1m"
    DIM = "\033[2m"
    RESET = "\033[0m"

# Enable VT100 colors and UTF-8 console output on Windows
if sys.platform == "win32":
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        kernel32.SetConsoleMode(kernel32.GetStdHandle(-11), 7)
    except Exception:
        pass
    try:
        if sys.stdout and hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        if sys.stderr and hasattr(sys.stderr, "reconfigure"):
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def colorize(text: str, color: str) -> str:
    """Wrap text in ANSI color sequence."""
    return f"{color}{text}{Colors.RESET}"


def sanitize_filename(name: str, max_length: int = 150) -> str:
    """
    Sanitize string to be safe for filenames across Windows, macOS, and Linux.
    Removes invalid characters (<>:"/\\|?*) and Windows reserved device names.
    """
    # Replace common Unicode whitespace or non-breaking space
    name = name.replace("\u00a0", " ").strip()
    
    # Replace invalid Windows filename characters
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name)
    
    # Strip trailing dots and spaces
    cleaned = cleaned.strip(". ")
    
    # Windows reserved filenames check
    reserved = {
        "CON", "PRN", "AUX", "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10))
    }
    base = cleaned.split(".")[0].upper()
    if base in reserved:
        cleaned = f"_{cleaned}"
        
    if not cleaned:
        cleaned = "unnamed_track"
        
    return cleaned[:max_length]


def format_duration(ms: Optional[int]) -> str:
    """Format millisecond duration as MM:SS or HH:MM:SS."""
    if not ms or ms <= 0:
        return "00:00"
    seconds = int(ms / 1000)
    m, s = divmod(seconds, 60)
    h, m = divmod(m, 60)
    if h > 0:
        return f"{h:d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def find_ffmpeg(user_specified_path: Optional[str] = None) -> Optional[str]:
    """
    Auto-detect ffmpeg binary location.
    Checks:
    1. User specified path
    2. System PATH
    3. Nickvision Parabolic installation
    4. WinGet / Scoop / Chocolatey standard paths
    5. Local AppData
    """
    if user_specified_path:
        p = Path(user_specified_path)
        if p.is_file() and p.name.lower().startswith("ffmpeg"):
            return str(p.parent)
        elif p.is_dir() and (p / "ffmpeg.exe").exists() or (p / "ffmpeg").exists():
            return str(p)

    # 1. System PATH
    which_ffmpeg = shutil.which("ffmpeg")
    if which_ffmpeg:
        return str(Path(which_ffmpeg).parent)

    # 2. Well-known Windows paths
    candidates = [
        r"C:\Program Files\Nickvision Parabolic\Release",
        r"C:\Program Files\ffmpeg\bin",
        r"C:\ffmpeg\bin",
        os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WinGet\Links"),
        os.path.expandvars(r"%USERPROFILE%\scoop\shims"),
        r"C:\ProgramData\chocolatey\bin",
    ]

    for path in candidates:
        if os.path.exists(path):
            exe = os.path.join(path, "ffmpeg.exe")
            if os.path.exists(exe):
                return path

    return None
