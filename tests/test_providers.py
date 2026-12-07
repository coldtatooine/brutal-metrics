"""Tests of the Grok Build and Antigravity providers of mods/agent-metrics/collect.py.

Builds a throwaway home with one synthetic Grok session and one synthetic Antigravity conversation (no real
conversation content), runs the collector as a subprocess through an extra root and checks the numbers.

    python -I tests/test_providers.py
"""
import json, os, sqlite3, subprocess, sys, tempfile, unittest
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
COLLECT = os.path.join(HERE, "..", "mods", "agent-metrics", "collect.py")
GID, AID, CWD = "01a00000-0000-7000-8000-000000000001", "2b000000-0000-4000-8000-000000000002", "F:/work/proj"
T0 = 1_700_000_000_000


def iso(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def write_lines(path, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r, separators=(",", ":")) + "\n")


def write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f)


def grok_usage(i, cached, o, ticks, model="grok-4.7"):
    u = {"inputTokens": i, "outputTokens": o, "totalTokens": i + o, "cachedReadTokens": cached, "cacheCreationTokens": 0,
         "costUsdTicks": ticks}
    return {**u, "modelUsage": {model: dict(u)}}


def build_grok(other, signals=True):
    folder = os.path.join(other, ".grok", "sessions", "F%3A%5Cwork%5Cproj", GID)
    write_json(os.path.join(folder, "summary.json"), {
        "info": {"id": GID, "cwd": "F:\\work\\proj"}, "created_at": iso(T0), "current_model_id": "grok-4.7",
        "generated_title": "Grok title"})
    meta = lambda n: {"eventId": f"e{n}", "agentTimestampMs": T0 + n * 1000}
    write_lines(os.path.join(folder, "updates.jsonl"), [
        {"method": "session/update", "params": {"update": {"sessionUpdate": "user_message_chunk", "content": {"type": "text", "text": '<hc from="t1a orch">check the build</hc>'}}, "_meta": meta(1)}},
        {"method": "session/update", "params": {"update": {"sessionUpdate": "tool_call", "title": "run_terminal_command", "rawInput": {"command": "ls -la"}}, "_meta": meta(2)}},
        {"method": "_x.ai/session/update", "params": {"update": {"sessionUpdate": "turn_completed", "usage": grok_usage(1000, 600, 50, 20_000_000_000)}}},
        {"method": "_x.ai/session/update", "params": {"update": {"sessionUpdate": "turn_completed", "usage": grok_usage(500, 100, 30, 5_000_000_000)}}},
    ])
    if signals:
        write_json(os.path.join(folder, "signals.json"), {"contextTokensUsed": 4200, "contextWindowTokens": 256000})
    with open(os.path.join(other, ".grok", "config.toml"), "w") as f:
        f.write('[mcp_servers.srv]\ncommand = "x"\n')


def build_agy(other):
    home = os.path.join(other, ".gemini", "antigravity-cli")
    logs = os.path.join(home, "brain", AID, ".system_generated", "logs")
    step = lambda i, typ, **kw: {"step_index": i, "type": typ, "created_at": iso(T0 + i * 1000), **kw}
    write_lines(os.path.join(logs, "transcript_full.jsonl"), [
        step(0, "USER_INPUT", source="USER_EXPLICIT", content='<USER_REQUEST>\n<hc from="t2b">look at the logs</hc>\n</USER_REQUEST>'),
        step(1, "PLANNER_RESPONSE", model="gemini-x", input_tokens=1000, cache_read_tokens=0, output_tokens=10,
             tool_calls=[{"name": "read_file", "args": {"Path": "F:\\work\\proj\\a.txt"}}]),
        step(2, "GENERIC", content="result"),
        step(3, "USER_INPUT", source="USER_EXPLICIT", content="second prompt"),
        step(4, "PLANNER_RESPONSE", model="gemini-x", input_tokens=200, cache_read_tokens=900, output_tokens=20,
             tool_calls=[{"name": "run_command", "args": {"CommandLine": "dir"}}]),
    ])
    con = sqlite3.connect(os.path.join(home, "conversation_summaries.db"))
    con.execute("create table conversation_summaries (conversation_id text, title text, workspace_uris text, last_modified_time text, parent_conversation_id text)")
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S+00:00")
    con.execute("insert into conversation_summaries values (?,?,?,?,?)", (AID, "Agy title", '["file:///F:/work/proj"]', now, ""))
    con.execute("insert into conversation_summaries values (?,?,?,?,?)", ("child", "Child", '["file:///F:/work/proj"]', now, AID))
    con.commit(); con.close()
    os.makedirs(os.path.join(home, "brain", "child", ".system_generated", "logs"), exist_ok=True)


