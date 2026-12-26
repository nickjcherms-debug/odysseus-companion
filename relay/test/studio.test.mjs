import test from "node:test";
import assert from "node:assert/strict";

globalThis.WebSocketRequestResponsePair ??= class {};
const { Account } = await import("../src/account.js");

function fakeCtx() {
  const m = new Map();
  let alarms = 0;
  return {
    get alarms() { return alarms; },
    setWebSocketAutoResponse() {},
    getWebSockets: () => [],
    storage: {
      get: async (k) => structuredClone(m.get(k)),
      put: async (k, v) => (typeof k === "object" ? Object.entries(k).forEach(([a, b]) => m.set(a, structuredClone(b))) : m.set(k, structuredClone(v))),
      delete: async (k) => [].concat(k).forEach((x) => m.delete(x)),
      list: async ({ prefix, reverse, limit }) => {
        let keys = [...m.keys()].filter((k) => k.startsWith(prefix)).sort();
        if (reverse) keys.reverse();
        return new Map(keys.slice(0, limit ?? keys.length).map((k) => [k, structuredClone(m.get(k))]));
      },
      getAlarm: async () => (alarms ? Date.now() + 1000 : null),
      setAlarm: async () => { alarms++; },
    },
  };
}
const AI = { run: async (_, { text }) => {
  const v = new Array(32).fill(0);
  for (const w of text[0].toLowerCase().match(/[a-z]+/g) || []) v[[...w].reduce((h, c) => (h * 31 + c.charCodeAt(0)) % 32, 0)]++;
  return { data: [v] };
} };

async function setup({ member } = {}) {
  const ctx = fakeCtx();
  const a = new Account(ctx, { AI });
  if (member) await a.store.put("member", member);
  const app = await a.issue("session", "Desktop");
  const dev = await a.issue("device", "Morpheus");
  const call = async (method, path, body, token = app) => {
    const r = await a.fetch(new Request("https://odie.test" + path, {
      method, headers: { Authorization: "Bearer " + token }, body: body === undefined ? undefined : JSON.stringify(body) }));
    return { status: r.status, body: await r.json() };
  };
  return { ctx, a, dev, call };
}

test("memories added in one go are kept, searchable and synced once", async () => {
  const { ctx, call } = await setup();
  const r = await call("POST", "/api/memory", { texts: ["Kat likes mystery novels", "Kat likes mystery novels a lot", "The PC has a B550 board"] });
  assert.deepEqual(r, { status: 200, body: { added: 3 } });
  assert.equal(ctx.alarms, 1);
  const { body } = await call("POST", "/api/memory/search", { query: "PC board" });
  assert.match(body.items[0].text, /B550/);
  assert.deepEqual(Object.keys(body.items[0]).sort(), ["id", "kind", "text"]);
});

test("bad memory requests change nothing", async () => {
  const { call } = await setup();
  for (const texts of [undefined, [], "x", [""], [1], ["x".repeat(2001)], new Array(101).fill("a")]) {
    assert.equal((await call("POST", "/api/memory", { texts })).status, 400);
  }
  assert.equal((await call("POST", "/api/memory/search", { query: "" })).status, 400);
  assert.equal((await call("GET", "/api/memory")).body.items.length, 0);
});

test("a Studio card is decided once, without Google, and reaches the PC once", async () => {
  const { call } = await setup();
  const id = "ab".repeat(8);
  assert.equal((await call("POST", "/api/studio/approvals", { id, title: "Try the repo", details: "everything it does" })).status, 200);
  const [item] = (await call("GET", "/api/approvals")).body;
  assert.deepEqual([item.id, item.kind, item.summary, item.details], [id, "studio", "Try the repo", "everything it does"]);
  assert.equal((await call("POST", "/api/approvals/" + id, { approve: true })).status, 200);
  assert.equal((await call("POST", "/api/approvals/" + id, { approve: true })).status, 404);
  assert.deepEqual((await call("GET", "/api/studio/decisions")).body, [{ id, approve: true }]);
  assert.deepEqual((await call("GET", "/api/studio/decisions")).body, []);
});

