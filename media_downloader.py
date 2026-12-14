#!/usr/bin/env python3
"""Media Downloader 2.0 — a polished Tkinter media downloader.

Features:
    * Direct HTTP(S) media downloads using only the standard library.
    * Site downloads through yt-dlp (YouTube, Vimeo, TikTok, and more).
    * Sun Valley light/dark themes, persistent settings, and a full menu bar.
    * FFmpeg-aware best quality downloads and MP3 extraction.

Requirements:
    python -m pip install -r requirements.txt
    python media_downloader.py
"""

from __future__ import annotations

import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, font as tkfont, messagebox, ttk
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlsplit
from urllib.request import Request, urlopen

try:
    import yt_dlp
except ImportError:
    yt_dlp = None

try:
    import sv_ttk
except ImportError:
    sv_ttk = None


APP_NAME = "Media Downloader"
APP_VERSION = "2.0"
APP_DIR = Path(__file__).resolve().parent
APP_ICON_PNG = APP_DIR / "assets" / "icon.png"
APP_ICON_ICO = APP_DIR / "assets" / "icon.ico"
SETTINGS_DIR = Path(os.getenv("APPDATA") or (Path.home() / ".config")) / "MediaDownloader"
SETTINGS_FILE = SETTINGS_DIR / "settings.json"
DEFAULT_FOLDER = Path.home() / "Downloads"
if not DEFAULT_FOLDER.exists():
    DEFAULT_FOLDER = Path.home()

FORMAT_BEST = "Best video + audio"
FORMAT_1080 = "Video up to 1080p"
FORMAT_AUDIO = "Audio only (MP3)"
FORMAT_CHOICES = (FORMAT_BEST, FORMAT_1080, FORMAT_AUDIO)

# Embed-player farms (vidsrc and friends) wrap an obfuscated, token-protected
# player that rotates hosts. There is nothing for a downloader to hold on to,
# so the app explains this instead of failing with a confusing generic error.
EMBED_HOSTS = (
    "vidsrc.to", "vidsrc.sh", "vidsrc.me", "vidsrc.cc", "vidsrc.xyz",
    "vidsrc.net", "vidsrc.in", "vidsrc.pro", "vidsrc.icu", "vidsrc.vip",
    "vidsrc.stream", "vidsrc.wtf", "vidsrc.su", "vidsrc.rip", "vidsrc.pm",
    "2embed.cc", "2embed.to", "2embed.skin", "multiembed.mov", "embed.su",
    "embedder.cc", "embedder.net", "moviesapi.club", "smashystream.com",
    "superembed.stream", "vidlink.pro", "vidfast.pro", "videasy.net",
)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
CHUNK_SIZE = 256 * 1024
ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;]*m")
WINDOWS_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *{f"COM{i}" for i in range(1, 10)},
    *{f"LPT{i}" for i in range(1, 10)},
}
MEDIA_EXTENSIONS = {
    ".mp4", ".m4v", ".mov", ".webm", ".mkv", ".avi", ".wmv", ".flv", ".ts",
    ".mp3", ".m4a", ".aac", ".flac", ".wav", ".ogg", ".oga", ".opus", ".wma",
    ".jpg", ".jpeg", ".png", ".gif", ".webp", ".avif", ".bmp",
}
EXTENSION_BY_CONTENT_TYPE = {
    "video/mp4": ".mp4",
    "video/webm": ".webm",
    "video/quicktime": ".mov",
    "video/x-matroska": ".mkv",
    "video/x-msvideo": ".avi",
    "audio/mpeg": ".mp3",
    "audio/mp4": ".m4a",
    "audio/x-m4a": ".m4a",
    "audio/aac": ".aac",
    "audio/flac": ".flac",
    "audio/x-flac": ".flac",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/ogg": ".ogg",
    "audio/opus": ".opus",
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/gif": ".gif",
    "image/webp": ".webp",
    "application/octet-stream": ".bin",
}
STREAM_CONTENT_TYPES = {
    "application/vnd.apple.mpegurl",
    "application/x-mpegurl",
    "audio/mpegurl",
    "application/dash+xml",
}

PALETTES = {
    "dark": {
        "root_bg": "#1c1c1c",
        "menu_bg": "#181818",
        "menu_hover": "#2b2b2b",
        "menu_border": "#3a3a3a",
        "menu_fg": "#f5f5f5",
        "selection": "#2f60d8",
        "accent": "#57c8ff",
        "title": "#fafafa",
        "subtitle": "#a5a5a5",
        "muted": "#9a9a9a",
        "disabled": "#6b6b6b",
        "divider": "#303030",
        "success": "#6ccb5f",
        "error": "#ff7b72",
        "warning": "#f2cc60",
        "info": "#57c8ff",
    },
    "light": {
        "root_bg": "#fafafa",
        "menu_bg": "#f0f0f0",
        "menu_hover": "#e0e0e0",
        "menu_border": "#c8c8c8",
        "menu_fg": "#1c1c1c",
        "selection": "#2f60d8",
        "accent": "#005fb8",
        "title": "#1c1c1c",
        "subtitle": "#5f6368",
        "muted": "#6b6b6b",
        "disabled": "#a0a0a0",
        "divider": "#e2e2e2",
        "success": "#107c10",
        "error": "#c42b1c",
        "warning": "#9d5d00",
        "info": "#005fb8",
    },
}

STATUS_STYLES = {
    "ready": ("Status.TLabel", "muted"),
    "info": ("Info.TLabel", "info"),
    "success": ("Success.TLabel", "success"),
    "warning": ("Warning.TLabel", "warning"),
    "error": ("Error.TLabel", "error"),
}


class DownloadCancelled(Exception):
    """Raised when the user stops a download."""


class DownloadError(Exception):
    """A user-facing download error."""


def find_ffmpeg_tool(name: str) -> Path | None:
    """Prefer a project-local build, then a current WinGet build, then PATH."""
    local = APP_DIR / "tools" / "ffmpeg" / "bin" / f"{name}.exe"
    if local.is_file():
        return local

    local_appdata = os.getenv("LOCALAPPDATA")
    if local_appdata:
        packages = Path(local_appdata) / "Microsoft" / "WinGet" / "Packages"
        try:
            matches = list(packages.glob(f"Gyan.FFmpeg*/**/bin/{name}.exe"))
            matches = [path for path in matches if path.is_file()]
            if matches:
                return max(matches, key=lambda path: path.stat().st_mtime)
        except OSError:
            pass

    found = shutil.which(name)
    return Path(found) if found else None


def find_js_runtime() -> tuple[str, Path | None]:
    for name in ("deno", "node"):
        found = shutil.which(name)
        if found:
            return name.title(), Path(found)
    return "None", None


FFMPEG_PATH = find_ffmpeg_tool("ffmpeg")
FFPROBE_PATH = find_ffmpeg_tool("ffprobe")
FFMPEG_AVAILABLE = FFMPEG_PATH is not None
JS_RUNTIME_NAME, JS_RUNTIME_PATH = find_js_runtime()
YTDLP_VERSION = (
    getattr(getattr(yt_dlp, "version", None), "__version__", "installed")
    if yt_dlp is not None
    else ""
)


def ffmpeg_label() -> str:
    if FFMPEG_PATH is None:
        return "FFmpeg missing"
    match = re.search(r"ffmpeg-([0-9][^\\/]*?)-full", str(FFMPEG_PATH))
    return f"FFmpeg {match.group(1)}" if match else "FFmpeg ready"


def default_settings() -> dict:
    return {
        "theme": "dark",
        "folder": str(DEFAULT_FOLDER),
        "format": FORMAT_BEST,
        "open_when_done": False,
        "topmost": False,
        "size": "860x620",
    }


def load_settings() -> dict:
    settings = default_settings()
    try:
        raw = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return settings
    if not isinstance(raw, dict):
        return settings

    theme = raw.get("theme")
    if theme in {"dark", "light"}:
        settings["theme"] = theme
    folder = raw.get("folder")
    if isinstance(folder, str) and folder.strip():
        settings["folder"] = folder
    chosen_format = raw.get("format")
    if chosen_format in FORMAT_CHOICES:
        settings["format"] = chosen_format
    for key in ("open_when_done", "topmost"):
        if isinstance(raw.get(key), bool):
            settings[key] = raw[key]
    size = raw.get("size")
    if isinstance(size, str) and re.fullmatch(r"\d{3,4}x\d{3,4}", size):
        settings["size"] = size
    return settings


