"""Cursor agent: ~/.cursor/projects/<project>/agent-transcripts/<id>/<id>.jsonl

Transcripts carry no timestamps or working folder, so the file's modified time
is used and the folder is recovered from the project directory name.
"""
from __future__ import annotations

import glob
import os
import re
from typing import Dict, List, Optional

from .base import Message, Meta, Source, iter_jsonl, text_of

_QUERY = re.compile(r"<user_query>\s*(.*?)\s*</user_query>", re.S)
_decode_cache: Dict[str, Optional[str]] = {}


def _norm(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "-", name)


def _walk(base: str, parts: List[str], i: int) -> Optional[str]:
    if i == len(parts):
        return base
    rest = "-".join(parts[i:])
    try:
        entries = [e for e in os.listdir(base) if os.path.isdir(os.path.join(base, e))]
    except OSError:
        return None
    for entry in sorted(entries, key=len, reverse=True):  # prefer the longest match
        n = _norm(entry)
        if rest == n:
            return os.path.join(base, entry)
        if rest.startswith(n + "-"):
            found = _walk(os.path.join(base, entry), parts, i + n.count("-") + 1)
            if found:
                return found
    return None


def decode_project_dir(name: str) -> Optional[str]:
    """Turn 'Users-me-Project-app' back into '/Users/me/Project/app' by checking the disk.

    The mapping is lossy ('-', '_', '.', ' ' all became '-'), so each candidate must
    exist as a directory. Returns None when it cannot be resolved.
    """
    if name in _decode_cache:
        return _decode_cache[name]
    result = None
    if os.sep == "/" and name and not name.isdigit():
        result = _walk(os.sep, name.split("-"), 0)
    _decode_cache[name] = result
    return result


class Cursor(Source):
    name = "cursor"
    label = "Cursor"

    def default_roots(self, env: Dict[str, str]) -> List[str]:
        return [os.path.join(env.get("CURSOR_HOME") or os.path.join(os.path.expanduser("~"), ".cursor"), "projects")]

    def files(self, roots):
        for root in roots:
            yield from glob.glob(os.path.join(root, "*", "agent-transcripts", "*", "*.jsonl"))
            yield from glob.glob(os.path.join(root, "*", "agent-transcripts", "*.jsonl"))

    def read(self, path):
        project = path.split(os.sep + "agent-transcripts" + os.sep)[0]
        project = os.path.basename(project)
        meta: Meta = {"id": os.path.basename(path)[:-6], "title": None, "cwd": decode_project_dir(project),
                      "branch": None, "model": None, "start": None, "end": None}
        msgs: List[Message] = []
        for rec in iter_jsonl(path):
            role = rec.get("role")
            content = (rec.get("message") or {}).get("content")
            text = text_of(content).strip()
            if role == "user":
                m = _QUERY.search(text)
                text = (m.group(1) if m else text).strip()
                if text:
                    msgs.append({"role": "user", "text": text, "ts": None, "tools": []})
            elif role == "assistant":
                tools = [b.get("name") for b in content
                         if isinstance(b, dict) and b.get("type") == "tool_use"] if isinstance(content, list) else []
                if text or tools:
                    msgs.append({"role": "assistant", "text": text, "ts": None, "tools": tools})
        return meta, msgs
