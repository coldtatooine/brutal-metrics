// Unit tests of mods/agent-metrics/model.js (pure logic). Run: node --test tests/*.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const M = await import(pathToFileURL(join(dirname(fileURLToPath(import.meta.url)), "..", "mods", "agent-metrics", "model.js")).href);

test("fmt scales k, M and B", () => {
  assert.equal(M.fmt(950), "950");
  assert.equal(M.fmt(12_400), "12k");
  assert.equal(M.fmt(1_250_000), "1.3M");
  assert.equal(M.fmt(2_000_000_000), "2.0B");
});

test("window is inferred: over 200k means 1M; a reported window wins", () => {
  assert.equal(M.winOf({ ctx: 150_000 }), 200_000);
  assert.equal(M.winOf({ ctx: 250_000 }), 1_000_000);
  assert.equal(M.winOf({ ctx: 10, window: 400_000 }), 400_000);
});

test("kindOfApp and isCodex", () => {
  assert.equal(M.kindOfApp("claude-code"), "claude");
  assert.equal(M.kindOfApp("codex"), "codex");
  assert.equal(M.kindOfApp("grok"), "grok");
  assert.equal(M.kindOfApp("pi"), null);
  assert.equal(M.isCodex({ agent: "codex" }), true);
  assert.equal(M.isCodex({}), false);
});

test("account names", () => {
  assert.equal(M.acctName({ kind: "login", email: "a@b.c" }), "a@b.c");
  assert.equal(M.acctName({ kind: "env", label: "API KEY" }), "API KEY");
  assert.equal(M.acctKey(null), "?");
});

test("turnOf maps the turn object to a session-shaped usage", () => {
  const s = { turn: { in: 1, out: 2, cr: 3, cw: 4, by: { m: [1] } } };
  assert.deepEqual(M.turnOf(s), { in: 1, out: 2, cache_read: 3, cache_write: 4, by_model: { m: [1] } });
  const bare = { in: 9 };
  assert.equal(M.turnOf(bare), bare);
});

test("turnsLeft: null when not growing, else turns until the window is full", () => {
  assert.equal(M.turnsLeft({ hist: [10, 10, 10], ctx: 10 }), null);
  assert.equal(M.turnsLeft({ hist: [1000] , ctx: 1000 }), null);
  // grows 10k a turn, 100k used of 200k: 10 turns left
  assert.equal(M.turnsLeft({ hist: [80_000, 90_000, 100_000], ctx: 100_000 }), 10);
});

test("age", () => {
  assert.equal(M.age(10_000), "now");
  assert.equal(M.age(5 * 60_000), "5m");
  assert.equal(M.age(2 * 3_600_000), "2h");
  assert.equal(M.age(3 * 86_400_000), "3d");
});

test("normPath drops the WSL prefix, trailing slash and case", () => {
  assert.equal(M.normPath(String.raw`\\wsl.localhost\Ubuntu\home\Ale\proj` + "\\"), "/home/ale/proj");
  assert.equal(M.normPath(null), "");
});

test("cost: a family fallback is an estimate, a known model is not", () => {
  const known = M.costOf({ "claude-sonnet-5-5": [1_000_000, 0, 0, 0, 0] });
  assert.equal(known.usd, 2);
  assert.equal(known.estimated, false);
  const unknown = M.costOf({ "claude-sonnet-9-9": [1_000_000, 0, 0, 0, 0] });
  assert.equal(unknown.estimated, true);
  assert.equal(M.moneyOf(1.2, true), "~$1.20");
  assert.equal(M.moneyOf(120, false), "$120");
});

// ---- matchSessions ----
const ctx = (over = {}) => ({ created: {}, titleOf: () => null, folderOf: () => "", kinds: {}, ...over });

test("match by title and folder, ahead of a newer session elsewhere", () => {
  const sessions = [
    { session: "s1", title: "Fix login", cwd: "/home/ale/a", mtime: 1, started: 0 },
    { session: "s2", title: "Fix login", cwd: "/home/ale/b", mtime: 9, started: 0 },
  ];
  const out = M.matchSessions(sessions, [{ address: "t1", depth: 0 }], ctx({ titleOf: () => "Fix login", folderOf: () => "/home/ale/a" }));
  assert.equal(out.t1.session, "s1");
});

test("a Claude session never goes to a Codex terminal", () => {
  const sessions = [{ session: "s1", title: "x", cwd: "/p", mtime: 1, started: 0 }];
  const out = M.matchSessions(sessions, [{ address: "t1", depth: 0 }], ctx({ titleOf: () => "x", folderOf: () => "/p", kinds: { t1: "codex" } }));
  assert.deepEqual(out, {});
});

test("terminals started together pair with sessions in order of start", () => {
  const sessions = [
    { session: "a", title: "", cwd: "/x", started: 1000, mtime: 1 },
    { session: "b", title: "", cwd: "/x", started: 2000, mtime: 1 },
  ];
  const list = [{ address: "t2", depth: 0 }, { address: "t1", depth: 0 }];
  const out = M.matchSessions(sessions, list, ctx({ created: { t1: 900, t2: 1900 } }));
  assert.equal(out.t1.session, "a");
  assert.equal(out.t2.session, "b");
});

test("last resort: the newest unused session in the same folder", () => {
  const sessions = [
    { session: "old", cwd: "/p", mtime: 1, started: 0 },
    { session: "new", cwd: "/p", mtime: 5, started: 0 },
  ];
  const out = M.matchSessions(sessions, [{ address: "t1", depth: 0 }], ctx({ folderOf: () => "/p" }));
  assert.equal(out.t1.session, "new");
});

test("kindInfo: every agent kind has a name and a logo that exists", async () => {
  const fs = await import("node:fs");
  const path = await import("node:path");
  const root = path.resolve(import.meta.dirname, "..");
  for (const kind of ["claude", "codex", "grok", "antigravity"]) {
    const k = M.kindInfo(kind);
    assert.ok(k.name, kind);
    assert.ok(fs.existsSync(path.join(root, k.icon.replace(/^mods\//, "mods/"))), `${kind} logo file ${k.icon}`);
  }
  assert.equal(M.kindInfo("claude").tint, null);   // own colors: drawn as an image
  assert.ok(M.kindInfo("grok").tint);              // one color (currentColor): drawn as a tinted svg
  assert.equal(M.kindOfApp("antigravity"), "antigravity");
  assert.equal(M.kindOfApp("agy"), "antigravity");
  assert.equal(M.kindInfo(null), null);
  assert.equal(M.kindInfo("pi"), null);
});

test("sessionCost: the agent's own cost, the Claude table, or none", () => {
  assert.deepEqual(M.sessionCost({ agent: "grok", cost_usd: 0.5, by_model: {} }), { usd: 0.5, estimated: false });
  assert.equal(M.sessionCost({ agent: "codex", by_model: {} }), null);
  assert.equal(M.sessionCost({ agent: "antigravity", by_model: {} }), null);
  assert.equal(M.sessionCost({ agent: "claude", by_model: { "claude-sonnet-5-5": [1_000_000, 0, 0, 0, 0] } }).estimated, false);
  assert.equal(M.sessionCost(null), null);
});
