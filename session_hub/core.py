"""Index, search and tag storage. Read-only against the tools' files."""
from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import time
from datetime import datetime
from typing import Dict, Iterable, List, Optional, Tuple

from .sources import Source, all_sources

MAX_TEXT = 1_500_000      # characters of conversation text kept per session for search
MAX_RESULTS = 1000
REFRESH_INTERVAL = 2.0    # seconds between disk rescans

JIRA_RE = re.compile(r"\b[A-Z][A-Z0-9]{1,9}-\d{1,6}(?![-\w])")
JIRA_STOP = {"UTF", "SHA", "MD", "ISO", "HTTP", "HTTPS", "TLS", "AES", "RSA", "TCP", "UDP", "UTC",
             "GPT", "RFC", "ES", "IPV", "IPV4", "IPV6", "OPUS", "SONNET", "HAIKU", "CLAUDE", "X", "O", "S"}
TAG_RE = re.compile(r"[^a-z0-9._:/-]+")


def normalize_tag(tag: str) -> str:
    return TAG_RE.sub("-", tag.strip().lower()).strip("-")[:40]


def _epoch(iso: Optional[str]) -> Optional[float]:
    if not iso:
        return None
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def home_short(path: Optional[str]) -> str:
    if not path:
        return ""
    home = os.path.expanduser("~")
    return "~" + path[len(home):] if path == home or path.startswith(home + os.sep) else path


class Session:
    __slots__ = ("tool", "label", "id", "title", "cwd", "branch", "model", "start", "end", "updated",
                 "prompts", "size", "path", "first_prompt", "last_prompt", "text", "low", "auto_tags", "resume")

    @property
    def key(self) -> str:
        return f"{self.tool}:{self.id}"


def suggest_tags(tool: str, cwd: Optional[str], text: str) -> List[str]:
    tags = [tool]
    if cwd:
        folder = normalize_tag(os.path.basename(cwd.rstrip("/\\")))
        if folder:
            tags.append(folder)
    counts: Dict[str, int] = {}
    for m in JIRA_RE.findall(text):
        if m.split("-")[0] not in JIRA_STOP:
            counts[m] = counts.get(m, 0) + 1
    tags += [normalize_tag(k) for k, _ in sorted(counts.items(), key=lambda kv: -kv[1])[:5]]
    return list(dict.fromkeys(t for t in tags if t))


def build_session(src: Source, path: str, st: os.stat_result) -> Session:
    meta, msgs = src.read(path)
    s = Session()
    s.tool, s.label, s.id, s.path = src.name, src.label, meta["id"], path
    s.cwd, s.branch, s.model = meta.get("cwd"), meta.get("branch"), meta.get("model")
    s.start, s.end, s.size = meta.get("start"), meta.get("end"), st.st_size
    s.updated = _epoch(s.end) or st.st_mtime
    users = [m["text"] for m in msgs if m["role"] == "user"]
    s.prompts = len(users)
    s.first_prompt = users[0][:300] if users else None
    s.last_prompt = users[-1][:300] if users else None
    s.title = meta.get("title") or (users[0].strip().splitlines()[0][:120] if users and users[0].strip() else None)
    body = "\n".join(m["text"] for m in msgs if m["text"])
    s.text = "\n".join(x for x in (s.title, s.cwd, s.branch, body) if x)[:MAX_TEXT]
    s.low = s.text.lower()
    s.auto_tags = suggest_tags(s.tool, s.cwd, s.text)
    s.resume = src.resume_command(meta)
    return s


class TagStore:
    """Manual tags + dismissed suggestions, saved as JSON in a data directory."""

    def __init__(self, data_dir: str):
        self.dir = data_dir
        self.lock = threading.Lock()
        self.tags: Dict[str, List[str]] = self._load("tags.json")
        self.dismissed: Dict[str, List[str]] = self._load("dismissed.json")

    def _load(self, name: str) -> Dict[str, List[str]]:
        try:
            with open(os.path.join(self.dir, name), encoding="utf-8") as f:
                data = json.load(f)
            return {k: list(v) for k, v in data.items() if isinstance(v, list)}
        except (OSError, ValueError, AttributeError):
            return {}

    def _save(self, name: str, data: Dict[str, List[str]]) -> None:
        os.makedirs(self.dir, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.dir, prefix=name + ".")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({k: v for k, v in data.items() if v}, f, indent=2, sort_keys=True)
        os.replace(tmp, os.path.join(self.dir, name))

    def update(self, key: str, add: Iterable[str] = (), remove: Iterable[str] = (),
               dismiss: Iterable[str] = (), restore: Iterable[str] = ()) -> List[str]:
        with self.lock:
            cur, dis = self.tags.get(key, []), self.dismissed.get(key, [])
            for t in map(normalize_tag, add):
                if t and t not in cur:
                    cur.append(t)
            cur = [t for t in cur if t not in set(map(normalize_tag, remove))]
            for t in map(normalize_tag, dismiss):
                if t and t not in dis:
                    dis.append(t)
            dis = [t for t in dis if t not in set(map(normalize_tag, restore))]
            self.tags[key], self.dismissed[key] = cur, dis
            self._save("tags.json", self.tags)
            self._save("dismissed.json", self.dismissed)
            return list(cur)

    def counts(self) -> List[Tuple[str, int]]:
        c: Dict[str, int] = {}
        for tags in self.tags.values():
            for t in tags:
                c[t] = c.get(t, 0) + 1
        return sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))


