import test from "node:test";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";

globalThis.WebSocketRequestResponsePair ??= class {};
const { Account } = await import("./vars.mjs");
const { extractMemories, parseMemoryFile, renderMemoryFile, diffMemories } = await import("../src/odie.js");

function fakeCtx() {
  const m = new Map();
  let alarm = null;
  const ctx = {
    pending: [],
    setWebSocketAutoResponse() {},
    getWebSockets: () => [],
    waitUntil: (p) => ctx.pending.push(p),
    storage: {
      get: async (k) => structuredClone(m.get(k)),
      put: async (k, v) => (typeof k === "object" ? Object.entries(k).forEach(([a, b]) => m.set(a, structuredClone(b))) : m.set(k, structuredClone(v))),
      delete: async (k) => [].concat(k).forEach((x) => m.delete(x)),
      list: async ({ prefix, reverse, limit }) => {
        let keys = [...m.keys()].filter((k) => k.startsWith(prefix)).sort();
        if (reverse) keys.reverse();
        return new Map(keys.slice(0, limit ?? keys.length).map((k) => [k, structuredClone(m.get(k))]));
      },
      getAlarm: async () => alarm,
      setAlarm: async (t) => { alarm = t; },
    },
  };
  return ctx;
}

// Embeddings from word counts, so sentences sharing words come out close.
const AI = {
  run: async (model, input) => {
    const v = new Array(64).fill(0);
    for (const w of input.text[0].toLowerCase().match(/[a-z]+/g) || []) {
      let h = 0;
      for (const c of w) h = (h * 31 + c.charCodeAt(0)) % 64;
      v[h] += 1;
    }
    return { data: [v] };
  },
};

// Claude replies from a queue; a fake Google Drive keeps files in memory.
function fakeWeb(replies) {
  const sent = [];
  const files = new Map();
  let n = 0;
  const md5 = (t) => createHash("md5").update(t).digest("hex");
  globalThis.fetch = async (url, init = {}) => {
    const u = new URL(url);
    const ok = (obj) => new Response(typeof obj === "string" ? obj : JSON.stringify(obj));
    if (u.host === "api.anthropic.com") {
      sent.push(JSON.parse(init.body));
      return ok({ content: [{ type: "text", text: replies.shift() ?? "[neutral] Okay." }], usage: { input_tokens: 10, output_tokens: 5 } });
    }
    if (u.host === "oauth2.googleapis.com") return ok({ access_token: "AT", expires_in: 3600 });
    assert.equal(init.headers.Authorization, "Bearer AT");
    const id = u.pathname.split("/").pop();
    if (init.method === "POST" && u.pathname === "/drive/v3/files") { files.set("f" + ++n, { folder: true }); return ok({ id: "f" + n }); }
    if (init.method === "POST") {
      const parts = init.body.split(/--odie[0-9a-f]+/);
      const meta = JSON.parse(parts[1].split("\r\n\r\n")[1]);
      const content = parts[2].split("\r\n\r\n").slice(1).join("\r\n\r\n").replace(/\r\n$/, "");
      files.set("f" + ++n, { name: meta.name, content });
      return ok({ id: "f" + n, md5Checksum: md5(content) });
    }
    const f = files.get(id);
    if (!f) return new Response("", { status: 404 });
    if (init.method === "PATCH") { f.content = init.body; return ok({ md5Checksum: md5(f.content) }); }
    if (u.searchParams.get("alt") === "media") return ok(f.content);
    return ok({ trashed: false, md5Checksum: f.content == null ? undefined : md5(f.content) });
  };
  return { sent, files, byName: (name) => [...files.values()].find((f) => f.name === name) };
}

const env = { ANTHROPIC_API_KEY: "k", AI, GOOGLE_CLIENT_ID: "c", GOOGLE_CLIENT_SECRET: "s" };
const call = (a, method, path, token, body) => a.fetch(new Request("https://odie.test" + path, {
  method, headers: { Authorization: "Bearer " + token }, body: body === undefined ? undefined : JSON.stringify(body),
}));
const ask = async (a, token, text) => (await call(a, "POST", "/odie/ask", token, { text })).json();

test("remember lines are pulled out of what Morpheus says", () => {
  assert.deepEqual(extractMemories("[happy] Noted!\n[remember] My owner's wife loves romantasy."),
    { text: "[happy] Noted!", facts: ["My owner's wife loves romantasy."] });
});

test("memory files round-trip and edits show up as adds and removes", () => {
  const items = [{ id: "a", text: "Likes tea" }, { id: "b", text: "Plays Commander" }];
  assert.deepEqual(parseMemoryFile(renderMemoryFile("fact", items)), ["Likes tea", "Plays Commander"]);
  assert.deepEqual(diffMemories(items, ["Plays Commander", "Has a Liliana deck"]), { add: ["Has a Liliana deck"], remove: ["a"] });
});

test("Morpheus saves a fact on its own, doesn't say it aloud, and recalls it later", async () => {
  const a = new Account(fakeCtx(), env);
  const t = await a.issue("session", "Phone");
  const web = fakeWeb(["[happy] Nice!\n[remember] My owner's wife loves romantasy novels.", "[neutral] Romantasy."]);
  const r = await ask(a, t, "My wife loves romantasy novels");
  assert.equal(r.text, "Nice!");
  const mem = await (await call(a, "GET", "/api/memory", t)).json();
  assert.deepEqual(mem.items.map((m) => [m.kind, m.text]), [["fact", "My owner's wife loves romantasy novels."]]);
  await ask(a, t, "My wife loves romantasy novels, right?");
  assert.match(web.sent[1].system.map((b) => b.text).join("\n"), /What you remember[\s\S]*wife loves romantasy novels/);
  const hist = (await a.store.get("history")).map((m) => m.content).join(" ");
  assert.doesNotMatch(hist, /\[remember\]/);
});

