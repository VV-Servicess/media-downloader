#!/usr/bin/env python3
"""A small Tkinter GUI for downloading media from a web address.

Direct media links work with only the Python standard library.
For sites such as YouTube, Vimeo or TikTok, install yt-dlp:

    python -m pip install --upgrade yt-dlp

Then run:

    python media_downloader.py
"""

from __future__ import annotations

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


APP_NAME = "Media Downloader"
FORMAT_VIDEO = "Best video + audio"
FORMAT_AUDIO = "Audio only"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
CHUNK_SIZE = 256 * 1024
FFMPEG_AVAILABLE = shutil.which("ffmpeg") is not None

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


class DownloadCancelled(Exception):
    """Raised when the user stops a download."""


class DownloadError(Exception):
    """A user-facing download error."""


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
    return " • ".join(parts)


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
    message = "That link returned a web page, not a media file."
    if yt_dlp is None:
        message += (
            "\n\nTo download from sites like YouTube, Vimeo or TikTok, "
            "install yt-dlp and restart this app:\n\n"
            "    python -m pip install --upgrade yt-dlp"
        )
    return DownloadError(message)


def _stream_error() -> DownloadError:
    message = "That link is a streaming playlist, not a single media file."
    if yt_dlp is None:
        message += (
            "\n\nInstall yt-dlp to download streaming media and restart this app:\n\n"
            "    python -m pip install --upgrade yt-dlp"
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
    audio_only: bool,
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

    if audio_only:
        output_format = "ba/b"
    elif FFMPEG_AVAILABLE:
        output_format = "bv*+ba/b"
    else:
        output_format = "b"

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
        "socket_timeout": 30,
    }
    if audio_only and FFMPEG_AVAILABLE:
        options["postprocessors"] = [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "192",
            }
        ]
    elif not audio_only and FFMPEG_AVAILABLE:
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
    audio_only: bool,
    cancel_event: threading.Event,
    on_status,
    on_detail,
    on_progress,
) -> str:
    """Try the best available downloader for the supplied URL."""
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
                    url, folder, audio_only, cancel_event,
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
                url, folder, audio_only, cancel_event,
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
                raise _combined_error(
                    "Site downloader", ytdlp_error, "Direct link", direct_error
                ) from ytdlp_error

    return download_direct(url, folder, cancel_event, on_status, on_detail, on_progress)


class MediaDownloaderApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title(APP_NAME)
        self.root.geometry("760x470")
        self.root.minsize(660, 430)

        self._events: queue.Queue[tuple] = queue.Queue()
        self._active = False
        self._closed = False
        self.cancel_event = threading.Event()
        self._default_folder = Path.home() / "Downloads"
        if not self._default_folder.exists():
            self._default_folder = Path.home()

        self.url_var = tk.StringVar()
        self.folder_var = tk.StringVar(value=str(self._default_folder))
        self.format_var = tk.StringVar(value=FORMAT_VIDEO)
        self.status_var = tk.StringVar(value="Ready")
        self.detail_var = tk.StringVar(
            value="Paste a direct media link or a supported video page URL."
        )

        self._configure_styles()
        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(80, self._poll_events)
        self.url_entry.focus_set()

    def _configure_styles(self) -> None:
        self.style = ttk.Style(self.root)
        if "vista" in self.style.theme_names():
            self.style.theme_use("vista")
        elif "clam" in self.style.theme_names():
            self.style.theme_use("clam")

        families = set(tkfont.families(self.root))
        self._font = next(
            (name for name in ("Segoe UI", "Arial", "Helvetica", "DejaVu Sans") if name in families),
            "TkDefaultFont",
        )
        self.style.configure("Title.TLabel", font=(self._font, 20, "bold"))
        self.style.configure("Subtitle.TLabel", font=(self._font, 10), foreground="#5f6368")
        self.style.configure("Muted.TLabel", font=(self._font, 9), foreground="#5f6368")
        self.style.configure("Status.TLabel", font=(self._font, 10, "bold"))
        self.style.configure("Warn.TLabel", font=(self._font, 9), foreground="#9a4f00")
        self.style.configure("Accent.TButton", font=(self._font, 10, "bold"))

    def _build_ui(self) -> None:
        main = ttk.Frame(self.root, padding=(22, 18, 22, 14))
        main.pack(fill="both", expand=True)
        main.columnconfigure(0, weight=1)
        main.rowconfigure(3, weight=1)

        header = ttk.Frame(main)
        header.grid(row=0, column=0, sticky="ew")
        ttk.Label(header, text=APP_NAME, style="Title.TLabel").pack(anchor="w")
        ttk.Label(
            header,
            text="Download a video, audio file or direct media link.",
            style="Subtitle.TLabel",
        ).pack(anchor="w", pady=(2, 0))

        form = ttk.Frame(main)
        form.grid(row=1, column=0, sticky="ew", pady=(18, 0))
        form.columnconfigure(1, weight=1)

        ttk.Label(form, text="Media URL").grid(
            row=0, column=0, sticky="w", padx=(0, 12), pady=(0, 8)
        )
        url_row = ttk.Frame(form)
        url_row.grid(row=0, column=1, sticky="ew", pady=(0, 8))
        url_row.columnconfigure(0, weight=1)
        self.url_entry = ttk.Entry(url_row, textvariable=self.url_var)
        self.url_entry.grid(row=0, column=0, sticky="ew")
        self.url_entry.bind("<Return>", lambda _event: self.start_download())
        self.paste_button = ttk.Button(
            url_row, text="Paste", width=8, command=self.paste_url
        )
        self.paste_button.grid(row=0, column=1, padx=(8, 0))

        ttk.Label(form, text="Save to").grid(
            row=1, column=0, sticky="w", padx=(0, 12), pady=(0, 8)
        )
        folder_row = ttk.Frame(form)
        folder_row.grid(row=1, column=1, sticky="ew", pady=(0, 8))
        folder_row.columnconfigure(0, weight=1)
        self.folder_entry = ttk.Entry(folder_row, textvariable=self.folder_var)
        self.folder_entry.grid(row=0, column=0, sticky="ew")
        self.browse_button = ttk.Button(
            folder_row, text="Browse…", width=10, command=self.choose_folder
        )
        self.browse_button.grid(row=0, column=1, padx=(8, 0))

        ttk.Label(form, text="Format").grid(
            row=2, column=0, sticky="w", padx=(0, 12)
        )
        self.format_combo = ttk.Combobox(
            form,
            textvariable=self.format_var,
            values=(FORMAT_VIDEO, FORMAT_AUDIO),
            state="readonly",
            width=26,
        )
        self.format_combo.grid(row=2, column=1, sticky="w")

        progress_frame = ttk.Frame(main)
        progress_frame.grid(row=2, column=0, sticky="ew", pady=(18, 0))
        progress_frame.columnconfigure(0, weight=1)
        self.progress = ttk.Progressbar(
            progress_frame, mode="determinate", maximum=100, value=0
        )
        self.progress.grid(row=0, column=0, sticky="ew")
        ttk.Label(
            progress_frame, textvariable=self.status_var, style="Status.TLabel"
        ).grid(row=1, column=0, sticky="w", pady=(9, 0))
        ttk.Label(
            progress_frame,
            textvariable=self.detail_var,
            style="Muted.TLabel",
            wraplength=700,
            justify="left",
        ).grid(row=2, column=0, sticky="w", pady=(3, 0))

        button_row = ttk.Frame(main)
        button_row.grid(row=4, column=0, sticky="ew", pady=(16, 0))
        self.open_button = ttk.Button(
            button_row, text="Open Folder", command=self.open_folder
        )
        self.open_button.pack(side="left")
        self.download_button = ttk.Button(
            button_row,
            text="Download",
            command=self.start_download,
            style="Accent.TButton",
        )
        self.download_button.pack(side="right")
        self.cancel_button = ttk.Button(
            button_row,
            text="Cancel",
            command=self.cancel_download,
            state="disabled",
        )
        self.cancel_button.pack(side="right", padx=(0, 8))

        ttk.Separator(main).grid(row=5, column=0, sticky="ew", pady=(18, 10))
        if yt_dlp is None:
            footer_style = "Warn.TLabel"
            footer_text = (
                "yt-dlp not found: direct media links only. For YouTube and "
                "similar sites run:  python -m pip install --upgrade yt-dlp"
            )
        elif FFMPEG_AVAILABLE:
            footer_style = "Muted.TLabel"
            footer_text = "yt-dlp ready  |  FFmpeg ready for best-quality merging"
        else:
            footer_style = "Muted.TLabel"
            footer_text = (
                "yt-dlp ready  |  FFmpeg not found, so the best single-file "
                "video will be downloaded"
            )
        ttk.Label(
            main,
            text=footer_text,
            style=footer_style,
            wraplength=700,
            justify="left",
        ).grid(row=6, column=0, sticky="w")

    def paste_url(self) -> None:
        try:
            text = self.root.clipboard_get()
        except tk.TclError:
            return
        text = text.strip()
        if text:
            self.url_var.set(text.splitlines()[0].strip())
            self.url_entry.icursor("end")
            self.url_entry.focus_set()

    def choose_folder(self) -> None:
        initial = Path(os.path.expanduser(self.folder_var.get().strip() or "~"))
        selected = filedialog.askdirectory(
            parent=self.root,
            title="Choose download folder",
            initialdir=str(initial if initial.exists() else Path.home()),
        )
        if selected:
            self.folder_var.set(selected)

    def open_folder(self) -> None:
        folder = Path(
            os.path.expanduser(self.folder_var.get().strip() or str(self._default_folder))
        )
        if not folder.exists():
            messagebox.showerror(
                APP_NAME, f"The folder does not exist:\n{folder}", parent=self.root
            )
            return
        try:
            open_in_file_manager(folder)
        except OSError as exc:
            messagebox.showerror(APP_NAME, f"Could not open the folder:\n{exc}", parent=self.root)

    def start_download(self) -> None:
        if self._active:
            return
        try:
            url = normalize_url(self.url_var.get())
            folder_text = self.folder_var.get().strip().strip('"') or str(self._default_folder)
            folder = Path(os.path.expanduser(folder_text)).resolve()
            if folder.exists() and not folder.is_dir():
                raise ValueError("The save location is a file, not a folder.")
            folder.mkdir(parents=True, exist_ok=True)
        except (ValueError, OSError) as exc:
            messagebox.showerror(APP_NAME, str(exc), parent=self.root)
            return

        self.url_var.set(url)
        self.folder_var.set(str(folder))
        audio_only = self.format_var.get() == FORMAT_AUDIO
        self.cancel_event = threading.Event()
        self._active = True
        self._set_controls_active(True)
        self.progress.stop()
        self.progress.configure(mode="indeterminate", value=0)
        self.progress.start(12)
        self.status_var.set("Starting download…")
        self.detail_var.set("Connecting to the server…")

        worker = threading.Thread(
            target=self._run_download,
            args=(url, folder, audio_only),
            daemon=True,
        )
        worker.start()

    def _run_download(self, url: str, folder: Path, audio_only: bool) -> None:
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
                audio_only,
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
        self.status_var.set("Cancelling…")
        self.detail_var.set("Waiting for the current network operation to stop.")

    def _poll_events(self) -> None:
        if self._closed:
            return
        try:
            while True:
                kind, payload = self._events.get_nowait()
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

        if outcome == "success":
            self.progress["value"] = 100
            self.status_var.set("Download complete")
            self.detail_var.set(message)
        elif outcome == "cancelled":
            self.progress["value"] = 0
            self.status_var.set("Download cancelled")
            self.detail_var.set(message)
        else:
            self.progress["value"] = 0
            self.status_var.set("Download failed")
            self.detail_var.set(message)
            messagebox.showerror(APP_NAME, message, parent=self.root)

    def _set_controls_active(self, active: bool) -> None:
        entry_state = "disabled" if active else "normal"
        for widget in (self.url_entry, self.paste_button, self.folder_entry, self.browse_button):
            widget.configure(state=entry_state)
        self.format_combo.configure(state="disabled" if active else "readonly")
        self.download_button.configure(state="disabled" if active else "normal")
        self.cancel_button.configure(state="normal" if active else "disabled")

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
        self._closed = True
        self.root.destroy()


def main() -> None:
    root = tk.Tk()
    MediaDownloaderApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()





