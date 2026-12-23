#!/usr/bin/env python3
"""YouTube MCP server - gives Claude clean, structured context from YouTube videos.

Long transcripts stay on this side of the connection: the first call returns an outline,
and later calls pull a time range, the passages matching a query, or the full text.
Backed by yt-dlp, so it needs no API key.
"""

import contextlib
import json
import re
import sys
from functools import lru_cache

import yt_dlp
from mcp.server import MCPServer
from mcp.types import ToolAnnotations

mcp = MCPServer(
    "youtube",
    instructions="YouTube transcripts, captions, chapters and video metadata. Use for any "
    "YouTube link: summarize, quote, or find where something is said.",
)

INLINE_CHARS = 20_000  # about 5k tokens; longer transcripts return an outline first
PASSAGE_SECONDS = 60
MAX_PASSAGES = 8
SECTION_SECONDS = 600  # outline granularity when the author set no chapters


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


def _parse_ts(value: str) -> float:
    """'90', '1:30' or '1:02:03' -> seconds."""
    sec = 0.0
    for part in value.strip().split(":"):
        sec = sec * 60 + float(part)
    return sec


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


@lru_cache(maxsize=16)
def _load(url: str, lang: str):
    """(header, chapters, cues, duration) for a video; cues is None when it has no captions."""
    with contextlib.redirect_stdout(sys.stderr):
        with yt_dlp.YoutubeDL({**_COMMON_OPTS}) as ydl:
            info = ydl.extract_info(url, download=False)
            header = (f"{info.get('title')} - {info.get('uploader') or info.get('channel')} "
                      f"({_fmt_ts(info.get('duration'))})")
            chapters = info.get("chapters") or []
            duration = info.get("duration") or 0
            track = _pick_track(info, lang)
            if not track:
                return header, chapters, None, duration
            fmt = next((f for f in track if f.get("ext") == "json3"), None)
            parse = _parse_json3 if fmt else _parse_vtt
            fmt = fmt or next((f for f in track if f.get("ext") == "vtt"), track[0])
            raw = ydl.urlopen(fmt["url"]).read().decode("utf-8", "replace")
    return header, chapters, parse(raw), duration


def _outline(header: str, chapters, cues, duration) -> str:
    sections = [(c.get("start_time") or 0, (c.get("title") or "").strip())
                for c in sorted(chapters, key=lambda c: c.get("start_time") or 0)]
    if not sections:
        last = max(duration, cues[-1][0])
        sections = [(t, "") for t in range(0, int(last) + 1, SECTION_SECONDS)]
    if cues[0][0] < sections[0][0]:
        sections.insert(0, (0, "(before first chapter)"))
    lines = []
    for i, (start, title) in enumerate(sections):
        end = sections[i + 1][0] if i + 1 < len(sections) else float("inf")
        part = [text for sec, text in cues if start <= sec < end]
        opening = "" if title else " ".join(part)[:100]
        lines.append(f"- [{_fmt_ts(start)}] {title or opening} (~{sum(map(len, part)) // 4} tokens)")
    total = sum(len(text) + 1 for _, text in cues) // 4
    return (f"{header}\n\nOUTLINE ONLY: the transcript is ~{total} tokens, so its text is not "
            "included.\nCall get_transcript again with start/end for a section, query to find "
            "where something is said, or full=true for everything (needed to summarize or "
            "judge the whole video).\n\n" + "\n".join(lines))


def _search(header: str, cues, query: str) -> str:
    """The passages sharing the most query words, in video order."""
    words = set(re.findall(r"\w+", query.lower()))
    words = {w for w in words if len(w) > 3} or words  # "how does the" matches everywhere
    # Prefix match without the plural s, so "connections" also finds "connection".
    patterns = [re.compile(rf"\b{re.escape(w.rstrip('s') or w)}", re.I) for w in words]
    passages = {}
    for sec, text in cues:
        passages.setdefault(int(sec // PASSAGE_SECONDS), []).append(text)
    hits = []
    for slot, texts in passages.items():
        # Overlap into the next passage so a phrase split at the boundary still matches.
        text = " ".join(texts + passages.get(slot + 1, [])[:3])
        score = sum(bool(p.search(text)) for p in patterns)
        if score:
            hits.append((score, slot, text))
    if not hits:
        return (f"{header}\n\nNo passage contains any word of {query!r}. Matching is literal: "
                "try synonyms or the caption language, or full=true.")
    ranked = sorted(hits, key=lambda h: (-h[0], h[1]))
    best, rest = ranked[:MAX_PASSAGES], ranked[MAX_PASSAGES:]
    body = "\n\n".join(f"[{_fmt_ts(slot * PASSAGE_SECONDS)}] ({score}/{len(words)} words) {text}"
                       for score, slot, text in sorted(best, key=lambda h: h[1]))
    more = ", ".join(f"{_fmt_ts(slot * PASSAGE_SECONDS)} ({score})" for score, slot, _ in rest)
    more = f"\n\nNot shown, as start (words matched); read with start/end: {more}" if more else ""
    return f"{header}\n\nShowing {len(best)} of {len(hits)} matching passages.\n\n{body}{more}"


def _fetch_transcript(url: str, lang: str = "en", start: str = "", end: str = "",
                      query: str = "", full: bool = False) -> str:
    header, chapters, cues, duration = _load(url, lang)
    if cues is None:
        return f"No captions available (no manual or auto-generated) for: {url}"
    if not cues:
        return "Captions were found but contained no readable text."
    ranged = bool(start or end)
    if ranged:
        lo = _parse_ts(start) if start else 0.0
        hi = _parse_ts(end) if end else float("inf")
        cues = [cue for cue in cues if lo <= cue[0] < hi]
        if not cues:
            return f"{header}\n\nNo speech between {start or '0:00'} and {end or 'the end'}."
    if query:
        return _search(header, cues, query)
    text = _reflow(cues, chapters, header)
    if full or ranged or len(text) <= INLINE_CHARS:
        return text
    return _outline(header, chapters, cues, duration)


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


@mcp.tool(structured_output=False,
          annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True))
def get_transcript(url: str, lang: str = "en", start: str = "", end: str = "",
                   query: str = "", full: bool = False) -> str:
    """Get a YouTube video's transcript (captions) as clean prose under its chapter headings.

    Short transcripts come back whole. Long ones come back as an outline with timestamps
    and sizes; then narrow with start/end or query, or pass full=true to read everything.

    Args:
        url: YouTube URL or video ID.
        lang: Preferred caption language, e.g. 'en' or 'de'.
        start: Return text from this time on: '1:02:03', '4:30' or seconds.
        end: Return text up to this time.
        query: Return only the passages that contain these words (literal, ranked by words matched).
        full: Return the entire transcript. Use to summarize or judge the whole video.
    """
    return _fetch_transcript(url, lang, start, end, query, full)


@mcp.tool(structured_output=False,
          annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True))
def get_video_info(url: str) -> str:
    """Get a YouTube video's title, channel, duration, date, views, chapters and description."""
    return _fetch_info(url)


if __name__ == "__main__":
    mcp.run()
