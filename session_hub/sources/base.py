"""Shared helpers and the Source interface every tool reader implements."""
from __future__ import annotations

import json
from typing import Any, Dict, Iterator, List, Optional, Tuple

Message = Dict[str, Any]  # {"role": "user"|"assistant", "text": str, "ts": str|None, "tools": [str]}
Meta = Dict[str, Any]     # id, title, cwd, branch, model, start, end


def iter_jsonl(path: str) -> Iterator[dict]:
    """Yield each JSON object of a JSON-lines file, skipping unreadable lines."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                if isinstance(obj, dict):
                    yield obj
    except OSError:
        return


def text_of(content: Any, kinds: Tuple[str, ...] = ("text",)) -> str:
    """Flatten a message 'content' (a string or a list of blocks) to plain text."""
    if isinstance(content, str):
        return content
    out: List[str] = []
    for block in content or []:
        if isinstance(block, dict) and block.get("type") in kinds:
            out.append(block.get("text", "") or "")
    return "\n".join(out)


class Source:
    """One AI coding tool whose sessions can be listed.

    To support a new tool, subclass this, implement the methods below and add
    an instance to ``session_hub.sources.ALL``.
    """

    name = ""    # short id used in filters, e.g. "codex"
    label = ""   # human name, e.g. "Codex CLI"

    def default_roots(self, env: Dict[str, str]) -> List[str]:
        """Directories to look in, derived from the environment (never hard-coded users)."""
        return []

    def prepare(self, roots: List[str]) -> None:
        """Optional hook called before each scan (e.g. to load a title index)."""

    def files(self, roots: List[str]) -> Iterator[str]:
        """Yield the transcript file paths found under ``roots``."""
        return iter(())

    def read(self, path: str) -> Tuple[Meta, List[Message]]:
        """Parse one transcript into metadata and a flat message list."""
        raise NotImplementedError

    def resume_command(self, meta: Meta) -> Optional[str]:
        """Shell command that reopens the session, if the tool supports it."""
        return None
