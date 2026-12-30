import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

from session_hub.core import Index, normalize_tag, parse_query
from session_hub.server import make_server
from session_hub.sources.cursor import decode_project_dir

CLAUDE_ID = "11111111-2222-3333-4444-555555555555"
CODEX_ID = "01a28434-966a-7131-bc0b-bccb1e297fc5"
CURSOR_ID = "2a56a32d-1c9b-4273-8522-4f5c98b1052c"


def write_jsonl(path, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        t = self.tmp.name
        self.work = os.path.join(t, "work", "my-app")
        os.makedirs(self.work)
        env = {"HOME": t, "CLAUDE_CONFIG_DIR": os.path.join(t, "claude"),
               "CODEX_HOME": os.path.join(t, "codex"), "CURSOR_HOME": os.path.join(t, "cursor")}
        write_jsonl(os.path.join(t, "claude", "projects", "p", CLAUDE_ID + ".jsonl"), [
            {"type": "ai-title", "aiTitle": "Debug kafka lag"},
            {"type": "user", "timestamp": "2026-01-02T10:00:00.000Z", "cwd": self.work, "gitBranch": "main",
             "origin": {"kind": "human"}, "message": {"content": "why is the kafka consumer lagging? see EO-123"}},
            {"type": "assistant", "timestamp": "2026-01-02T10:00:05.000Z", "cwd": self.work,
             "message": {"model": "m1", "content": [{"type": "text", "text": "Check partitions."},
                                                    {"type": "tool_use", "name": "Bash"}]}},
            {"type": "user", "isMeta": True, "message": {"content": "<system-reminder>ignore</system-reminder>"}},
        ])
        write_jsonl(os.path.join(t, "codex", "sessions", "2026", "01", "03", f"rollout-2026-01-03T10-00-00-{CODEX_ID}.jsonl"), [
            {"timestamp": "2026-01-03T10:00:00Z", "type": "session_meta", "payload": {"id": CODEX_ID, "cwd": self.work}},
            {"timestamp": "2026-01-03T10:00:01Z", "type": "response_item", "payload": {
                "type": "message", "role": "user", "content": [{"type": "input_text", "text": "<environment_context>x</environment_context>"}]}},
            {"timestamp": "2026-01-03T10:00:02Z", "type": "response_item", "payload": {
                "type": "message", "role": "user", "content": [{"type": "input_text", "text": "rotate the redis password"}]}},
            {"timestamp": "2026-01-03T10:00:03Z", "type": "response_item", "payload": {
                "type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "Done, see NOC-77."}]}},
        ])
        write_jsonl(os.path.join(t, "codex", "session_index.jsonl"), [
            {"id": CODEX_ID, "thread_name": "old"}, {"id": CODEX_ID, "thread_name": "Rotate redis password"}])
        proj = "-".join(self.work.strip("/").split("/")).replace("_", "-")
        write_jsonl(os.path.join(t, "cursor", "projects", proj, "agent-transcripts", CURSOR_ID, CURSOR_ID + ".jsonl"), [
            {"role": "user", "message": {"content": [{"type": "text", "text": "<user_query>\nfix terraform drift\n</user_query>"}]}},
            {"role": "assistant", "message": {"content": [{"type": "text", "text": "Running plan."}]}},
        ])
        self.index = Index(os.path.join(t, "data"), env=env)
        self.index.refresh(force=True)


class TestSources(Fixture):
    def test_all_tools_discovered(self):
        counts = {s["tool"]: s["count"] for s in self.index.source_info}
        self.assertEqual(counts, {"claude": 1, "codex": 1, "cursor": 1})

    def test_claude_parsing(self):
        s = self.index.sessions["claude:" + CLAUDE_ID]
        self.assertEqual((s.title, s.cwd, s.branch, s.model, s.prompts), ("Debug kafka lag", self.work, "main", "m1", 1))

    def test_codex_skips_injected_context_and_uses_index_title(self):
        s = self.index.sessions["codex:" + CODEX_ID]
        self.assertEqual((s.title, s.prompts, s.cwd), ("Rotate redis password", 1, self.work))

    def test_cursor_strips_wrapper_and_decodes_folder(self):
        s = self.index.sessions["cursor:" + CURSOR_ID]
        self.assertEqual((s.first_prompt, s.cwd), ("fix terraform drift", self.work))

    def test_decode_unknown_returns_none(self):
        self.assertIsNone(decode_project_dir("1771321701336"))
        self.assertIsNone(decode_project_dir("no-such-dir-anywhere-zzz"))


class TestSearchAndTags(Fixture):
    def titles(self, q):
        return sorted(r["tool"] for r in self.index.search(q))

    def test_full_text_across_tools(self):
        self.assertEqual(self.titles("kafka"), ["claude"])
        self.assertEqual(self.titles("redis password"), ["codex"])
        self.assertEqual(self.titles("terraform"), ["cursor"])
        self.assertEqual(self.titles("nothing-matches-this"), [])

    def test_filters(self):
        self.assertEqual(self.titles("tool:codex"), ["codex"])
        self.assertEqual(self.titles("folder:my-app"), ["claude", "codex", "cursor"])
        self.assertEqual(self.titles("before:2026-01-02"), ["claude"])
        self.assertEqual(self.titles("after:2026-01-03"), ["codex", "cursor"])  # cursor has no timestamps: uses file mtime

    def test_suggested_tags_include_tool_folder_and_ticket(self):
        r = self.index.search("kafka")[0]
        for t in ("claude", "my-app", "eo-123"):
            self.assertIn(t, r["suggested"])
        self.assertEqual(self.titles("tag:eo-123"), ["claude"])

    def test_manual_tags_persist_and_filter(self):
        key = "codex:" + CODEX_ID
        self.index.tags.update(key, add=["Secrets Rotation"])
        self.assertEqual(self.titles("tag:secrets-rotation"), ["codex"])
        again = Index(self.index.tags.dir, env=self.index.env)  # new process, same data dir
        self.assertEqual(again.tags.tags[key], ["secrets-rotation"])

    def test_dismissed_suggestion_is_hidden_and_not_searchable(self):
        key = "claude:" + CLAUDE_ID
        self.index.tags.update(key, dismiss=["eo-123"])
        self.assertNotIn("eo-123", self.index.search("kafka")[0]["suggested"])
        self.assertEqual(self.titles("tag:eo-123"), [])

    def test_normalize_and_parse(self):
        self.assertEqual(normalize_tag("  Hello World! "), "hello-world")
        q = parse_query('"two words" tag:a tool:codex foo')
        self.assertEqual((q["terms"], q["tag"], q["tool"]), (["two words", "foo"], ["a"], ["codex"]))


class TestServer(Fixture):
    def setUp(self):
        super().setUp()
        self.srv = make_server(self.index, 0)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.port}"

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()

    def get(self, path, host=None):
        req = urllib.request.Request(self.base + path, headers={"Host": host} if host else {})
        return urllib.request.urlopen(req)

    def test_api_and_page(self):
        data = json.load(self.get("/api/sessions?q=kafka"))
        self.assertEqual(len(data["sessions"]), 1)
        self.assertIn(b"Session Hub", self.get("/").read())
        conv = json.load(self.get("/api/session?key=codex:" + CODEX_ID))
        self.assertEqual([m["role"] for m in conv["messages"]], ["user", "assistant"])

    def test_rejects_foreign_host_header(self):
        with self.assertRaises(urllib.error.HTTPError) as c:
            self.get("/api/sessions", host="evil.example.com")
        self.assertEqual(c.exception.code, 403)

    def test_tag_post_roundtrip_and_csrf_guards(self):
        body = json.dumps({"key": "cursor:" + CURSOR_ID, "add": ["Infra"]}).encode()
        ok = urllib.request.Request(self.base + "/api/tags", body, {"Content-Type": "application/json"})
        self.assertEqual(json.load(urllib.request.urlopen(ok))["tags"], ["infra"])
        for headers in ({"Content-Type": "text/plain"},
                        {"Content-Type": "application/json", "Origin": "http://evil.example.com"}):
            with self.assertRaises(urllib.error.HTTPError):
                urllib.request.urlopen(urllib.request.Request(self.base + "/api/tags", body, headers))


if __name__ == "__main__":
    unittest.main()