def save_settings(settings: dict) -> None:
    try:
        SETTINGS_DIR.mkdir(parents=True, exist_ok=True)
        SETTINGS_FILE.write_text(
            json.dumps(settings, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
    except OSError:
        pass


def tool_version(executable: Path | None) -> str:
    if executable is None:
        return "not found"
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        result = subprocess.run(
            [str(executable), "-version"],
            capture_output=True,
            text=True,
            timeout=5,
            creationflags=flags,
        )
        first_line = (result.stdout or result.stderr).splitlines()
        return first_line[0] if first_line else str(executable)
    except (OSError, subprocess.SubprocessError):
        return str(executable)


def clean_error(exc: BaseException) -> str:
    text = ANSI_ESCAPE.sub("", str(exc)).strip()
    text = re.sub(r"^(ERROR:\s*)+", "", text, flags=re.IGNORECASE)
    lines = [line.rstrip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line.strip()) or type(exc).__name__


def format_bytes(value: float | int | None) -> str:
    if value is None:
        return "?"
    number = float(value)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if number < 1024 or unit == "TB":
            return f"{number:.0f} {unit}" if unit == "B" else f"{number:.1f} {unit}"
        number /= 1024
    return f"{number:.1f} TB"


def format_duration(seconds: float | int | None) -> str:
    if seconds is None:
        return "?"
    total = max(0, int(seconds))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def transfer_detail(
    downloaded: int,
    total: int | None,
    speed: float | None = None,
    eta: float | None = None,
) -> str:
    parts: list[str] = []
    if total:
        parts.append(f"{min(downloaded / total, 1.0) * 100:.0f}%")
        parts.append(f"{format_bytes(downloaded)} / {format_bytes(total)}")
    else:
        parts.append(f"{format_bytes(downloaded)} downloaded")
    if speed:
        parts.append(f"{format_bytes(speed)}/s")
    if eta is not None:
        parts.append(f"{format_duration(eta)} left")
    return " · ".join(parts)


def normalize_url(raw_url: str) -> str:
    url = raw_url.strip().strip("<>").strip()
    if not url:
        raise ValueError("Enter a media URL first.")
    if url.startswith("//"):
        url = "https:" + url
    elif "://" not in url:
        url = "https://" + url
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("Only http:// and https:// links are supported.")
    if not parsed.netloc:
        raise ValueError("That does not look like a valid web address.")
    return url


def looks_like_direct_media(url: str) -> bool:
    suffix = Path(urlsplit(url).path).suffix.lower()
    return suffix in MEDIA_EXTENSIONS


def safe_filename(name: str) -> str:
    name = unquote(name).strip().strip('"').strip()
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name)
    name = name.strip(" .") or "download"
    stem, suffix = os.path.splitext(name)
    if stem.upper() in WINDOWS_RESERVED_NAMES:
        stem = "_" + stem
    if len(stem) > 150:
        stem = stem[:150]
    if len(suffix) > 16:
        suffix = suffix[:16]
    return (stem + suffix).strip(" .") or "download"


def unique_path(folder: Path, name: str) -> Path:
    candidate = folder / name
    stem, suffix = os.path.splitext(name)
    counter = 1
    while candidate.exists():
        candidate = folder / f"{stem} ({counter}){suffix}"
        counter += 1
    return candidate


def extension_for_content_type(content_type: str) -> str:
    return EXTENSION_BY_CONTENT_TYPE.get(content_type.lower(), "")


def filename_from_response(response, final_url: str) -> str:
    disposition = response.headers.get("Content-Disposition", "")
    filename = ""
    if disposition:
        match = re.search(r"filename\*\s*=\s*([^;]+)", disposition, re.IGNORECASE)
        if match:
            raw_name = match.group(1).strip().strip('"')
            if "''" in raw_name:
                raw_name = raw_name.split("''", 1)[1]
            filename = unquote(raw_name)
        else:
            match = re.search(r'filename\s*=\s*"([^"]+)"', disposition, re.IGNORECASE)
            if not match:
                match = re.search(r"filename\s*=\s*([^;]+)", disposition, re.IGNORECASE)
            if match:
                filename = match.group(1).strip().strip('"')
    if not filename:
        filename = Path(unquote(urlsplit(final_url).path)).name
    filename = safe_filename(filename or "download")
    if not Path(filename).suffix:
        filename += extension_for_content_type(response.headers.get_content_type())
    return filename


def open_in_file_manager(folder: Path) -> None:
    if sys.platform.startswith("win"):
        os.startfile(str(folder))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(folder)])
    else:
        subprocess.Popen(["xdg-open", str(folder)])


def _web_page_error() -> DownloadError:
    message = (
        "That page is not a media file, and no supported site was detected.\n\n"
        "Try a direct link (.mp4, .webm, .mp3, .m3u8, .mpd) or a page from a "
        "site yt-dlp supports, such as YouTube, Vimeo, Dailymotion or TikTok."
    )
    if yt_dlp is None:
        message += (
            "\n\nFor site downloads, install the requirements and restart "
            "this app:\n\n    python -m pip install -r requirements.txt"
        )
    return DownloadError(message)


def _embed_error() -> DownloadError:
    return DownloadError(
        "This is an embed-player page (vidsrc, 2embed, embed.su and similar).\n\n"
        "These sites do not expose a real media file: the video sits behind an "
        "obfuscated player that uses per-visit tokens, rotating hosts and "
        "anti-bot checks. The app cannot open that chain, and that is not a "
        "bug it can fix.\n\n"
        "What does work:\n"
        "• direct file links (.mp4, .webm, .mkv, .mp3, …)\n"
        "• direct HLS or DASH playlists (.m3u8 / .mpd)\n"
        "• pages yt-dlp supports: YouTube, Vimeo, TikTok, Dailymotion, …\n\n"
        "Films and TV shows on streaming services are DRM-protected; this "
        "app does not bypass DRM."
    )


def is_embed_page(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    return any(host == domain or host.endswith("." + domain) for domain in EMBED_HOSTS)


def _is_unsupported_url_error(exc: BaseException) -> bool:
    return "Unsupported URL" in str(exc) or type(exc).__name__ == "UnsupportedError"


def _stream_error() -> DownloadError:
    message = "That link is a streaming playlist, not a single media file."
    if yt_dlp is None:
        message += (
            "\n\nInstall the requirements to download streaming media:\n\n"
            "    python -m pip install -r requirements.txt"
        )
    return DownloadError(message)


def _validate_direct_content_type(content_type: str, url_path: str) -> None:
    content_type = content_type.lower()
    if content_type in {"text/html", "application/xhtml+xml"}:
        raise _web_page_error()
    if content_type in STREAM_CONTENT_TYPES or url_path.lower().endswith((".m3u8", ".mpd")):
        raise _stream_error()
    if content_type in {"application/json", "application/xml", "text/xml"}:
        raise DownloadError("That link returned data, not a media file.")


def download_direct(
    url: str,
    folder: Path,
    cancel_event: threading.Event,
    on_status,
    on_detail,
    on_progress,
) -> str:
    """Stream a direct HTTP(S) file to disk."""
    on_status("Connecting…")
    on_detail("Opening the direct media link…")
    on_progress(None)

    request = Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "*/*",
            "Accept-Encoding": "identity",
        },
    )
    try:
        with urlopen(request, timeout=30) as response:
            final_url = response.geturl()
            content_type = response.headers.get_content_type()
            _validate_direct_content_type(content_type, urlsplit(final_url).path)

            total_header = response.headers.get("Content-Length")
            total = int(total_header) if total_header and total_header.isdigit() else None
            destination = unique_path(folder, filename_from_response(response, final_url))
            part_path = destination.with_name(destination.name + ".part")

            on_status("Downloading…")
            on_detail(transfer_detail(0, total))
            downloaded = 0
            started_at = time.monotonic()
            last_update = 0.0

            try:
                with part_path.open("wb") as output:
                    while True:
                        if cancel_event.is_set():
                            raise DownloadCancelled("Download cancelled.")
                        chunk = response.read(CHUNK_SIZE)
                        if not chunk:
                            break
                        output.write(chunk)
                        downloaded += len(chunk)
                        now = time.monotonic()
                        if now - last_update >= 0.1:
                            last_update = now
                            elapsed = max(now - started_at, 0.001)
                            speed = downloaded / elapsed
                            eta = (total - downloaded) / speed if total else None
                            on_progress(
                                min(downloaded / total, 1.0) if total else None
                            )
                            on_detail(transfer_detail(downloaded, total, speed, eta))

                if cancel_event.is_set():
                    raise DownloadCancelled("Download cancelled.")
                if total is not None and downloaded < total:
                    raise DownloadError(
                        "The connection closed early "
                        f"({format_bytes(downloaded)} of {format_bytes(total)} received)."
                    )
                if downloaded == 0:
                    raise DownloadError("The server returned an empty file.")
                os.replace(part_path, destination)
            except Exception:
                try:
                    part_path.unlink(missing_ok=True)
                except OSError:
                    pass
                raise

            on_progress(1.0)
            on_status("Download complete.")
            on_detail(f"Saved: {destination}")
            return f"Saved to:\n{destination}"

    except HTTPError as exc:
        raise DownloadError(
            f"The server returned HTTP {exc.code} ({exc.reason})."
        ) from exc
    except URLError as exc:
        raise DownloadError(f"Could not reach the server: {exc.reason}") from exc
    except TimeoutError as exc:
        raise DownloadError("The download timed out.") from exc


