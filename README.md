# Media Downloader

[![CI](https://github.com/VV-Servicess/media-downloader/actions/workflows/ci.yml/badge.svg)](https://github.com/VV-Servicess/media-downloader/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.10%2B-3776ab)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

A polished Windows desktop downloader for video, audio and direct media links.
Tkinter shell, Sun Valley (Windows 11) theming, yt-dlp engine, FFmpeg-aware.

| Dark | Light |
| --- | --- |
| ![Dark mode](docs/dark.png) | ![Light mode](docs/light.png) |

## Features

- **Light and dark mode** with a custom-drawn menu bar that follows the theme
- **Three download modes** — best video + audio, up to 1080p, or MP3 audio
- **Direct links** stream through the Python standard library, with safe
  `.part` files and automatic unique filenames
- **Site downloads** through yt-dlp for YouTube, Vimeo, TikTok and hundreds more
- **FFmpeg aware** — finds a current WinGet build automatically, merges video
  with audio, and extracts MP3 at 192 kbps
- **Remembers everything** — theme, folder, format and window size are saved
- **Keyboard friendly** — Alt+letter menus, arrow navigation, shortcuts
- **Clear errors** — unsupported pages and embed-player farms get an honest
  explanation instead of a stack trace

## Supported links

- Direct files: `.mp4`, `.webm`, `.mkv`, `.mp3`, `.m4a`, images and more
- Direct HLS/DASH playlists: `.m3u8`, `.mpd`
- Pages handled by yt-dlp: YouTube, Vimeo, TikTok, Dailymotion and many others

Embed-player farms such as vidsrc, 2embed and embed.su are **not supported**.
Their pages only contain a token-protected, rotating player; there is no media
file to download, and protected streaming content is not bypassed.

## Requirements

- Windows 10/11
- Python 3.10+
- FFmpeg (optional but recommended; enables 1080p merging and MP3 output)
- Deno or Node.js (optional; helps yt-dlp with some sites)

## Install

```bat
git clone https://github.com/VV-Servicess/media-downloader.git
cd media-downloader
python -m pip install --upgrade -r requirements.txt
```

FFmpeg can be installed with:

```bat
winget install Gyan.FFmpeg
```

## Run

```bat
python media_downloader.py
```

or double-click `launch.vbs` for a console-free launch.

## Keyboard shortcuts

| Shortcut | Action |
| --- | --- |
| `Ctrl+Enter` | Start download |
| `Esc` | Cancel download / close menu |
| `Ctrl+D` | Toggle dark mode |
| `Ctrl+L` | Focus the URL box |
| `Ctrl+O` | Choose download folder |
| `Ctrl+Shift+O` | Open download folder |
| `Ctrl+Shift+V` | Paste URL |
| `Ctrl+Q` | Quit |
| `Alt+F/E/D/V/H` | Open a menu |

## Settings

Preferences are stored in `%APPDATA%\MediaDownloader\settings.json`:

```json
{
  "theme": "dark",
  "folder": "C:\\Users\\You\\Downloads",
  "format": "Best video + audio",
  "open_when_done": false,
  "topmost": false,
  "size": "900x650"
}
```

## Project layout

| Path | Purpose |
| --- | --- |
| `media_downloader.py` | The application |
| `requirements.txt` | Python dependencies |
| `launch.vbs` | Console-free launcher |
| `assets/icon.ico`, `assets/icon.png` | App icon |
| `docs/` | Screenshots |
| `legacy/media_downloader_v1.py` | Original 1.x version, kept as a backup |
| `.github/workflows/ci.yml` | CI: byte-compile and import on Windows |

## How downloads work

1. Direct file links are streamed with `urllib`, written to a `.part` file and
   renamed only when the transfer is complete.
2. Pages are handed to yt-dlp, which picks the best format for the chosen
   option; FFmpeg merges video with audio or extracts MP3.
3. If one engine fails, the other is tried, and both errors are shown together.

Older FFmpeg builds on `PATH` are skipped in favour of the newest WinGet
package, because 2013-era builds cannot handle modern formats.

## Notes

- Direct file links keep their original format; only site downloads are
  converted or merged.
- Please respect the rights of content owners and each site's terms of service.

## License

[MIT](LICENSE) © 2026 VV-Servicess
