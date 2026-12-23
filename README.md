# youtube-mcp

A small [MCP](https://modelcontextprotocol.io) server that gives Claude (or any MCP
client) clean, **chapter-structured** context from YouTube videos. Backed by
[yt-dlp](https://github.com/yt-dlp/yt-dlp) — **no API key, no quota, pure Python.**

## Why

Most YouTube MCPs hand the model one flat wall of caption text. This one:

- Reflows the fragmented caption cues into readable **prose**.
- Organises the transcript under the video's **own chapter headings** (with timestamps),
  so the model gets the author's structure, not just words.
- Removes the noise (timestamps, duplicate rolling-caption lines, VTT tags) while
  **preserving unicode** (accents, non-Latin scripts, symbols).
- Needs **no API key** — no YouTube Data API, no Google Cloud.

## Tools

| Tool | What it does |
|------|--------------|
| `get_transcript(url, lang="en", start, end, query, full)` | Transcript as clean prose under the video's chapter headings. Long transcripts return an outline with timestamps and sizes first; narrow with `start`/`end` or `query`, or pass `full=true` for everything. Prefers manual captions, falls back to auto-generated and language variants. |
| `get_video_info(url)` | title, channel, duration, upload date, views, chapter list, and description (JSON). |

## Install

```bash
git clone https://github.com/AliAlpOezer/youtube-mcp-server.git
cd youtube-mcp-server
pip install -r requirements.txt   # installs mcp + yt-dlp
```

On Windows with the `py` launcher: `py -m pip install --user -r requirements.txt`.

## Use with Claude Code

Add this to your MCP config (e.g. `~/.claude/settings.json`), pointing `args` at wherever
you cloned the repo:

```json
{
  "mcpServers": {
    "youtube": {
      "command": "python",
      "args": ["/absolute/path/to/youtube-mcp-server/server.py"],
      "env": { "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8" }
    }
  }
}
```

Restart Claude Code, run `/mcp` to confirm `youtube` is connected, then paste a video URL
and ask for a summary.

## Quick local test

```bash
python -c "import server; print(server._fetch_transcript('dQw4w9WgXcQ')[:300])"
```

## How it works

1. `MCPServer` (MCP SDK v2) registers the tools and serves them over **stdio**.
2. A single yt-dlp `extract_info` call returns caption-track URLs **plus** chapters and
   metadata; the chosen `json3` caption track is then fetched in one more request.
3. Caption cues are reflowed into prose and bucketed under the video's chapters by
   timestamp. `.vtt` is a fallback parser.
4. **stdout stays clean** for the JSON-RPC channel: yt-dlp is forced quiet (`quiet`,
   `noprogress`, `logtostderr`, a null logger) and its stdout is redirected to stderr.

> Auto-generated captions have no punctuation and contain ASR errors. This server keeps
> the text faithful rather than mangling it; LLMs read through ASR noise fine. Videos
> with manual captions come out cleaner automatically.