class Index:
    def __init__(self, data_dir: str, extra_roots: Optional[Dict[str, List[str]]] = None,
                 sources: Optional[List[Source]] = None, env: Optional[Dict[str, str]] = None):
        self.sources = sources if sources is not None else all_sources()
        self.extra = extra_roots or {}
        self.env = dict(os.environ if env is None else env)
        self.tags = TagStore(data_dir)
        self.sessions: Dict[str, Session] = {}
        self._cache: Dict[str, Tuple[float, int, Session]] = {}
        self._lock = threading.Lock()
        self._last = 0.0
        self.source_info: List[dict] = []

    def roots_for(self, src: Source) -> List[str]:
        return list(dict.fromkeys(src.default_roots(self.env) + self.extra.get(src.name, [])))

    def refresh(self, force: bool = False) -> None:
        with self._lock:
            if not force and time.time() - self._last < REFRESH_INTERVAL:
                return
            found: Dict[str, Session] = {}
            info: List[dict] = []
            for src in self.sources:
                roots = self.roots_for(src)
                src.prepare(roots)
                count = 0
                for path in src.files(roots):
                    try:
                        st = os.stat(path)
                    except OSError:
                        continue
                    hit = self._cache.get(path)
                    if hit and hit[0] == st.st_mtime and hit[1] == st.st_size:
                        s = hit[2]
                    else:
                        try:
                            s = build_session(src, path, st)
                        except Exception:  # one bad file must not break the listing
                            continue
                        self._cache[path] = (st.st_mtime, st.st_size, s)
                    old = found.get(s.key)
                    if old is None or s.updated >= old.updated:
                        found[s.key] = s
                    count += 1
                info.append({"tool": src.name, "label": src.label, "count": count,
                             "roots": [{"path": home_short(r), "exists": os.path.isdir(r)} for r in roots]})
            self.sessions, self.source_info, self._last = found, info, time.time()

    def conversation(self, key: str) -> Optional[List[dict]]:
        s = self.sessions.get(key)
        if not s:
            return None
        src = next(x for x in self.sources if x.name == s.tool)
        return src.read(s.path)[1]

    # -- search -----------------------------------------------------------
    def view(self, s: Session, snippet: str = "") -> dict:
        manual = self.tags.tags.get(s.key, [])
        gone = set(self.tags.dismissed.get(s.key, []))
        return {"key": s.key, "tool": s.tool, "label": s.label, "id": s.id, "title": s.title,
                "cwd": home_short(s.cwd), "branch": s.branch, "model": s.model, "start": s.start,
                "updated": s.updated, "prompts": s.prompts, "size": s.size, "snippet": snippet,
                "first_prompt": s.first_prompt, "last_prompt": s.last_prompt, "resume": s.resume,
                "tags": manual, "suggested": [t for t in s.auto_tags if t not in manual and t not in gone]}

    def search(self, query: str) -> List[dict]:
        self.refresh()
        q = parse_query(query)
        out = []
        for s in sorted(self.sessions.values(), key=lambda x: -x.updated):
            manual = self.tags.tags.get(s.key, [])
            gone = set(self.tags.dismissed.get(s.key, []))
            alltags = set(manual) | {t for t in s.auto_tags if t not in gone}
            if any(normalize_tag(t) not in alltags for t in q["tag"]):
                continue
            if q["tool"] and not any(t in s.tool or t in s.label.lower() for t in q["tool"]):
                continue
            if any(f not in (s.cwd or "").lower() for f in q["folder"]):
                continue
            day = (s.end or "")[:10] or time.strftime("%Y-%m-%d", time.localtime(s.updated))
            if (q["after"] and day < q["after"]) or (q["before"] and day > q["before"]):
                continue
            pos = [s.low.find(t) for t in q["terms"]]
            if any(p < 0 for p in pos):
                continue
            snippet = ""
            if pos:
                p = min(pos)
                snippet = s.text[max(0, p - 80): p + 160].replace("\n", " ")
            out.append(self.view(s, snippet))
            if len(out) >= MAX_RESULTS:
                break
        return out


def parse_query(query: str) -> dict:
    """Words are ANDed. Filters: tag:x tool:x folder:x after:YYYY-MM-DD before:YYYY-MM-DD. Quotes group words."""
    q = {"tag": [], "tool": [], "folder": [], "after": None, "before": None, "terms": []}
    for tok in re.findall(r'\w+:"[^"]*"|"[^"]*"|\S+', query or ""):
        m = re.match(r'^(tag|tool|folder|after|before):(.*)$', tok, re.I)
        if m and m.group(2).strip('"'):
            k, v = m.group(1).lower(), m.group(2).strip('"')
            if k in ("after", "before"):
                q[k] = v
            elif k == "tag":
                q["tag"].append(v)
            else:
                q[k].append(v.lower())
        elif tok.strip('"'):
            q["terms"].append(tok.strip('"').lower())
    return q