def run(base, *extra):
    # HOME points at an empty folder: the machine's own agents (a real ~/.grok, ~/.gemini) must not leak in
    home = os.path.join(base, "home"); os.makedirs(home, exist_ok=True)
    env = {k: v for k, v in os.environ.items() if k != "GROK_HOME"}
    env.update(HERDR_METRICS_CACHE=os.path.join(base, "cache.json"), HOME=home, USERPROFILE=home)
    p = subprocess.run([sys.executable, "-I", COLLECT, *extra, os.path.join(base, "other", ".claude")], capture_output=True, text=True, env=env, timeout=60)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout), p.stderr


class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = self.tmp.name
        os.makedirs(os.path.join(self.base, "other", ".claude"))

    def tearDown(self):
        self.tmp.cleanup()

    def by_agent(self, out, agent):
        found = [s for s in out["sessions"] if s["agent"] == agent]
        self.assertEqual(len(found), 1, agent)
        return found[0]

    def test_grok_totals_cost_and_signals(self):
        build_grok(os.path.join(self.base, "other"))
        out, err = run(self.base)
        s = self.by_agent(out, "grok")
        # inputTokens includes the cached part: 1000-600 and 500-100 are the uncached input
        self.assertEqual((s["in"], s["out"], s["cache_read"], s["cache_write"]), (800, 80, 700, 0))
        self.assertEqual((s["turn"]["in"], s["turn"]["out"], s["turn"]["cr"]), (400, 30, 100))
        self.assertEqual(s["turns"], 2)
        self.assertEqual(s["tools"], 1)
        self.assertEqual(s["tool"], "run_terminal_command ls -la")
        self.assertAlmostEqual(s["cost_usd"], 2.5)  # 25e9 ticks, 1e10 per dollar
        self.assertEqual((s["ctx"], s["window"]), (4200, 256000))
        self.assertEqual((s["model"], s["title"], s["cwd"]), ("grok-4.7", "Grok title", "F:\\work\\proj"))
        self.assertEqual(s["by_model"], {"grok-4.7": [800, 80, 700, 0]})
        self.assertEqual(s["config"]["mcp"], ["grok:srv"])
        self.assertEqual(err, "")

    def test_grok_without_signals_invents_no_context(self):
        build_grok(os.path.join(self.base, "other"), signals=False)
        s = self.by_agent(run(self.base)[0], "grok")
        self.assertEqual((s["ctx"], s["window"]), (0, None))
        self.assertEqual(s["in"], 800)

    def test_grok_hc_event_and_incremental_run(self):
        build_grok(os.path.join(self.base, "other"))
        first, _ = run(self.base)
        self.assertEqual([(e["from"], e["from_name"], e["summary"], e["to_session"]) for e in first["events"]], [("t1a", "orch", "check the build", GID)])
        second, _ = run(self.base)
        s1, s2 = self.by_agent(first, "grok"), self.by_agent(second, "grok")
        self.assertEqual((s1["in"], s1["cost_usd"], s1["turns"]), (s2["in"], s2["cost_usd"], s2["turns"]))
        self.assertEqual(len(second["events"]), len(first["events"]))

    def test_antigravity_totals_and_subagent_skipped(self):
        build_agy(os.path.join(self.base, "other"))
        out, err = run(self.base)
        s = self.by_agent(out, "antigravity")  # the child conversation (a sub-agent) is not listed
        self.assertEqual((s["in"], s["out"], s["cache_read"]), (1200, 30, 900))   # input and cache read are separate
        self.assertEqual((s["turn"]["in"], s["turn"]["out"], s["turn"]["cr"]), (200, 20, 900))  # since the last prompt
        self.assertEqual((s["turns"], s["tools"]), (2, 2))
        self.assertEqual(s["tool"], "run_command dir")
        self.assertEqual((s["ctx"], s["base"], s["hist"]), (1100, 1000, [1000, 1100]))
        self.assertEqual((s["model"], s["title"], s["cwd"]), ("gemini-x", "Agy title", "F:/work/proj"))
        self.assertNotIn("cost_usd", s)
        self.assertEqual(err, "")

    def test_antigravity_hc_event(self):
        build_agy(os.path.join(self.base, "other"))
        out, _ = run(self.base)
        self.assertEqual([(e["from"], e["summary"], e["to_session"]) for e in out["events"]], [("t2b", "look at the logs", AID)])

    def test_missing_homes_cost_nothing(self):
        out, err = run(self.base)
        self.assertEqual([s["agent"] for s in out["sessions"]], [])
        self.assertEqual(err, "")


if __name__ == "__main__":
    unittest.main()
