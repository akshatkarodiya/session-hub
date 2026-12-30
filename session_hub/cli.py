from __future__ import annotations

import argparse
import os
import sys
import threading
import webbrowser

from .core import Index
from .server import make_server


def default_data_dir() -> str:
    return os.environ.get("SESSION_HUB_DATA") or os.path.join(os.path.expanduser("~"), ".session-hub")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="session-hub",
                                 description="Browse and search your local AI coding sessions (Claude Code, Codex, Cursor).")
    ap.add_argument("--port", type=int, default=8765, help="port to listen on (default 8765, localhost only)")
    ap.add_argument("--no-open", action="store_true", help="do not open a browser tab")
    ap.add_argument("--data-dir", default=default_data_dir(),
                    help="where tags are stored (default ~/.session-hub, or $SESSION_HUB_DATA)")
    ap.add_argument("--root", action="append", default=[], metavar="TOOL=PATH",
                    help="extra directory to scan for a tool, e.g. --root codex=/backup/.codex (repeatable)")
    ap.add_argument("--list", action="store_true", help="print the discovered tools and session counts, then exit")
    a = ap.parse_args(argv)

    extra = {}
    for item in a.root:
        tool, sep, path = item.partition("=")
        if not sep or not path:
            ap.error(f"--root expects TOOL=PATH, got {item!r}")
        extra.setdefault(tool, []).append(os.path.abspath(os.path.expanduser(path)))

    index = Index(a.data_dir, extra)
    index.refresh(force=True)

    if a.list:
        for s in index.source_info:
            where = ", ".join(r["path"] + ("" if r["exists"] else " (missing)") for r in s["roots"])
            print(f"{s['label']:<12} {s['count']:>5} sessions   {where}")
        return 0

    try:
        srv = make_server(index, a.port)
    except OSError as e:
        print(f"Cannot listen on 127.0.0.1:{a.port}: {e}. Try --port.", file=sys.stderr)
        return 1
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    found = ", ".join(f"{s['label']} {s['count']}" for s in index.source_info if s["count"]) or "no sessions found"
    print(f"session-hub {url}  ({found})\nTags are stored in {a.data_dir}. Ctrl+C to stop.", flush=True)
    if not a.no_open:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