class _SilentYtDlpLogger:
    def debug(self, message):
        pass

    def info(self, message):
        pass

    def warning(self, message):
        pass

    def error(self, message):
        pass


def _download_with_ytdlp(
    url: str,
    folder: Path,
    format_choice: str,
    cancel_event: threading.Event,
    on_status,
    on_detail,
    on_progress,
) -> str:
    if yt_dlp is None:
        raise DownloadError("yt-dlp is not installed.")

    last_update = [0.0]
    state = {"started": False}

    def progress_hook(data):
        if cancel_event.is_set():
            raise DownloadCancelled("Download cancelled.")
        status = data.get("status")
        if status == "downloading":
            if not state["started"]:
                state["started"] = True
                on_status("Downloading…")
            downloaded = data.get("downloaded_bytes") or 0
            total = data.get("total_bytes") or data.get("total_bytes_estimate")
            now = time.monotonic()
            fraction = min(downloaded / total, 1.0) if total else None
            on_progress(fraction)
            if now - last_update[0] >= 0.1:
                last_update[0] = now
                on_detail(
                    transfer_detail(
                        downloaded,
                        total,
                        data.get("speed"),
                        data.get("eta"),
                    )
                )
        elif status == "finished":
            on_progress(1.0)
            on_status("Finalizing…")
            on_detail("Checking the downloaded file…")

    def postprocessor_hook(data):
        if cancel_event.is_set():
            raise DownloadCancelled("Download cancelled.")
        if data.get("status") == "started":
            on_status("Processing media…")
            on_detail("Converting or merging the file…")

    if format_choice == FORMAT_AUDIO:
        output_format = "ba/b"
    elif format_choice == FORMAT_1080:
        output_format = (
            "bv*[height<=1080]+ba/b[height<=1080]/b"
            if FFMPEG_AVAILABLE
            else "b[height<=1080]/b"
        )
    else:
        output_format = "bv*+ba/b" if FFMPEG_AVAILABLE else "b"

    options = {
        "format": output_format,
        "outtmpl": {
            "default": os.path.join(
                str(folder), "%(title).150s [%(id)s].%(ext)s"
            )
        },
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "logger": _SilentYtDlpLogger(),
        "progress_hooks": [progress_hook],
        "postprocessor_hooks": [postprocessor_hook],
        "windowsfilenames": True,
        "continuedl": True,
        "retries": 5,
        "fragment_retries": 5,
        "concurrent_fragment_downloads": 4,
        "socket_timeout": 30,
    }
    if FFMPEG_PATH is not None:
        options["ffmpeg_location"] = str(FFMPEG_PATH.parent)
    if format_choice == FORMAT_AUDIO and FFMPEG_AVAILABLE:
        options["postprocessors"] = [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "192",
            }
        ]
    elif format_choice != FORMAT_AUDIO and FFMPEG_AVAILABLE:
        options["merge_output_format"] = "mp4"

    on_status("Preparing download…")
    on_detail("Asking the site for downloadable media…")
    on_progress(None)

    try:
        with yt_dlp.YoutubeDL(options) as downloader:
            info = downloader.extract_info(url, download=True)
    except DownloadCancelled:
        raise
    except Exception as exc:
        if cancel_event.is_set():
            raise DownloadCancelled("Download cancelled.") from exc
        raise

    paths: list[Path] = []
    entries = info.get("entries") if info and info.get("_type") == "playlist" else [info]
    for entry in entries or []:
        if not entry:
            continue
        for downloaded_file in entry.get("requested_downloads") or []:
            filepath = downloaded_file.get("filepath")
            if filepath and Path(filepath).exists():
                paths.append(Path(filepath))
    unique_paths = list(dict.fromkeys(paths))

    if len(unique_paths) == 1:
        return f"Saved to:\n{unique_paths[0]}"
    if unique_paths:
        return f"Saved {len(unique_paths)} files to:\n{folder}"
    return f"Saved to:\n{folder}"


def _combined_error(
    first_label: str,
    first_error: BaseException,
    second_label: str,
    second_error: BaseException,
) -> DownloadError:
    def shorten(text: str) -> str:
        return text if len(text) <= 700 else text[:697] + "..."

    return DownloadError(
        "The download failed.\n\n"
        f"{first_label}:\n{shorten(clean_error(first_error))}\n\n"
        f"{second_label}:\n{shorten(clean_error(second_error))}"
    )


def download_media(
    url: str,
    folder: Path,
    format_choice: str,
    cancel_event: threading.Event,
    on_status,
    on_detail,
    on_progress,
) -> str:
    """Try the best available downloader for the supplied URL."""
    if is_embed_page(url):
        raise _embed_error()

    if looks_like_direct_media(url):
        try:
            return download_direct(
                url, folder, cancel_event, on_status, on_detail, on_progress
            )
        except DownloadCancelled:
            raise
        except Exception as direct_error:
            if yt_dlp is None:
                raise DownloadError(clean_error(direct_error)) from direct_error
            on_status("Trying site downloader…")
            on_detail("The direct download failed; trying yt-dlp.")
            on_progress(None)
            try:
                return _download_with_ytdlp(
                    url, folder, format_choice, cancel_event,
                    on_status, on_detail, on_progress,
                )
            except DownloadCancelled:
                raise
            except Exception as ytdlp_error:
                raise _combined_error(
                    "Direct link", direct_error, "Site downloader", ytdlp_error
                ) from ytdlp_error

    if yt_dlp is not None:
        try:
            return _download_with_ytdlp(
                url, folder, format_choice, cancel_event,
                on_status, on_detail, on_progress,
            )
        except DownloadCancelled:
            raise
        except Exception as ytdlp_error:
            if cancel_event.is_set():
                raise DownloadCancelled("Download cancelled.") from ytdlp_error
            on_status("Trying direct download…")
            on_detail("Checking whether this is a direct file link.")
            on_progress(None)
            try:
                return download_direct(
                    url, folder, cancel_event, on_status, on_detail, on_progress
                )
            except DownloadCancelled:
                raise
            except Exception as direct_error:
                if _is_unsupported_url_error(ytdlp_error):
                    raise _web_page_error() from direct_error
                raise _combined_error(
                    "Site downloader", ytdlp_error, "Direct link", direct_error
                ) from ytdlp_error

    return download_direct(url, folder, cancel_event, on_status, on_detail, on_progress)