test("with auto-save off, nothing is remembered", async () => {
  const a = new Account(fakeCtx(), env);
  const t = await a.issue("session", "Phone");
  await call(a, "PUT", "/api/settings", t, { memory_auto: false });
  const web = fakeWeb(["[happy] Ok\n[remember] Something"]);
  assert.equal((await ask(a, t, "hi")).text, "Ok");
  assert.equal((await (await call(a, "GET", "/api/memory", t)).json()).items.length, 0);
  assert.doesNotMatch(web.sent[0].system.map((b) => b.text).join("\n"), /\[remember\]/);
});

test("a repeated fact replaces the older one", async () => {
  const a = new Account(fakeCtx(), env);
  const t = await a.issue("session", "Phone");
  fakeWeb(["[happy] a\n[remember] My owner plays a Liliana demon deck", "[happy] b\n[remember] My owner plays a Liliana demon deck"]);
  await ask(a, t, "one");
  await ask(a, t, "two");
  assert.equal((await (await call(a, "GET", "/api/memory", t)).json()).items.length, 1);
});

test("older conversation is summarized into memory", async () => {
  const ctx = fakeCtx();
  const a = new Account(ctx, env);
  const t = await a.issue("session", "Phone");
  const web = fakeWeb([]);
  for (let i = 0; i < 12; i++) await ask(a, t, `message ${i}`);
  await Promise.all(ctx.pending);
  const items = (await (await call(a, "GET", "/api/memory", t)).json()).items;
  assert.equal(items.length, 1);
  assert.equal(items[0].kind, "summary");
  assert.match(items[0].text, /^\[\d{4}-\d{2}-\d{2}\] /);
  assert.match(web.sent.at(-1).messages[0].content, /Owner: message 0/);
  assert.equal((await a.store.get("history")).length, 12);
});

test("deleting a memory through the API", async () => {
  const a = new Account(fakeCtx(), env);
  const t = await a.issue("session", "Phone");
  fakeWeb([]);
  await a.remember("fact", "Likes tea");
  const [m] = (await (await call(a, "GET", "/api/memory", t)).json()).items;
  await call(a, "DELETE", "/api/memory/" + m.id, t);
  assert.equal((await (await call(a, "GET", "/api/memory", t)).json()).items.length, 0);
});

test("Drive mirror: written, then your edits in Drive come back", async () => {
  const a = new Account(fakeCtx(), env);
  const t = await a.issue("session", "Phone");
  await a.store.put("google", { email: "me@example.com", refresh_token: "R" });
  const web = fakeWeb([]);
  await a.remember("fact", "Likes tea");
  await a.remember("fact", "Plays Commander on Fridays");

  const status = await (await call(a, "POST", "/api/memory/sync", t)).json();
  assert.equal(status.error, "");
  assert.ok(status.last_sync);
  assert.match(web.byName("facts.md").content, /^- Likes tea$/m);
  assert.ok(web.byName("conversation-summaries.md"), "summaries file is made too");

  // You delete one line and add another in Drive.
  web.byName("facts.md").content = renderMemoryFile("fact", [{ text: "Plays Commander on Fridays" }, { text: "Favorite color is teal" }]);
  await call(a, "POST", "/api/memory/sync", t);
  const texts = (await (await call(a, "GET", "/api/memory", t)).json()).items.map((m) => m.text).sort();
  assert.deepEqual(texts, ["Favorite color is teal", "Plays Commander on Fridays"]);

  // A sync with nothing changed doesn't rewrite the files.
  const before = web.byName("facts.md").content;
  await call(a, "POST", "/api/memory/sync", t);
  assert.equal(web.byName("facts.md").content, before);
});

test("a line added in Drive replaces the fact it makes out of date, and lines added together all stay", async () => {
  const asked = [];
  const a = new Account(fakeCtx(), { ...env, AI: { run: async (model, input) => {
    if (!input.messages) return AI.run(model, input);
    asked.push(input.messages[1].content);
    return { response: "1" };
  } } });
  const t = await a.issue("session", "Phone");
  await a.store.put("google", { email: "me@example.com", refresh_token: "R" });
  const web = fakeWeb([]);
  await a.remember("fact", "My room at school is number twelve");
  await call(a, "POST", "/api/memory/sync", t);
  web.byName("facts.md").content = renderMemoryFile("fact", [{ text: "My room at school is number twelve" },
    { text: "My room at school is number thirty" }, { text: "My room at school is number thirty now" }]);
  await call(a, "POST", "/api/memory/sync", t);
  const texts = (await (await call(a, "GET", "/api/memory", t)).json()).items.map((m) => m.text).sort();
  assert.deepEqual(texts, ["My room at school is number thirty", "My room at school is number thirty now"]);
  assert.doesNotMatch(web.byName("facts.md").content, /twelve/, "the file in Drive matches");
  assert.equal(asked.length, 1);
});

test("without Google, sync explains what's needed", async () => {
  const a = new Account(fakeCtx(), env);
  const t = await a.issue("session", "Phone");
  fakeWeb([]);
  const status = await (await call(a, "POST", "/api/memory/sync", t)).json();
  assert.equal(status.connected, false);
  assert.match(status.error, /Sign in with Google/);
});
