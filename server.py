#!/usr/bin/env python3
"""YouTube MCP server — gives Claude clean, structured context from YouTube videos.

Tools (served over stdio, the transport Claude Code spawns):
  - get_transcript(url, lang): chapter-structured, reflowed-to-prose transcript
  - get_video_info(url): title, channel, duration, date, views, description

Backed by yt-dlp, so it needs no API key. Launch with:
  py C:\\Users\\AliAlpOezer\\dev\\youtube-mcp\\server.py
"""

import contextlib
import json
import re
import sys

import yt_dlp
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("youtube")


class _NullLogger:
    """Swallow yt-dlp log output so it never reaches stdout."""

    def debug(self, msg): pass
    def info(self, msg): pass
    def warning(self, msg): pass
    def error(self, msg): pass


# Keep stdout pristine for the JSON-RPC channel: route yt-dlp's screen output to
# stderr, silence progress, discard its logger, and never download media.
_COMMON_OPTS = {
    "quiet": True,
    "no_warnings": True,
    "noprogress": True,
    "logtostderr": True,
    "logger": _NullLogger(),
    "skip_download": True,
}


def _fmt_ts(sec) -> str:
    sec = int(sec or 0)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _pick_track(info: dict, lang: str):
    """Choose a caption track: manual in a preferred language, else auto, else any."""
    caps = info.get("subtitles") or {}
    autocaps = info.get("automatic_captions") or {}
    wanted = [lang, f"{lang}-orig", "en", "en-orig", "en-US", "en-GB"]
    for source in (caps, autocaps):  # manual subtitles win over auto for the same code
        for code in wanted:
            if source.get(code):
                return source[code]
    if autocaps:
        return autocaps[sorted(autocaps)[0]]
    if caps:
        return caps[sorted(caps)[0]]
    return None


def _parse_json3(raw: str):
    """YouTube's json3 caption format -> list of (start_seconds, text)."""
    cues = []
    for event in json.loads(raw).get("events", []):
        segs = event.get("segs")
        if not segs:
            continue
        text = re.sub(r"\s+", " ", "".join(s.get("utf8", "") for s in segs)).strip()
        if text:
            cues.append((event.get("tStartMs", 0) / 1000.0, text))
    return cues


def _parse_vtt(raw: str):
    """WebVTT fallback -> list of (start_seconds, text), de-duplicated."""
    cues, prev, start = [], None, 0.0
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.isdigit() or line.startswith(("WEBVTT", "Kind:", "Language:")):
            continue
        if "-->" in line:
            m = re.match(r"(\d+):(\d+):(\d+)[.,](\d+)", line)
            if m:
                h, mn, s, ms = map(int, m.groups())
                start = h * 3600 + mn * 60 + s + ms / 1000.0
            continue
        line = re.sub(r"<[^>]+>", "", line).strip()  # drop <c>/timestamp tags
        if line and line != prev:
            cues.append((start, line))
            prev = line
    return cues


def _reflow(cues, chapters, header: str) -> str:
    """Reflow fragmented cues into prose, structured by the video's own chapters."""
    out = [header] if header else []
    if chapters:
        chs = sorted(chapters, key=lambda c: c.get("start_time", 0))
        buckets = [[] for _ in chs]
        idx = 0
        for sec, text in cues:  # cues are time-ordered, so idx advances monotonically
            while idx + 1 < len(chs) and sec >= chs[idx + 1].get("start_time", 0):
                idx += 1
            buckets[idx].append(text)
        for ch, bucket in zip(chs, buckets):
            if bucket:
                out.append(f"\n## [{_fmt_ts(ch.get('start_time'))}] {(ch.get('title') or '').strip()}")
                out.append(" ".join(bucket))
    else:
        # No chapters: reflow into readable ~700-char paragraphs.
        para, paras, n = [], [], 0
        for _, text in cues:
            para.append(text)
            n += len(text) + 1
            if n >= 700:
                paras.append(" ".join(para))
                para, n = [], 0
        if para:
            paras.append(" ".join(para))
        out.append("\n\n".join(paras))
    return "\n".join(p for p in out if p).strip()


def _fetch_transcript(url: str, lang: str = "en") -> str:
    with contextlib.redirect_stdout(sys.stderr):
        with yt_dlp.YoutubeDL({**_COMMON_OPTS}) as ydl:
            info = ydl.extract_info(url, download=False)
            track = _pick_track(info, lang)
            if not track:
                return f"No captions available (no manual or auto-generated) for: {url}"
            fmt = next((f for f in track if f.get("ext") == "json3"), None)
            is_json3 = fmt is not None
            if fmt is None:
                fmt = next((f for f in track if f.get("ext") == "vtt"), track[0])
            raw = ydl.urlopen(fmt["url"]).read().decode("utf-8", "replace")

    cues = _parse_json3(raw) if is_json3 else _parse_vtt(raw)
    if not cues:
        return "Captions were found but contained no readable text."
    header = (f"{info.get('title')} — {info.get('uploader') or info.get('channel')} "
              f"({_fmt_ts(info.get('duration'))})")
    return _reflow(cues, info.get("chapters"), header)


def _fetch_info(url: str) -> str:
    with contextlib.redirect_stdout(sys.stderr):
        with yt_dlp.YoutubeDL({**_COMMON_OPTS}) as ydl:
            info = ydl.extract_info(url, download=False)

    chapters = [
        {"start": _fmt_ts(c.get("start_time")), "title": c.get("title")}
        for c in (info.get("chapters") or [])
    ]
    fields = {
        "title": info.get("title"),
        "channel": info.get("uploader") or info.get("channel"),
        "duration": _fmt_ts(info.get("duration")) if info.get("duration") else "unknown",
        "upload_date": info.get("upload_date"),
        "view_count": info.get("view_count"),
        "like_count": info.get("like_count"),
        "webpage_url": info.get("webpage_url"),
        "chapters": chapters,
        "description": (info.get("description") or "")[:2000],
    }
    return json.dumps(fields, indent=2, ensure_ascii=False)


@mcp.tool()
def get_transcript(url: str, lang: str = "en") -> str:
    """Fetch a YouTube video's transcript as clean, reflowed prose.

    When the video has chapters, the transcript is organized under the author's own
    chapter headings (with timestamps), preserving structure and context with no
    timestamp/duplicate noise. Prefers manual captions, then auto-generated, and
    falls back across language variants.

    Args:
        url: Full YouTube URL or bare video ID.
        lang: Preferred caption language code (e.g. 'en', 'de').
    """
    return _fetch_transcript(url, lang)


@mcp.tool()
def get_video_info(url: str) -> str:
    """Get metadata for a YouTube video: title, channel, duration, date, views, chapters, description."""
    return _fetch_info(url)


if __name__ == "__main__":
    mcp.run()
