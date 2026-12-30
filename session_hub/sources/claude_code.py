"""Claude Code: ~/.claude/projects/<project>/<session-id>.jsonl"""
from __future__ import annotations

import glob
import os
import re
from typing import Dict, List

from .base import Message, Meta, Source, iter_jsonl, text_of

UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_NOISE = ("<command-", "<local-command", "<system-reminder", "Caveat:")


def _is_real_prompt(rec: dict) -> bool:
    if rec.get("type") != "user" or rec.get("isSidechain") or rec.get("isMeta"):
        return False
    if (rec.get("origin") or {}).get("kind") not in (None, "human"):
        return False
    text = text_of((rec.get("message") or {}).get("content")).strip()
    return bool(text) and not text.startswith(_NOISE)


class ClaudeCode(Source):
    name = "claude"
    label = "Claude Code"

    def default_roots(self, env: Dict[str, str]) -> List[str]:
        base = env.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")
        return [os.path.join(base, "projects")]

    def files(self, roots):
        for root in roots:
            for path in glob.glob(os.path.join(root, "*", "*.jsonl")):
                if UUID_RE.match(os.path.basename(path)[:-6]):
                    yield path

    def read(self, path):
        meta: Meta = {"id": os.path.basename(path)[:-6], "title": None, "cwd": None,
                      "branch": None, "model": None, "start": None, "end": None}
        msgs: List[Message] = []
        for rec in iter_jsonl(path):
            kind = rec.get("type")
            ts = rec.get("timestamp")
            if ts:
                meta["start"] = meta["start"] or ts
                meta["end"] = ts
            if kind == "ai-title":
                meta["title"] = rec.get("aiTitle") or meta["title"]
                continue
            if kind not in ("user", "assistant") or rec.get("isSidechain") or rec.get("isMeta"):
                continue
            meta["cwd"] = rec.get("cwd") or meta["cwd"]
            meta["branch"] = rec.get("gitBranch") or meta["branch"]
            content = (rec.get("message") or {}).get("content")
            if kind == "user":
                if _is_real_prompt(rec):
                    msgs.append({"role": "user", "text": text_of(content), "ts": ts, "tools": []})
            else:
                meta["model"] = (rec.get("message") or {}).get("model") or meta["model"]
                text = text_of(content).strip()
                tools = [b.get("name") for b in content
                         if isinstance(b, dict) and b.get("type") == "tool_use"] if isinstance(content, list) else []
                if text or tools:
                    msgs.append({"role": "assistant", "text": text, "ts": ts, "tools": tools})
        return meta, msgs

    def resume_command(self, meta):
        cmd = f"claude --resume {meta['id']}"
        return f'cd "{meta["cwd"]}" && {cmd}' if meta.get("cwd") else cmd
