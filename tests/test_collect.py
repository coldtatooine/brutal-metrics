"""Characterization test of mods/agent-metrics/collect.py.

Builds a throwaway home with one Claude Code session and one Codex thread (both synthetic, no real
conversation), runs the collector as a subprocess and compares its JSON with
tests/fixtures/collect_golden.json. The golden file was recorded from the collector BEFORE the provider
refactor, so a pass means the refactor did not change what the mod receives.

    python -I tests/test_collect.py            # run
    python -I tests/test_collect.py --update   # re-record the golden file (only for an intended output change)

The fixture is read through an extra root (not the native ~/.claude), so it needs no /proc and runs on
Windows too.
"""
import json, os, subprocess, sys, tempfile, time, unittest
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
COLLECT = os.path.join(HERE, "..", "mods", "agent-metrics", "collect.py")
GOLDEN = os.path.join(HERE, "fixtures", "collect_golden.json")
SID, CODEX_ID, CWD = "11111111-2222-3333-4444-555555555555", "99999999-aaaa-bbbb-cccc-dddddddddddd", "/work/proj"


def iso(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def write_lines(path, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r, separators=(",", ":")) + "\n")


def build(base):
    root = os.path.join(base, "other", ".claude")
    codex = os.path.join(base, "other", ".codex")
    t0 = 1_700_000_000_000
    os.makedirs(os.path.join(root, "sessions"), exist_ok=True)
    with open(os.path.join(root, "sessions", "4242.json"), "w") as f:
        json.dump({"pid": 4242, "sessionId": SID, "cwd": CWD, "startedAt": t0}, f)
    with open(os.path.join(root, "settings.json"), "w") as f:
        json.dump({"enabledPlugins": {"a@m": True, "b@m": False},
                   "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "x"}]}]}}, f)
    with open(os.path.join(base, "other", ".claude.json"), "w") as f:
        json.dump({"mcpServers": {"srv": {}}, "oauthAccount": {"emailAddress": "dev@example.test", "organizationName": "ORG"}}, f)

    def usage(i, o, cr, cw):
        return {"input_tokens": i, "output_tokens": o, "cache_read_input_tokens": cr, "cache_creation_input_tokens": cw}

    tool = {"type": "tool_use", "name": "Edit", "input": {"file_path": "/work/proj/main.js"}}
    write_lines(os.path.join(root, "projects", "-work-proj", SID + ".jsonl"), [
        {"type": "ai-title", "aiTitle": "Fix the thing"},
        {"type": "user", "uuid": "u1", "timestamp": iso(t0 + 1000), "message": {"role": "user", "content": "hello"}},
        {"type": "assistant", "message": {"id": "m1", "model": "claude-sonnet-5-5", "content": [tool], "usage": usage(10, 5, 100, 20)}},
        {"type": "assistant", "message": {"id": "m1", "model": "claude-sonnet-5-5", "content": [tool], "usage": usage(10, 9, 100, 20)}},
        {"type": "user", "uuid": "u2", "timestamp": iso(t0 + 2000), "message": {"role": "user", "content": [{"type": "tool_result", "content": "ok"}]}},
        {"type": "assistant", "message": {"id": "m2", "model": "claude-sonnet-5-5", "content": [{"type": "text", "text": "done"}], "usage": usage(3, 4, 130, 0)}},
        {"type": "user", "uuid": "u3", "timestamp": iso(t0 + 3000), "message": {"role": "user", "content": '<hc from="t1a orch">please review the diff</hc>'}},
        {"type": "assistant", "message": {"id": "m3", "model": "claude-haiku-5-5", "content": [], "usage": usage(120000, 7, 0, 0)}},
        {"type": "custom-title", "customTitle": "Renamed"},
    ])

    day = time.strftime("%Y/%m/%d", time.localtime())
    rollout = os.path.join(codex, "sessions", day, "rollout-2026-01-01T00-00-00-" + CODEX_ID + ".jsonl")

    def tc(i, cached, o, tot):
        return {"type": "event_msg", "payload": {"type": "token_count", "info": {
            "total_token_usage": {"input_tokens": tot[0], "cached_input_tokens": tot[1], "output_tokens": tot[2]},
            "last_token_usage": {"input_tokens": i, "cached_input_tokens": cached, "output_tokens": o, "total_tokens": i + o},
            "model_context_window": 258400},
            "rate_limits": {"plan_type": "plus", "primary": {"used_percent": 12.5, "window_minutes": 300, "resets_at": 1}}}}

    write_lines(rollout, [
        {"type": "session_meta", "timestamp": iso(t0), "payload": {"id": CODEX_ID, "cwd": CWD, "timestamp": iso(t0)}},
        {"type": "turn_context", "payload": {"model": "gpt-5.5"}},
        {"type": "event_msg", "payload": {"type": "task_started", "model_context_window": 258400}},
        tc(1000, 400, 50, (1000, 400, 50)),
        {"type": "response_item", "payload": {"type": "function_call", "name": "shell", "arguments": json.dumps({"command": ["ls", "-la"]})}},
        {"type": "event_msg", "payload": {"type": "task_started", "model_context_window": 258400}},
        {"type": "response_item", "timestamp": iso(t0 + 5000), "payload": {"type": "message", "role": "user", "id": "r1",
         "content": [{"type": "input_text", "text": '<hc from="t2b" >ping from peer</hc>'}]}},
        tc(2000, 1500, 70, (3000, 1900, 120)),
    ])
    with open(os.path.join(codex, "session_index.jsonl"), "w") as f:
        f.write(json.dumps({"id": CODEX_ID, "thread_name": "Codex thread"}) + "\n")
    with open(os.path.join(codex, "config.toml"), "w") as f:
        f.write('[mcp_servers.docs]\ncommand = "x"\n[plugins.p1]\nenabled = true\n')
    return root


def scrub(o, base):
    """Replace the throwaway folder in every string, whatever its separators, so the golden file is machine-independent."""
    if isinstance(o, dict):
        return {k: scrub(v, base) for k, v in o.items()}
    if isinstance(o, list):
        return [scrub(v, base) for v in o]
    if isinstance(o, str):
        for form in {base, base.replace("\\", "/")}:
            o = o.replace(form, "<BASE>")
        return o.replace("\\", "/")
    return o


def run(extra_args=()):
    with tempfile.TemporaryDirectory() as base:
        root = build(base)
        home = os.path.join(base, "home")
        os.makedirs(home)
        env = dict(os.environ, HOME=home, USERPROFILE=home, HERDR_METRICS_CACHE=os.path.join(base, "cache.json"))
        out = subprocess.run([sys.executable, "-I", COLLECT, *extra_args, root], env=env, capture_output=True, text=True, check=True)
        data = json.loads(out.stdout)
        data.pop("now")
        for s in data["sessions"]:
            s.pop("mtime")  # file times of the throwaway files
        return scrub(data, base), env, root


class CollectGolden(unittest.TestCase):
    def test_output_matches_golden(self):
        got, _, _ = run()
        with open(GOLDEN, encoding="utf-8") as f:
            want = json.load(f)
        self.assertEqual(got, want)

    def test_second_run_reads_nothing_twice(self):
        # an unchanged transcript must give the same totals on the next run (incremental offsets)
        with tempfile.TemporaryDirectory() as base:
            root = build(base)
            home = os.path.join(base, "home")
            os.makedirs(home)
            env = dict(os.environ, HOME=home, USERPROFILE=home, HERDR_METRICS_CACHE=os.path.join(base, "cache.json"))
            cmd = [sys.executable, "-I", COLLECT, root]
            a = json.loads(subprocess.run(cmd, env=env, capture_output=True, text=True, check=True).stdout)
            b = json.loads(subprocess.run(cmd, env=env, capture_output=True, text=True, check=True).stdout)
            for r in (a, b):
                r.pop("now")
                for s in r["sessions"]:
                    s.pop("mtime")
            self.assertEqual(a["sessions"], b["sessions"])
            self.assertEqual(a["events"], b["events"])

    def test_since_cursor_filters_events(self):
        got, _, _ = run(("--since", "1"))
        self.assertEqual([e["seq"] for e in got["events"]], [2])


if __name__ == "__main__":
    if "--update" in sys.argv:
        sys.argv.remove("--update")
        data, _, _ = run()
        os.makedirs(os.path.dirname(GOLDEN), exist_ok=True)
        with open(GOLDEN, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1, sort_keys=True)
            f.write("\n")
        print("golden written:", GOLDEN)
    else:
        unittest.main()
