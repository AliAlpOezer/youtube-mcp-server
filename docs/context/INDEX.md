# Context index — youtube-mcp-server

Route by the **shape of the task**, not by topic name. Load one file. Two only if the
task genuinely spans two rows.

| If the task is… | Load | ~tok |
|---|---|---|
| "what's the state / what's next / what's blocked / is X done" | `STATUS.md` | 400 |
| build a feature, change behaviour, "where does X live", "how does X flow" | `architecture.md` | 900 |
| "why is it like this", proposing a rewrite, replacing a library or pattern | `decisions.md` | 700 |
| something is broken, flaky, slow, or behaves unexpectedly | `gotchas.md` | 600 |
| anything else, or unclear | `STATUS.md` | 400 |

This is a 4-file repo (README.md, requirements.txt, server.py, .gitignore) with one
commit so far. `architecture.md`, `decisions.md`, and `gotchas.md` are stub files with a
single TODO each — there is not yet enough history to fill them honestly. Read
`server.py` and `README.md` directly for implementation questions; both are short.

Do not read this file's targets speculatively. Do not read all four.