class DropdownMenu:
    """A dropdown drawn with Tk widgets so it matches the active theme.

    Native Windows menus always paint themselves in the system colours, which
    looks broken against a dark window, so the app uses this instead.
    """

    def __init__(
        self,
        app: "MediaDownloaderApp",
        button: tk.Menubutton | None = None,
    ) -> None:
        self.app = app
        self.button = button
        self.items: list[dict] = []
        self.window: tk.Toplevel | None = None
        self._windows: list[tk.Toplevel] = []
        self.rows: list[tuple[dict, tk.Frame, list[tk.Widget]]] = []
        self._hovered = -1

    # -- menu definition -------------------------------------------------
    def add_command(self, label: str, command, accelerator: str = "") -> None:
        self.items.append(
            {
                "kind": "command",
                "label": label,
                "command": command,
                "accelerator": accelerator,
            }
        )

    def add_separator(self) -> None:
        self.items.append({"kind": "separator"})

    def add_checkbutton(
        self, label: str, variable: tk.BooleanVar, command=None, accelerator: str = ""
    ) -> None:
        self.items.append(
            {
                "kind": "check",
                "label": label,
                "variable": variable,
                "command": command,
                "accelerator": accelerator,
            }
        )

    def add_radiobutton(
        self,
        label: str,
        variable: tk.StringVar,
        value: str,
        command=None,
        accelerator: str = "",
    ) -> None:
        self.items.append(
            {
                "kind": "radio",
                "label": label,
                "variable": variable,
                "value": value,
                "command": command,
                "accelerator": accelerator,
            }
        )

    @property
    def is_open(self) -> bool:
        return self.window is not None

    # -- showing and hiding ----------------------------------------------
    def toggle(self) -> None:
        if self.is_open:
            self.close()
        elif self.button is not None:
            self.open_from_button()

    def open_from_button(self) -> None:
        if self.button is None:
            return
        self.open_at(
            self.button.winfo_rootx(),
            self.button.winfo_rooty() + self.button.winfo_height() + 1,
        )

    def open_at(self, x: int, y: int) -> None:
        self.app._close_dropdowns(exclude=self)
        self.close()
        palette = self.app._palette
        family = self.app._font

        window = tk.Toplevel(self.app.root)
        self._windows.append(window)
        self.window = window
        window.withdraw()
        window.overrideredirect(True)
        window.transient(self.app.root)
        try:
            window.attributes("-topmost", True)
        except tk.TclError:
            pass

        border = tk.Frame(window, bg=palette["menu_border"], padx=1, pady=1)
        border.pack(fill="both", expand=True)
        body = tk.Frame(border, bg=palette["menu_bg"], padx=5, pady=6)
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1)

        row_index = 0
        for item in self.items:
            if item["kind"] == "separator":
                tk.Frame(body, height=1, bg=palette["divider"]).grid(
                    row=row_index, column=0, sticky="ew", padx=8, pady=4
                )
                row_index += 1
                continue

            row = tk.Frame(body, bg=palette["menu_bg"], cursor="hand2")
            row.grid(row=row_index, column=0, sticky="ew")
            row.columnconfigure(1, weight=1)
            row_index += 1

            mark = ""
            if item["kind"] == "check":
                mark = "✓" if item["variable"].get() else ""
            elif item["kind"] == "radio":
                mark = "●" if item["variable"].get() == item["value"] else ""

            mark_label = tk.Label(
                row,
                text=mark,
                width=2,
                anchor="center",
                bg=palette["menu_bg"],
                fg=palette["accent"],
                font=(family, 10),
                pady=5,
            )
            mark_label.grid(row=0, column=0, sticky="w")

            text_label = tk.Label(
                row,
                text=item["label"],
                anchor="w",
                bg=palette["menu_bg"],
                fg=palette["menu_fg"],
                font=(family, 10),
                pady=5,
                padx=2,
            )
            text_label.grid(row=0, column=1, sticky="ew")

            widgets: list[tk.Widget] = [mark_label, text_label]
            if item.get("accelerator"):
                accel_label = tk.Label(
                    row,
                    text=item["accelerator"],
                    anchor="e",
                    bg=palette["menu_bg"],
                    fg=palette["muted"],
                    font=(family, 9),
                    pady=5,
                    padx=12,
                )
                accel_label.grid(row=0, column=2, sticky="e")
                widgets.append(accel_label)

            highlighted = [row, *widgets]
            self.rows.append((item, row, highlighted))
            for widget in highlighted:
                widget.bind("<Enter>", lambda _event, r=row: self._hover_row(r))
                widget.bind("<Button-1>", lambda _event, it=item: self._activate(it))

        window.update_idletasks()
        width = window.winfo_reqwidth()
        height = window.winfo_reqheight()
        x = max(4, min(x, window.winfo_screenwidth() - width - 4))
        y = max(4, min(y, window.winfo_screenheight() - height - 40))
        window.geometry(f"+{x}+{y}")
        window.deiconify()
        window.lift()
        try:
            window.grab_set()
        except tk.TclError:
            pass
        window.focus_force()
        window.after(30, lambda w=window: self._refocus(w))

        for closer in (window, border, body):
            closer.bind("<Button-1>", lambda _event: self.close())
        window.bind("<Escape>", self._escape)
        window.bind("<Return>", self._keyboard_activate)
        window.bind("<KP_Enter>", self._keyboard_activate)
        window.bind("<Down>", lambda _event: self._keyboard_move(1))
        window.bind("<Up>", lambda _event: self._keyboard_move(-1))

        self.window = window
        if self.button is not None:
            self.button.configure(bg=self.app._palette["menu_hover"])

    def close(self) -> None:
        windows, self._windows = self._windows, []
        self.window = None
        for window in windows:
            try:
                window.grab_release()
            except tk.TclError:
                pass
            try:
                window.destroy()
            except tk.TclError:
                pass
        self.rows.clear()
        self._hovered = -1
        if self.button is not None:
            try:
                self.button.configure(bg=self.app._palette["menu_bg"])
            except tk.TclError:
                pass
        try:
            if not self.app._any_dropdown_open():
                self.app.root.focus_force()
        except tk.TclError:
            pass

    def _refocus(self, window: tk.Toplevel) -> None:
        if self.window is not window:
            return
        try:
            window.focus_force()
        except tk.TclError:
            pass

    # -- interaction -----------------------------------------------------
    def _hover_row(self, row: tk.Frame) -> None:
        palette = self.app._palette
        for index, (_item, candidate, widgets) in enumerate(self.rows):
            target = palette["menu_hover"] if candidate is row else palette["menu_bg"]
            for widget in widgets:
                try:
                    widget.configure(bg=target)
                except tk.TclError:
                    pass
            if candidate is row:
                self._hovered = index

    def _highlight(self, index: int) -> None:
        if not self.rows:
            return
        index %= len(self.rows)
        self._hovered = index
        self._hover_row(self.rows[index][1])

    def _keyboard_move(self, delta: int) -> str:
        if self._hovered < 0:
            self._highlight(0 if delta > 0 else len(self.rows) - 1)
        else:
            self._highlight(self._hovered + delta)
        return "break"

    def _keyboard_activate(self, _event) -> str:
        if 0 <= self._hovered < len(self.rows):
            self._activate(self.rows[self._hovered][0])
        return "break"

    def _escape(self, _event) -> str:
        self.close()
        return "break"

    def _activate(self, item: dict) -> None:
        self.close()
        if item["kind"] == "check":
            item["variable"].set(not bool(item["variable"].get()))
        elif item["kind"] == "radio":
            item["variable"].set(item["value"])
        command = item.get("command")
        if command is not None:
            command()


class MediaDownloaderApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title(APP_NAME)
        self.settings = load_settings()
        self._theme_name = self.settings["theme"]
        if sv_ttk is None:
            self._theme_name = "light"
        self._palette = PALETTES[self._theme_name]

        self._events: queue.Queue[tuple] = queue.Queue()
        self._active = False
        self._closed = False
        self._status_kind = "ready"
        self.cancel_event = threading.Event()
        self._last_folder = Path(self.settings["folder"])
        self._menu_buttons: list[tk.Menubutton] = []
        self._dropdowns: list[DropdownMenu] = []

        self.url_var = tk.StringVar()
        self.folder_var = tk.StringVar(value=self.settings["folder"])
        self.format_var = tk.StringVar(value=self.settings["format"])
        self.dark_var = tk.BooleanVar(value=self._theme_name == "dark")
        self.topmost_var = tk.BooleanVar(value=self.settings["topmost"])
        self.open_when_done_var = tk.BooleanVar(
            value=self.settings["open_when_done"]
        )
        self.status_var = tk.StringVar(value="Ready")
        self.detail_var = tk.StringVar(
            value="Paste a media page URL or a direct file link to begin."
        )

        self._font = self._pick_font()
        self._icon_image = None
        self._load_icon()
        if sv_ttk is not None:
            sv_ttk.set_theme(self._theme_name)
        self._apply_window_geometry()
        self._configure_styles()
        self._build_menu_bar()
        self._build_ui()
        self._build_url_context_menu()
        self._bind_shortcuts()
        self._set_status("Ready", "ready")
        self.root.attributes("-topmost", self.topmost_var.get())
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(80, self._poll_events)
        self.root.after(150, self._update_titlebar)
        self.url_entry.focus_set()

        if sv_ttk is None:
            self.detail_var.set(
                "Dark mode needs sv-ttk. Install dependencies from requirements.txt."
            )

    def _pick_font(self) -> str:
        families = set(tkfont.families(self.root))
        fallback = tkfont.nametofont("TkDefaultFont").actual("family")
        return next(
            (
                name
                for name in ("Segoe UI Variable", "Segoe UI", "Arial", "Helvetica", "DejaVu Sans")
                if name in families
            ),
            fallback,
        )

    def _load_icon(self) -> None:
        if APP_ICON_ICO.is_file() and sys.platform.startswith("win"):
            try:
                self.root.iconbitmap(default=str(APP_ICON_ICO))
            except tk.TclError:
                pass
        if APP_ICON_PNG.is_file():
            try:
                self._icon_image = tk.PhotoImage(file=str(APP_ICON_PNG))
                self.root.iconphoto(True, self._icon_image)
            except tk.TclError:
                self._icon_image = None

    def _apply_window_geometry(self) -> None:
        width, height = 860, 620
        match = re.fullmatch(r"(\d{3,4})x(\d{3,4})", self.settings["size"])
        if match:
            width, height = int(match.group(1)), int(match.group(2))
        screen_width = self.root.winfo_screenwidth()
        screen_height = self.root.winfo_screenheight()
        width = max(760, min(width, screen_width - 80))
        height = max(560, min(height, screen_height - 80))
        x = max(0, (screen_width - width) // 2)
        y = max(0, (screen_height - height) // 2)
        self.root.minsize(760, 560)
        self.root.geometry(f"{width}x{height}+{x}+{y}")

    def _configure_styles(self) -> None:
        p = self._palette
        f = self._font
        self.style = ttk.Style(self.root)
        self.root.configure(bg=p["root_bg"])

        self.style.configure("App.TFrame", background=p["root_bg"])
        self.style.configure("TFrame", background=p["root_bg"])
        self.style.configure("TLabel", font=(f, 10))
        self.style.configure("TButton", font=(f, 10), padding=(12, 5))
        self.style.configure("Accent.TButton", font=(f, 10, "bold"), padding=(18, 7))
        self.style.configure("TEntry", font=(f, 10))
        self.style.configure("TCombobox", font=(f, 10))
        self.style.configure("TCheckbutton", font=(f, 10))
        self.style.configure("Switch.TCheckbutton", font=(f, 9))

        self.style.configure(
            "Title.TLabel", font=(f, 22, "bold"), foreground=p["title"]
        )
        self.style.configure(
            "Subtitle.TLabel", font=(f, 10), foreground=p["subtitle"]
        )
        self.style.configure(
            "Section.TLabel", font=(f, 9, "bold"), foreground=p["muted"]
        )
        self.style.configure("Muted.TLabel", font=(f, 9), foreground=p["muted"])
        self.style.configure(
            "Detail.TLabel", font=(f, 9), foreground=p["subtitle"]
        )
        self.style.configure(
            "Status.TLabel", font=(f, 10, "bold"), foreground=p["muted"]
        )
        self.style.configure(
            "Info.TLabel", font=(f, 10, "bold"), foreground=p["info"]
        )
        self.style.configure(
            "Success.TLabel", font=(f, 10, "bold"), foreground=p["success"]
        )
        self.style.configure(
            "Warning.TLabel", font=(f, 10, "bold"), foreground=p["warning"]
        )
        self.style.configure(
            "Error.TLabel", font=(f, 10, "bold"), foreground=p["error"]
        )
        self.style.configure("Dep.TLabel", font=(f, 9), foreground=p["muted"])
        self.style.configure("DepOk.TLabel", font=(f, 9), foreground=p["success"])
        self.style.configure("DepWarn.TLabel", font=(f, 9), foreground=p["warning"])
        self.style.configure("TSeparator", background=p["divider"])

    def _style_menus(self) -> None:
        if not hasattr(self, "menu_bar"):
            return
        p = self._palette
        self.menu_host.configure(bg=p["menu_bg"])
        self.menu_bar.configure(bg=p["menu_bg"])
        self.menu_divider.configure(bg=p["divider"])
        self.version_label.configure(bg=p["menu_bg"], fg=p["muted"])
        for button in self._menu_buttons:
            button.configure(
                bg=p["menu_bg"],
                fg=p["menu_fg"],
                activebackground=p["menu_hover"],
                activeforeground=p["menu_fg"],
            )
        self._close_dropdowns()

    def _close_dropdowns(self, exclude: "DropdownMenu | None" = None) -> None:
        for dropdown in self._dropdowns:
            if dropdown is not exclude:
                dropdown.close()

    def _any_dropdown_open(self) -> bool:
        return any(dropdown.is_open for dropdown in self._dropdowns)

    def _update_titlebar(self) -> None:
        self._apply_dark_titlebar()
        for delay in (250, 700, 1600, 3200):
            try:
                self.root.after(delay, self._apply_dark_titlebar)
            except tk.TclError:
                return

    def _apply_dark_titlebar(self) -> None:
        if sys.platform != "win32":
            return
        try:
            import ctypes

            self.root.update_idletasks()
            frame = self.root.wm_frame()
            candidates = []
            if frame:
                candidates.append(int(frame, 16))
            candidates.append(ctypes.windll.user32.GetParent(self.root.winfo_id()))
            candidates.append(self.root.winfo_id())

            value = ctypes.c_int(1 if self._theme_name == "dark" else 0)
            for hwnd in candidates:
                if not hwnd:
                    continue
                name = ctypes.create_unicode_buffer(64)
                ctypes.windll.user32.GetClassNameW(hwnd, name, 64)
                if "Toplevel" not in name.value:
                    continue
                for attribute in (20, 19):
                    result = ctypes.windll.dwmapi.DwmSetWindowAttribute(
                        hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value)
                    )
                    if result == 0:
                        return
        except Exception:
            pass

    def _toggle_theme(self) -> None:
        if sv_ttk is None:
            self.dark_var.set(False)
            self._set_status("Dark mode requires sv-ttk", "warning")
            return
        theme = "dark" if self.dark_var.get() else "light"
        if theme == self._theme_name:
            return
        self._theme_name = theme
        self._palette = PALETTES[theme]
        sv_ttk.set_theme(theme)
        self._configure_styles()
        self._style_menus()
        self._update_titlebar()
        self._save_settings()

    def _set_status(self, text: str, kind: str = "info") -> None:
        self._status_kind = kind
        self.status_var.set(text)
        style_name = STATUS_STYLES.get(kind, STATUS_STYLES["info"])[0]
        if hasattr(self, "status_label"):
            self.status_label.configure(style=style_name)

    def _save_settings(self) -> None:
        try:
            if self.root.state() == "normal":
                width = max(760, self.root.winfo_width())
                height = max(560, self.root.winfo_height())
                self.settings["size"] = f"{width}x{height}"
        except tk.TclError:
            pass
        chosen_format = self.format_var.get()
        self.settings.update(
            {
                "theme": self._theme_name,
                "folder": self.folder_var.get().strip() or str(DEFAULT_FOLDER),
                "format": chosen_format if chosen_format in FORMAT_CHOICES else FORMAT_BEST,
                "open_when_done": bool(self.open_when_done_var.get()),
                "topmost": bool(self.topmost_var.get()),
            }
        )
        save_settings(self.settings)

    def _create_menu(self, title: str) -> DropdownMenu:
        p = self._palette
        button = tk.Menubutton(
            self.menu_bar,
            text=title,
            font=(self._font, 10),
            bd=0,
            relief="flat",
            padx=10,
            pady=6,
            highlightthickness=0,
            underline=0,
            cursor="hand2",
            bg=p["menu_bg"],
            fg=p["menu_fg"],
            activebackground=p["menu_hover"],
            activeforeground=p["menu_fg"],
        )
        button.pack(side="left", padx=(2, 0))
        dropdown = DropdownMenu(self, button)
        button.bind(
            "<Button-1>",
            lambda _event, d=dropdown: (d.toggle(), "break")[1],
        )
        button.bind(
            "<Enter>", lambda _event, d=dropdown: self._menu_hover_enter(d)
        )
        button.bind(
            "<Leave>", lambda _event, d=dropdown: self._menu_hover_leave(d)
        )
        self._menu_buttons.append(button)
        self._dropdowns.append(dropdown)
        return dropdown

    def _menu_hover_enter(self, dropdown: DropdownMenu) -> None:
        if dropdown.button is None:
            return
        dropdown.button.configure(bg=self._palette["menu_hover"])
        if not dropdown.is_open and any(
            other.is_open for other in self._dropdowns if other.button is not None
        ):
            dropdown.open_from_button()

    def _menu_hover_leave(self, dropdown: DropdownMenu) -> None:
        if dropdown.button is None or dropdown.is_open:
            return
        dropdown.button.configure(bg=self._palette["menu_bg"])

    def _build_menu_bar(self) -> None:
        self.menu_host = tk.Frame(self.root, bg=self._palette["menu_bg"])
        self.menu_host.pack(side="top", fill="x")
        self.menu_bar = tk.Frame(self.menu_host, bg=self._palette["menu_bg"])
        self.menu_bar.pack(fill="x")
        self.menu_divider = tk.Frame(
            self.menu_host, height=1, bg=self._palette["divider"]
        )
        self.menu_divider.pack(fill="x")
        self.version_label = tk.Label(
            self.menu_bar,
            text=f"v{APP_VERSION}",
            font=(self._font, 9),
            bg=self._palette["menu_bg"],
            fg=self._palette["muted"],
        )
        self.version_label.pack(side="right", padx=(8, 14))

        file_menu = self._create_menu("File")
        file_menu.add_command(
            label="Choose Download Folder…",
            accelerator="Ctrl+O",
            command=self.choose_folder,
        )
        file_menu.add_command(
            label="Open Download Folder",
            accelerator="Ctrl+Shift+O",
            command=self.open_folder,
        )
        file_menu.add_command(label="Open App Folder", command=self.open_app_folder)
        file_menu.add_separator()
        file_menu.add_command(
            label="Exit", accelerator="Ctrl+Q", command=self._on_close
        )

        edit_menu = self._create_menu("Edit")
        edit_menu.add_command(
            label="Paste URL", accelerator="Ctrl+Shift+V", command=self.paste_url
        )
        edit_menu.add_command(label="Clear URL", command=self.clear_url)
        edit_menu.add_separator()
        edit_menu.add_command(
            label="Focus URL", accelerator="Ctrl+L", command=self.focus_url
        )
        edit_menu.add_command(label="Select All", command=self.select_url)

        download_menu = self._create_menu("Download")
        download_menu.add_command(
            label="Start Download",
            accelerator="Ctrl+Enter",
            command=self.start_download,
        )
        download_menu.add_command(
            label="Cancel Download", accelerator="Esc", command=self.cancel_download
        )
        download_menu.add_separator()
        for option in FORMAT_CHOICES:
            download_menu.add_radiobutton(
                label=option, variable=self.format_var, value=option
            )
        download_menu.add_separator()
        download_menu.add_checkbutton(
            label="Open Folder When Finished",
            variable=self.open_when_done_var,
            command=self._save_settings,
        )

        view_menu = self._create_menu("View")
        view_menu.add_checkbutton(
            label="Dark Mode",
            accelerator="Ctrl+D",
            variable=self.dark_var,
            command=self._toggle_theme,
        )
        view_menu.add_checkbutton(
            label="Always on Top",
            variable=self.topmost_var,
            command=self._toggle_topmost,
        )
        view_menu.add_separator()
        view_menu.add_command(
            label="Reset Window Size", command=self.reset_window_size
        )

        help_menu = self._create_menu("Help")
        help_menu.add_command(
            label="Dependencies & Diagnostics", command=self.show_diagnostics
        )
        help_menu.add_command(label="About Media Downloader", command=self.show_about)
        self._style_menus()

    def _build_url_context_menu(self) -> None:
        self.url_menu = DropdownMenu(self)
        self.url_menu.add_command(label="Cut", command=self.cut_url, accelerator="Ctrl+X")
        self.url_menu.add_command(label="Copy", command=self.copy_url, accelerator="Ctrl+C")
        self.url_menu.add_command(label="Paste", command=self.paste_into_url, accelerator="Ctrl+V")
        self.url_menu.add_separator()
        self.url_menu.add_command(label="Select All", command=self.select_url, accelerator="Ctrl+A")
        self.url_menu.add_command(label="Clear URL", command=self.clear_url)
        self._dropdowns.append(self.url_menu)
        self.url_entry.bind("<Button-3>", self._show_url_menu)

    def _show_url_menu(self, event) -> str:
        if self._active:
            return "break"
        self.url_entry.focus_set()
        self.url_menu.open_at(event.x_root, event.y_root)
        return "break"

    def _bind_shortcuts(self) -> None:
        self.root.bind("<Control-Return>", self._shortcut_start)
        self.root.bind("<Escape>", self._shortcut_cancel)
        self.root.bind("<Control-d>", self._shortcut_theme)
        self.root.bind("<Control-l>", self._shortcut_focus_url)
        self.root.bind("<Control-o>", self._shortcut_choose_folder)
        self.root.bind("<Control-O>", self._shortcut_open_folder)
        self.root.bind("<Control-Shift-V>", self._shortcut_paste)
        self.root.bind("<Control-Shift-v>", self._shortcut_paste)
        self.root.bind("<Control-q>", self._shortcut_quit)
        self.root.bind("<Alt-KeyPress>", self._shortcut_alt)
        self.root.bind("<Configure>", self._on_root_configure)
        self.url_entry.bind("<Return>", lambda _event: self.start_download())
        self.url_entry.bind("<Control-a>", self._select_all_event)

    def _shortcut_alt(self, event):
        key = (event.keysym or "").lower()
        if len(key) != 1 or not key.isalpha():
            return None
        for button, dropdown in zip(self._menu_buttons, self._dropdowns):
            label = str(button.cget("text"))
            if label and label[0].lower() == key:
                dropdown.toggle()
                return "break"
        return None

    def _on_root_configure(self, event) -> None:
        if event.widget is self.root and self._any_dropdown_open():
            self._close_dropdowns()

    def _build_ui(self) -> None:
        content = ttk.Frame(
            self.root, padding=(26, 18, 26, 16), style="App.TFrame"
        )
        content.pack(fill="both", expand=True)
        content.columnconfigure(0, weight=1)
        content.rowconfigure(4, weight=1)
        self.content = content

        header = ttk.Frame(content, style="App.TFrame")
        header.grid(row=0, column=0, sticky="ew")
        header.columnconfigure(0, weight=1)
        ttk.Label(
            header, text=APP_NAME, style="Title.TLabel"
        ).grid(row=0, column=0, sticky="w")
        ttk.Label(
            header,
            text="Download video, audio and direct media links in one clean place.",
            style="Subtitle.TLabel",
        ).grid(row=1, column=0, sticky="w", pady=(2, 0))
        self.theme_switch = ttk.Checkbutton(
            header,
            text="Dark mode",
            style="Switch.TCheckbutton",
            variable=self.dark_var,
            command=self._toggle_theme,
        )
        self.theme_switch.grid(row=0, column=1, rowspan=2, sticky="e", padx=(16, 0))

        ttk.Label(content, text="SOURCE", style="Section.TLabel").grid(
            row=1, column=0, sticky="w", pady=(20, 8)
        )
        form = ttk.Frame(content, style="App.TFrame")
        form.grid(row=2, column=0, sticky="ew")
        form.columnconfigure(1, weight=1)

        ttk.Label(form, text="Media URL").grid(
            row=0, column=0, sticky="w", padx=(0, 16), pady=(0, 7)
        )
        url_row = ttk.Frame(form, style="App.TFrame")
        url_row.grid(row=0, column=1, sticky="ew", pady=(0, 7))
        url_row.columnconfigure(0, weight=1)
        self.url_entry = ttk.Entry(url_row, textvariable=self.url_var)
        self.url_entry.grid(row=0, column=0, sticky="ew")
        self.paste_button = ttk.Button(
            url_row, text="Paste", width=8, command=self.paste_url
        )
        self.paste_button.grid(row=0, column=1, padx=(8, 0))

        ttk.Label(form, text="Save to").grid(
            row=1, column=0, sticky="w", padx=(0, 16), pady=(0, 7)
        )
        folder_row = ttk.Frame(form, style="App.TFrame")
        folder_row.grid(row=1, column=1, sticky="ew", pady=(0, 7))
        folder_row.columnconfigure(0, weight=1)
        self.folder_entry = ttk.Entry(folder_row, textvariable=self.folder_var)
        self.folder_entry.grid(row=0, column=0, sticky="ew")
        self.browse_button = ttk.Button(
            folder_row, text="Browse…", width=10, command=self.choose_folder
        )
        self.browse_button.grid(row=0, column=1, padx=(8, 0))

        ttk.Label(form, text="Format").grid(
            row=2, column=0, sticky="w", padx=(0, 16)
        )
        format_row = ttk.Frame(form, style="App.TFrame")
        format_row.grid(row=2, column=1, sticky="ew")
        self.format_combo = ttk.Combobox(
            format_row,
            textvariable=self.format_var,
            values=FORMAT_CHOICES,
            state="readonly",
            width=26,
        )
        self.format_combo.pack(side="left")
        self.open_when_done_check = ttk.Checkbutton(
            format_row,
            text="Open folder when finished",
            variable=self.open_when_done_var,
            command=self._save_settings,
        )
        self.open_when_done_check.pack(side="right")

        progress_section = ttk.Frame(content, style="App.TFrame")
        progress_section.grid(row=3, column=0, sticky="ew", pady=(22, 0))
        progress_section.columnconfigure(0, weight=1)
        ttk.Label(
            progress_section, text="PROGRESS", style="Section.TLabel"
        ).grid(row=0, column=0, sticky="w")
        self.progress = ttk.Progressbar(
            progress_section, mode="determinate", maximum=100, value=0
        )
        self.progress.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        self.status_label = ttk.Label(
            progress_section, textvariable=self.status_var, style="Status.TLabel"
        )
        self.status_label.grid(row=2, column=0, sticky="w", pady=(9, 0))
        self.detail_label = ttk.Label(
            progress_section,
            textvariable=self.detail_var,
            style="Detail.TLabel",
            wraplength=760,
            justify="left",
        )
        self.detail_label.grid(row=3, column=0, sticky="w", pady=(3, 0))

        button_row = ttk.Frame(content, style="App.TFrame")
        button_row.grid(row=5, column=0, sticky="ew", pady=(16, 0))
        self.open_button = ttk.Button(
            button_row, text="Open Folder", command=self.open_folder
        )
        self.open_button.pack(side="left")
        self.download_button = ttk.Button(
            button_row,
            text="Download",
            command=self.start_download,
            style="Accent.TButton",
            width=15,
        )
        self.download_button.pack(side="right")
        self.cancel_button = ttk.Button(
            button_row,
            text="Cancel",
            width=10,
            command=self.cancel_download,
            state="disabled",
        )
        self.cancel_button.pack(side="right", padx=(0, 8))

        ttk.Separator(content).grid(row=6, column=0, sticky="ew", pady=(18, 9))
        footer = ttk.Frame(content, style="App.TFrame")
        footer.grid(row=7, column=0, sticky="ew")
        footer.columnconfigure(0, weight=1)
        dependencies = ttk.Frame(footer, style="App.TFrame")
        dependencies.grid(row=0, column=0, sticky="w")
        self._build_dependency_labels(dependencies)
        ttk.Label(
            footer,
            text="Direct files save in their original format.",
            style="Muted.TLabel",
        ).grid(row=0, column=1, sticky="e", padx=(12, 0))

        content.bind("<Configure>", self._on_content_resize)

    def _build_dependency_labels(self, parent: ttk.Frame) -> None:
        items: list[tuple[str, str]] = []
        if yt_dlp is not None:
            items.append((f"● yt-dlp {YTDLP_VERSION}", "DepOk.TLabel"))
        else:
            items.append(("● yt-dlp missing", "DepWarn.TLabel"))
        items.append(
            (f"● {ffmpeg_label()}", "DepOk.TLabel" if FFMPEG_AVAILABLE else "DepWarn.TLabel")
        )
        if JS_RUNTIME_NAME != "None":
            items.append((f"● {JS_RUNTIME_NAME} JS runtime", "DepOk.TLabel"))
        else:
            items.append(("● No JS runtime", "DepWarn.TLabel"))

        for index, (text, style) in enumerate(items):
            label = ttk.Label(parent, text=text, style=style, cursor="hand2")
            label.grid(row=0, column=index, sticky="w", padx=(0, 16))
            label.bind("<Button-1>", lambda _event: self.show_diagnostics())

    def _on_content_resize(self, event) -> None:
        if hasattr(self, "detail_label"):
            self.detail_label.configure(wraplength=max(320, event.width - 8))

    def paste_url(self) -> None:
        if self._active:
            return
        try:
            text = self.root.clipboard_get().strip()
        except tk.TclError:
            return
        if text:
            self.url_var.set(text.splitlines()[0].strip())
            self.focus_url()

    def clear_url(self) -> None:
        if self._active:
            return
        self.url_var.set("")
        self.url_entry.focus_set()

    def focus_url(self) -> None:
        self.url_entry.focus_set()
        self.url_entry.icursor("end")

    def select_url(self) -> None:
        self.url_entry.focus_set()
        self.url_entry.selection_range(0, "end")
        self.url_entry.icursor("end")

    def _select_all_event(self, _event):
        self.select_url()
        return "break"

    def cut_url(self) -> None:
        if not self._active:
            self.url_entry.event_generate("<<Cut>>")

    def copy_url(self) -> None:
        self.url_entry.event_generate("<<Copy>>")

    def paste_into_url(self) -> None:
        if not self._active:
            self.url_entry.event_generate("<<Paste>>")

    def choose_folder(self) -> None:
        if self._active:
            return
        current = Path(os.path.expanduser(self.folder_var.get().strip() or "~"))
        selected = filedialog.askdirectory(
            parent=self.root,
            title="Choose download folder",
            initialdir=str(current if current.exists() else Path.home()),
        )
        if selected:
            self.folder_var.set(selected)
            self._save_settings()

    def open_folder(self) -> None:
        folder = Path(
            os.path.expanduser(
                self.folder_var.get().strip() or str(DEFAULT_FOLDER)
            )
        )
        if not folder.exists():
            create = messagebox.askyesno(
                APP_NAME,
                f"The folder does not exist:\n{folder}\n\nCreate it now?",
                parent=self.root,
            )
            if not create:
                return
            try:
                folder.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                messagebox.showerror(
                    APP_NAME, f"Could not create the folder:\n{exc}", parent=self.root
                )
                return
        try:
            open_in_file_manager(folder)
        except OSError as exc:
            messagebox.showerror(
                APP_NAME, f"Could not open the folder:\n{exc}", parent=self.root
            )

    def open_app_folder(self) -> None:
        try:
            open_in_file_manager(APP_DIR)
        except OSError as exc:
            messagebox.showerror(
                APP_NAME, f"Could not open the app folder:\n{exc}", parent=self.root
            )

    def reset_window_size(self) -> None:
        self.settings["size"] = "860x620"
        self._apply_window_geometry()
        self._save_settings()

    def _toggle_topmost(self) -> None:
        self.root.attributes("-topmost", self.topmost_var.get())
        self._save_settings()

    def show_diagnostics(self) -> None:
        ytdlp_text = (
            f"{YTDLP_VERSION} (installed)"
            if yt_dlp is not None
            else "not installed — run: python -m pip install -r requirements.txt"
        )
        runtime_text = (
            f"{JS_RUNTIME_NAME} — {JS_RUNTIME_PATH}"
            if JS_RUNTIME_PATH is not None
            else "not found (some sites may require Deno)"
        )
        details = "\n".join(
            [
                f"{APP_NAME} {APP_VERSION}",
                "",
                f"Python: {sys.version.split()[0]}",
                f"Tk: {tk.TkVersion}",
                f"yt-dlp: {ytdlp_text}",
                f"FFmpeg: {tool_version(FFMPEG_PATH)}",
                f"FFprobe: {tool_version(FFPROBE_PATH)}",
                f"JS runtime: {runtime_text}",
                f"Theme: {self._theme_name.title()}",
                "",
                f"Settings file:\n{SETTINGS_FILE}",
            ]
        )
        messagebox.showinfo("Dependencies & Diagnostics", details, parent=self.root)

    def show_about(self) -> None:
        messagebox.showinfo(
            f"About {APP_NAME}",
            f"{APP_NAME} {APP_VERSION}\n\n"
            "A clean desktop downloader for video, audio and direct media links.\n\n"
            "Interface: Tkinter + Sun Valley theme (sv-ttk)\n"
            "Download engine: yt-dlp and Python urllib\n\n"
            "Please respect the rights of content owners and each site's terms.",
            parent=self.root,
        )

    def start_download(self) -> None:
        if self._active:
            return
        try:
            url = normalize_url(self.url_var.get())
            folder_text = (
                self.folder_var.get().strip().strip('"') or str(DEFAULT_FOLDER)
            )
            folder = Path(os.path.expanduser(folder_text)).resolve()
            if folder.exists() and not folder.is_dir():
                raise ValueError("The save location is a file, not a folder.")
            folder.mkdir(parents=True, exist_ok=True)
        except (ValueError, OSError) as exc:
            messagebox.showerror(APP_NAME, str(exc), parent=self.root)
            return

        chosen_format = self.format_var.get()
        if chosen_format not in FORMAT_CHOICES:
            chosen_format = FORMAT_BEST
            self.format_var.set(chosen_format)

        self.url_var.set(url)
        self.folder_var.set(str(folder))
        self.cancel_event = threading.Event()
        self._active = True
        self._set_controls_active(True)
        self.progress.stop()
        self.progress.configure(mode="indeterminate", value=0)
        self.progress.start(12)
        self._set_status("Starting download…", "info")
        self.detail_var.set("Connecting to the server…")
        self.root.title(f"{APP_NAME} — Downloading")
        self._save_settings()

        worker = threading.Thread(
            target=self._run_download,
            args=(url, folder, chosen_format),
            daemon=True,
        )
        worker.start()

    def _run_download(self, url: str, folder: Path, format_choice: str) -> None:
        def on_status(text: str) -> None:
            self._events.put(("status", text))

        def on_detail(text: str) -> None:
            self._events.put(("detail", text))

        def on_progress(fraction: float | None) -> None:
            self._events.put(("progress", fraction))

        try:
            message = download_media(
                url,
                folder,
                format_choice,
                self.cancel_event,
                on_status,
                on_detail,
                on_progress,
            )
        except DownloadCancelled:
            self._events.put(("done", ("cancelled", "The download was cancelled.")))
        except Exception as exc:
            self._events.put(("done", ("error", clean_error(exc))))
        else:
            self._events.put(("done", ("success", message)))

    def cancel_download(self) -> None:
        if not self._active:
            return
        self.cancel_event.set()
        self.cancel_button.configure(state="disabled")
        self._set_status("Cancelling…", "warning")
        self.detail_var.set("Waiting for the current network operation to stop.")

    def _poll_events(self) -> None:
        if self._closed:
            return
        try:
            while True:
                kind, payload = self._events.get_nowait()
                if (
                    self.cancel_event.is_set()
                    and self._active
                    and kind in {"status", "detail", "progress"}
                ):
                    continue
                if kind == "progress":
                    self._set_progress(payload)
                elif kind == "status":
                    self.status_var.set(str(payload))
                elif kind == "detail":
                    self.detail_var.set(str(payload))
                elif kind == "done":
                    outcome, message = payload
                    self._finish(str(outcome), str(message))
        except queue.Empty:
            pass
        try:
            self.root.after(80, self._poll_events)
        except tk.TclError:
            pass

    def _set_progress(self, fraction: float | None) -> None:
        if fraction is None:
            if str(self.progress.cget("mode")) != "indeterminate":
                self.progress.stop()
                self.progress.configure(mode="indeterminate")
                self.progress.start(12)
            return
        if str(self.progress.cget("mode")) != "determinate":
            self.progress.stop()
            self.progress.configure(mode="determinate")
        self.progress["value"] = max(0.0, min(100.0, fraction * 100.0))

    def _finish(self, outcome: str, message: str) -> None:
        self._active = False
        self._set_controls_active(False)
        self.progress.stop()
        self.progress.configure(mode="determinate")
        self.root.title(APP_NAME)

        if outcome == "success":
            self.progress["value"] = 100
            self._set_status("Download complete", "success")
            self.detail_var.set(message)
            self._save_settings()
            if self.open_when_done_var.get():
                self.root.after(250, self.open_folder)
        elif outcome == "cancelled":
            self.progress["value"] = 0
            self._set_status("Download cancelled", "warning")
            self.detail_var.set(message)
            self._save_settings()
        else:
            self.progress["value"] = 0
            self._set_status("Download failed", "error")
            self.detail_var.set(message)
            self._save_settings()
            messagebox.showerror(APP_NAME, message, parent=self.root)

    def _set_controls_active(self, active: bool) -> None:
        entry_state = "disabled" if active else "normal"
        for widget in (
            self.url_entry,
            self.paste_button,
            self.folder_entry,
            self.browse_button,
            self.open_when_done_check,
        ):
            widget.configure(state=entry_state)
        self.format_combo.configure(state="disabled" if active else "readonly")
        self.download_button.configure(state="disabled" if active else "normal")
        self.cancel_button.configure(state="normal" if active else "disabled")

    def _shortcut_start(self, _event):
        self.start_download()
        return "break"

    def _shortcut_cancel(self, _event):
        if self._any_dropdown_open():
            self._close_dropdowns()
            return "break"
        if self._active:
            self.cancel_download()
            return "break"
        return None

    def _shortcut_theme(self, _event):
        self.dark_var.set(not self.dark_var.get())
        self._toggle_theme()
        return "break"

    def _shortcut_focus_url(self, _event):
        self.focus_url()
        return "break"

    def _shortcut_choose_folder(self, _event):
        self.choose_folder()
        return "break"

    def _shortcut_open_folder(self, _event):
        self.open_folder()
        return "break"

    def _shortcut_paste(self, _event):
        self.paste_url()
        return "break"

    def _shortcut_quit(self, _event):
        self._on_close()
        return "break"

    def _on_close(self) -> None:
        if self._active:
            should_quit = messagebox.askyesno(
                APP_NAME,
                "A download is in progress. Cancel it and quit?",
                parent=self.root,
            )
            if not should_quit:
                return
            self.cancel_event.set()
        self._close_dropdowns()
        self._save_settings()
        self._closed = True
        self.root.destroy()


def main() -> None:
    root = tk.Tk()
    MediaDownloaderApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()