test("a card handled on the PC leaves the phone, and nothing else does", async () => {
  const { a, call } = await setup();
  await a.propose({ kind: "send", draft_id: "d", summary: "Send it" });
  const [mail] = (await call("GET", "/api/approvals")).body;
  const id = "cd".repeat(8);
  await call("POST", "/api/studio/approvals", { id, title: "t", details: "d" });
  await call("DELETE", "/api/studio/approvals/" + id);
  await call("DELETE", "/api/studio/approvals/" + mail.id);
  assert.deepEqual((await call("GET", "/api/approvals")).body.map((x) => x.id), [mail.id]);
});

test("a card can't take over another one or be oversized", async () => {
  const { a, call } = await setup();
  await a.propose({ kind: "send", draft_id: "d", summary: "Send it" });
  const [mail] = (await call("GET", "/api/approvals")).body;
  assert.equal((await call("POST", "/api/studio/approvals", { id: mail.id, title: "t", details: "d" })).status, 400);
  for (const bad of [{ id: "x", title: "t", details: "" }, { id: "ab".repeat(8), title: "", details: "" },
    { id: "ab".repeat(8), title: "t", details: "x".repeat(20001) }]) {
    assert.equal((await call("POST", "/api/studio/approvals", bad)).status, 400);
  }
});

test("Studio spend counts toward the month", async () => {
  const { call } = await setup();
  assert.equal((await call("POST", "/api/studio/spend", { cost_usd: 0.25 })).body.months[0].cost_usd, 0.25);
  for (const cost_usd of [-1, 21, "1", null]) assert.equal((await call("POST", "/api/studio/spend", { cost_usd })).status, 400);
});

test("family members and the round device can't use Studio, but members keep their own memory", async () => {
  const m = await setup({ member: { id: "m1" } });
  for (const [method, path] of [["POST", "/api/studio/approvals"], ["GET", "/api/studio/decisions"], ["POST", "/api/studio/spend"], ["DELETE", "/api/studio/approvals/x"]]) {
    assert.equal((await m.call(method, path, method === "POST" ? {} : undefined)).status, 403);
  }
  assert.equal((await m.call("POST", "/api/memory", { texts: ["mine"] })).status, 200);
  const o = await setup();
  assert.equal((await o.call("GET", "/api/studio/decisions", undefined, o.dev)).status, 403);
  assert.equal((await o.call("POST", "/api/memory", { texts: ["x"] }, o.dev)).status, 403);
});

test("restarting the PC app clears only Studio's cards, and they never crowd out Morpheus's", async () => {
  const { a, call } = await setup();
  await a.propose({ kind: "send", draft_id: "d", summary: "Send it" });
  const card = (i) => call("POST", "/api/studio/approvals", { id: i.toString(16).padStart(16, "0"), title: "t", details: "d" });
  for (let i = 0; i < 10; i++) assert.equal((await card(i)).status, 200);
  assert.equal((await card(10)).status, 409);
  await call("POST", "/api/approvals/" + "0".repeat(16), { approve: true });
  await call("DELETE", "/api/studio/approvals");
  assert.deepEqual((await call("GET", "/api/approvals")).body.map((x) => x.kind), ["send"]);
  assert.deepEqual((await call("GET", "/api/studio/decisions")).body, []);
});

test("one fact replaces a near copy, and long or multi-line memories survive the Drive file", async () => {
  const { a, call } = await setup();
  await call("POST", "/api/memory", { texts: ["Kat likes mystery novels"] });
  await call("POST", "/api/memory", { texts: ["Kat likes mystery novels"] });
  await call("POST", "/api/memory", { texts: ["first\n  second " + "word ".repeat(300)] });
  const { items } = (await call("GET", "/api/memory")).body;
  assert.equal(items.length, 2);
  const { renderMemoryFile, parseMemoryFile, diffMemories } = await import("../src/odie.js");
  assert.deepEqual(diffMemories(items, parseMemoryFile(renderMemoryFile("fact", items))), { add: [], remove: [] });
  assert.ok(a);
});
