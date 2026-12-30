"""Codex (CLI / desktop): ~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl (+ archived_sessions)"""
from __future__ import annotations

import glob
import os
import re
from typing import Dict, List

from .base import Message, Meta, Source, iter_jsonl, text_of

ID_RE = re.compile(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.jsonl$")
# Context Codex injects as a "user" message: whole-message XML blocks or AGENTS.md dumps.
_WRAPPED = re.compile(r"^\s*<([A-Za-z_][\w-]*)[^>]*>.*</\1>\s*$", re.S)


def _is_injected(text: str) -> bool:
    t = text.strip()
    return not t or bool(_WRAPPED.match(t)) or t.startswith("# AGENTS.md instructions")


class Codex(Source):
    name = "codex"
    label = "Codex"

    def __init__(self):
        self._titles: Dict[str, str] = {}

    def default_roots(self, env: Dict[str, str]) -> List[str]:
        return [env.get("CODEX_HOME") or os.path.join(os.path.expanduser("~"), ".codex")]

    def prepare(self, roots):
        titles: Dict[str, str] = {}
        for root in roots:
            for rec in iter_jsonl(os.path.join(root, "session_index.jsonl")):
                if rec.get("id") and rec.get("thread_name"):
                    titles[rec["id"]] = rec["thread_name"]  # latest entry wins
        self._titles = titles

    def files(self, roots):
        for root in roots:
            yield from glob.glob(os.path.join(root, "sessions", "**", "rollout-*.jsonl"), recursive=True)
            yield from glob.glob(os.path.join(root, "archived_sessions", "rollout-*.jsonl"))

    def read(self, path):
        m = ID_RE.search(path)
        meta: Meta = {"id": m.group(1) if m else os.path.basename(path)[:-6], "title": None,
                      "cwd": None, "branch": None, "model": None, "start": None, "end": None}
        msgs: List[Message] = []
        alt: List[Message] = []  # fallback when a rollout has no response_item messages
        for rec in iter_jsonl(path):
            kind, ts = rec.get("type"), rec.get("timestamp")
            p = rec.get("payload") or {}
            if ts:
                meta["start"] = meta["start"] or ts
                meta["end"] = ts
            if kind == "session_meta":
                meta["id"] = p.get("id") or meta["id"]
                meta["cwd"] = p.get("cwd") or meta["cwd"]
                git = p.get("git") or {}
                meta["branch"] = git.get("branch") or meta["branch"]
            elif kind == "turn_context":
                meta["model"] = p.get("model") or meta["model"]
                meta["cwd"] = meta["cwd"] or p.get("cwd")
            elif kind == "response_item":
                ptype = p.get("type")
                if ptype == "message" and p.get("role") in ("user", "assistant"):
                    text = text_of(p.get("content"), ("input_text", "output_text", "text")).strip()
                    if p["role"] == "user":
                        if not _is_injected(text):
                            msgs.append({"role": "user", "text": text, "ts": ts, "tools": []})
                    elif text:
                        msgs.append({"role": "assistant", "text": text, "ts": ts, "tools": []})
                elif ptype in ("function_call", "custom_tool_call") and p.get("name"):
                    if not msgs or msgs[-1]["role"] != "assistant":
                        msgs.append({"role": "assistant", "text": "", "ts": ts, "tools": []})
                    msgs[-1]["tools"].append(p["name"])
            elif kind == "event_msg" and p.get("type") == "item_completed":
                item = p.get("item") or {}
                text = text_of(item.get("content"), ("text", "Text", "input_text", "output_text")).strip()
                if item.get("type") == "UserMessage" and not _is_injected(text):
                    alt.append({"role": "user", "text": text, "ts": ts, "tools": []})
                elif item.get("type") == "AgentMessage" and text:
                    alt.append({"role": "assistant", "text": text, "ts": ts, "tools": []})
        if not any(x["text"] for x in msgs):
            msgs = alt
        meta["title"] = self._titles.get(meta["id"])
        return meta, msgs

    def resume_command(self, meta):
        cmd = f"codex resume {meta['id']}"
        return f'cd "{meta["cwd"]}" && {cmd}' if meta.get("cwd") else cmd
