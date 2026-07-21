# Status — youtube-mcp-server

Last updated: 2026-07-21

## Current focus

Newly published, single-commit MCP server. No active work in progress.

## In flight

<!-- Open PRs / branches. Format: `#12 short-title — waiting on review` -->

## Blocked

<!-- What cannot proceed and what would unblock it. Delete the section if empty. -->

## Next up

<!-- Max 3 items, ordered. Not a backlog — the backlog lives in GitHub issues. -->

## Recently landed

- Initial commit: FastMCP server (`server.py`) exposing `get_transcript(url, lang="en")`
  and `get_video_info(url)`, backed by yt-dlp, stdio transport, no API key required.
