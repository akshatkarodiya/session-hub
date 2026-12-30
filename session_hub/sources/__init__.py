"""Registry of supported tools. Add a new Source subclass here to support another tool."""
from .base import Message, Meta, Source
from .claude_code import ClaudeCode
from .codex import Codex
from .cursor import Cursor


def all_sources():
    return [ClaudeCode(), Codex(), Cursor()]


__all__ = ["Source", "Message", "Meta", "all_sources", "ClaudeCode", "Codex", "Cursor"]
