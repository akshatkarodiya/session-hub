# session-hub

[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Zero Dependencies](https://img.shields.io/badge/dependencies-none-brightgreen.svg)](#install-and-run)

One local web page to **browse, search and tag** your AI coding sessions across tools.

- **Claude Code**, **Codex** (CLI and desktop) and **Cursor** out of the box
- **Full-text search** over the whole conversation, not just titles
- **Tags**: add your own, and get automatic suggestions (tool, project folder, ticket keys like `ABC-123`)
- **Auto-discovery**: finds each tool's session folder on its own; no configuration needed
- **Read-only** for your tools' data. Zero dependencies (Python 3.9+ standard library only)

## Install and run

```sh
pipx install git+https://github.com/akshatkarodiya/session-hub     # or: pip install .
session-hub
```

Or without installing, from a checkout:

```sh
python3 -m session_hub
```

It opens <http://127.0.0.1:8765/>. Useful flags:

| Flag | Meaning |
|---|---|
| `--list` | print the tools found and session counts, then exit |
| `--port N` | listen on another port (default 8765) |
| `--no-open` | don't open a browser tab |
| `--data-dir DIR` | where tags are stored (default `~/.session-hub`, or `$SESSION_HUB_DATA`) |
| `--root TOOL=PATH` | scan an extra directory for a tool, e.g. `--root codex=/backup/.codex` (repeatable) |

## Where it looks

| Tool | Default location | Override |
|---|---|---|
| Claude Code | `~/.claude/projects/*/*.jsonl` | `CLAUDE_CONFIG_DIR` |
| Codex | `~/.codex/sessions/**/rollout-*.jsonl`, `~/.codex/archived_sessions/` | `CODEX_HOME` |
| Cursor | `~/.cursor/projects/*/agent-transcripts/` | `CURSOR_HOME` |

A "sources" bar at the top shows what was found. A tool with no sessions shows as *not found*.
Cursor transcripts have no timestamps or folder inside them, so the file's modified time is used
and the folder is recovered from the project directory name (shown as *unknown* if it can't be resolved).

## Searching

Words are ANDed; use quotes for phrases. Filters can be typed or clicked:

```
kafka lag                      # both words anywhere in the conversation
"connection refused" tool:codex
tag:incident folder:my-app
after:2026-01-01 before:2026-02-01
```

## Tags

- **Manual tags**: type in the *add tag* box on a session card (or inside a session), press Enter. Click `×` to remove.
- **Suggested tags** (dashed): the tool name, the project folder name, and ticket-style keys found in the
  conversation (`EO-123`, `NOC-77`, …). Click one to keep it as a real tag, or `×` to dismiss it.
- Click any tag chip to filter by it, or search with `tag:name`.

Tags are saved in the data directory (`~/.session-hub/tags.json` and `dismissed.json`), keyed by tool and session id.
Your tools' own files are never modified.

## Privacy and security

Session transcripts often contain secrets (tokens, customer data, internal hostnames).

- The server binds to **127.0.0.1 only** and rejects requests with a foreign `Host` or `Origin` header
  (protection against DNS-rebinding and cross-site requests). Don't put it behind a public proxy.
- Nothing is sent anywhere; there are no external requests or telemetry.
- The only thing it writes is the tags data directory.

## Adding another tool

Subclass `Source` in `session_hub/sources/`, implement `default_roots`, `files` and `read`
(return metadata plus a list of `{role, text, ts, tools}` messages), and register it in `sources/__init__.py`.
`claude_code.py` is the simplest example. Pull requests for new tools are welcome. Please include a test
that builds a small fake transcript in a temp directory (never commit real sessions).

## Development

```sh
python3 -m unittest discover -s tests -t .
```
