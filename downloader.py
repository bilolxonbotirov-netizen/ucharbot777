
import asyncio
import os
import re
import uuid
from typing import Any
import yt_dlp

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DOWNLOAD_DIR = os.path.join(BASE_DIR, "downloads")
FFMPEG_PATH = os.path.join(BASE_DIR, "ffmpeg.exe")
COOKIES_PATH = "/tmp/youtube_cookies.txt"


def _get_cookies_file() -> str | None:
    cookies_data = os.getenv("YT_COOKIES", "").strip()
    if not cookies_data:
        return None
    with open(COOKIES_PATH, "w", encoding="utf-8") as f:
        f.write(cookies_data)
    return COOKIES_PATH


def _base_opts() -> dict[str, Any]:
    opts: dict[str, Any] = {
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
    }
    if os.path.exists(FFMPEG_PATH):
        opts["ffmpeg_location"] = BASE_DIR
    cookies_file = _get_cookies_file()
    if cookies_file:
        opts["cookiefile"] = cookies_file
    return opts

def _clean_title(raw_title: str) -> str:
    title = (raw_title or "Media fayl").strip()
    title = re.sub(r"\s+", " ", title)
    return title[:120] if title else "Media fayl"


def _find_video_file(base_path: str) -> str | None:
    for ext in (".mp4", ".mkv", ".webm", ".mov"):
        candidate = base_path + ext
        if os.path.exists(candidate):
            return candidate
    return None


def _search_audio_sync(query: str, limit: int = 30) -> list[dict[str, str]]:
    search_query = f"ytsearch{limit}:{query}"
    opts = _base_opts()
    opts.update({
        "extract_flat": True,
        "skip_download": True,
    })

    results: list[dict[str, str]] = []
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(search_query, download=False)

    entries = info.get("entries") if isinstance(info, dict) else None
    if not entries:
        return results

    for entry in entries:
        if not entry:
            continue
        vid_id = entry.get("id")
        webpage_url = entry.get("webpage_url") or entry.get("url")
        if webpage_url and not str(webpage_url).startswith("http"):
            webpage_url = f"https://www.youtube.com/watch?v={vid_id or webpage_url}"
        elif not webpage_url and vid_id:
            webpage_url = f"https://www.youtube.com/watch?v={vid_id}"

        clean_title = _clean_title(entry.get("title") or "Nomsiz audio")
        duration = entry.get("duration")
        dur_str = ""
        if isinstance(duration, (int, float)) and duration > 0:
            mins = int(duration) // 60
            secs = int(duration) % 60
            dur_str = f" [{mins}:{secs:02d}]"

        if webpage_url:
            results.append({
                "title": clean_title,
                "display_title": f"{clean_title}{dur_str}"[:65],
                "url": str(webpage_url),
            })

    return results


def _download_video_sync(url: str) -> tuple[str, str]:
    os.makedirs(DOWNLOAD_DIR, exist_ok=True)
    file_id = str(uuid.uuid4())
    outtmpl = os.path.join(DOWNLOAD_DIR, f"{file_id}.%(ext)s")

    opts = _base_opts()
    opts.update({
        "format": "bestvideo*+bestaudio/best",
        "outtmpl": outtmpl,
        "merge_output_format": "mp4",
    })

    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
        title = _clean_title((info or {}).get("title") or "Video")
        prepared = ydl.prepare_filename(info)

    if os.path.exists(prepared):
        return prepared, title

    base_path, _ = os.path.splitext(prepared)
    found = _find_video_file(base_path)
    if found:
        return found, title

    for fname in os.listdir(DOWNLOAD_DIR):
        if fname.startswith(file_id):
            return os.path.join(DOWNLOAD_DIR, fname), title

    raise FileNotFoundError("Video fayl topilmadi.")


def _download_audio_sync(url: str) -> tuple[str, str]:
    os.makedirs(DOWNLOAD_DIR, exist_ok=True)
    file_id = str(uuid.uuid4())
    outtmpl = os.path.join(DOWNLOAD_DIR, f"{file_id}.%(ext)s")

    opts = _base_opts()
    opts.update({
        "format": "bestaudio/best",
        "outtmpl": outtmpl,
        "postprocessors": [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "192",
            }
        ],
    })

    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
        title = _clean_title((info or {}).get("title") or "Audio track")

    mp3_path = os.path.join(DOWNLOAD_DIR, f"{file_id}.mp3")
    if os.path.exists(mp3_path):
        return mp3_path, title

    for fname in os.listdir(DOWNLOAD_DIR):
        if fname.startswith(file_id) and fname.endswith(".mp3"):
            return os.path.join(DOWNLOAD_DIR, fname), title

    raise FileNotFoundError("MP3 fayl topilmadi.")


async def search_audio_tracks(query: str, limit: int = 30) -> list[dict[str, str]]:
    return await asyncio.to_thread(_search_audio_sync, query, limit)


async def download_media(url: str) -> tuple[str, str]:
    return await asyncio.to_thread(_download_video_sync, url)


async def download_audio(url: str) -> tuple[str, str]:
    return await asyncio.to_thread(_download_audio_sync, url)
