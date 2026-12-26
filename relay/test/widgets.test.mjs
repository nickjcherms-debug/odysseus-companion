import test from "node:test";
import assert from "node:assert/strict";

globalThis.WebSocketRequestResponsePair ??= class {};
const { Account } = await import("../src/account.js");
const { cleanWidget } = await import("../src/odie.js");

function fakeCtx() {
  const m = new Map();
  return {
    setWebSocketAutoResponse() {}, getWebSockets: () => [],
    storage: {
      get: async (k) => structuredClone(m.get(k)),
      put: async (k, v) => (typeof k === "object" ? Object.entries(k).forEach(([a, b]) => m.set(a, structuredClone(b))) : m.set(k, structuredClone(v))),
      delete: async (k) => [].concat(k).forEach((x) => m.delete(x)),
      list: async () => new Map(), getAlarm: async () => null, setAlarm: async () => {},
    },
  };
}

// Google, as far as these calls go: records what Morpheus asks for.
function fakeGoogle() {
  const calls = [];
  globalThis.fetch = async (url, init = {}) => {
    const u = String(url);
    calls.push({ method: init.method || "GET", url: u, body: init.body });
    if (u.includes("oauth2.googleapis.com/token")) return Response.json({ access_token: "a", expires_in: 3600 });
    if (u.includes("/drafts/d1?")) return Response.json({ message: { payload: { headers: [{ name: "To", value: "sam@example.com" }, { name: "Subject", value: "Game night" }] } } });
    if (u.includes("/drafts/")) return new Response("not found", { status: 404 });
    return Response.json({ id: "x" });
  };
  return calls;
}

async function setup() {
  const a = new Account(fakeCtx(), { GOOGLE_CLIENT_ID: "i", GOOGLE_CLIENT_SECRET: "s" });
  await a.store.put("google", { email: "me@example.com", refresh_token: "r" });
  const app = await a.issue("session", "Phone");
  const dev = await a.issue("device", "Morpheus");
  const call = (method, path, token, body) => a.fetch(new Request("https://odie.test" + path, {
    method, headers: { Authorization: "Bearer " + token }, body: body ? JSON.stringify(body) : undefined }));
  return { a, app, dev, call, tools: a.codeTools() };
}

test("Morpheus adds a water tracker; taps count up, the round device can't touch it, and Remove uninstalls it", async () => {
  fakeGoogle();
  const { app, dev, call, tools } = await setup();
  const { id } = await tools.makeWidget({ title: "Water", reset: "daily",
    blocks: [{ type: "counter", label: "Cups", goal: 8, unit: "cups" }, { type: "check", label: "Vitamins" }] });
  const [w] = await (await call("GET", "/api/widgets", app)).json();
  assert.equal(w.title, "Water");

  await call("POST", "/api/widgets/" + id, app, { block: 0, op: "inc" });
  await call("POST", "/api/widgets/" + id, app, { block: 0, op: "inc" });
  const after = (await (await call("POST", "/api/widgets/" + id, app, { block: 1, op: "toggle" })).json()).widget;
  assert.deepEqual(after.values, { Cups: 2, Vitamins: true });
  assert.equal((await call("POST", "/api/widgets/" + id, app, { block: 0, op: "toggle" })).status, 400);
  assert.equal((await call("GET", "/api/widgets", dev)).status, 200, "the round screen shows widgets");
  assert.equal((await call("POST", "/api/widgets/" + id, dev, { block: 0, op: "inc" })).status, 200, "and taps them");
  assert.equal((await call("DELETE", "/api/widgets/" + id, dev)).status, 403, "but removes them only by voice or in an app");
  await call("POST", "/api/widgets/" + id, app, { block: 0, op: "dec" });

  // Changing the goal by chat keeps today's count.
  await tools.makeWidget({ replace_id: id, title: "Water", reset: "daily", blocks: [{ type: "counter", label: "Cups", goal: 10 }] });
  const [edited] = await (await call("GET", "/api/widgets", app)).json();
  assert.equal(edited.blocks[0].goal, 10);
  assert.deepEqual(edited.values, { Cups: 2 });

  assert.deepEqual(await (await call("DELETE", "/api/widgets/" + id, app)).json(), { removed: true, title: "Water" });
  assert.deepEqual(await (await call("GET", "/api/widgets", app)).json(), []);
});

test("daily widgets start fresh each day", async () => {
  fakeGoogle();
  const { a, app, call, tools } = await setup();
  const { id } = await tools.makeWidget({ title: "Laps", reset: "daily", blocks: [{ type: "counter", label: "Laps" }] });
  await call("POST", "/api/widgets/" + id, app, { block: 0, op: "inc" });
  const list = await a.store.get("widgets");
  list[0].day = "2000-01-01";
  await a.store.put("widgets", list);
  const [w] = await (await call("GET", "/api/widgets", app)).json();
  assert.deepEqual(w.values, {});
});

test("widget descriptions are checked before they're saved", () => {
  assert.throws(() => cleanWidget({ title: "x", blocks: [] }), /1 to 12 blocks/);
  assert.throws(() => cleanWidget({ title: "x", blocks: [{ type: "script", code: "fetch()" }] }), /unknown block type/);
  assert.throws(() => cleanWidget({ title: "x", blocks: [{ type: "check", label: "A" }, { type: "check", label: "a" }] }), /both called/);
  const w = cleanWidget({ title: "Weather", blocks: [{ type: "live", label: "Now", ask: "weather in Fresno", every_min: 1 }] });
  assert.equal(w.blocks[0].every_min, 60, "refreshes no more than hourly");
});

test("look: Morpheus's shape and color are checked, and only two widgets sit around the face", async () => {
  fakeGoogle();
  const { tools } = await setup();
  const w = cleanWidget({ title: "x", icon: "rocket", color: "#f00", blocks: [{ type: "text", text: "hi" }] });
  assert.deepEqual([w.icon, w.color, w.pin], ["drop", "pink", false]);
  const blocks = [{ type: "counter", label: "n" }];
  await tools.makeWidget({ title: "A", pin: true, icon: "cup", color: "teal", blocks });
  await tools.makeWidget({ title: "B", pin: true, blocks });
  await assert.rejects(tools.makeWidget({ title: "C", pin: true, blocks }), /two widgets are already/);
  const [a] = await tools.listWidgets();
  assert.deepEqual([a.icon, a.color, a.pin], ["cup", "teal", true]);
});

test("\"show my water\" makes the round screen and phone jump to it", async () => {
  fakeGoogle();
  const { a, tools } = await setup();
  const { id } = await tools.makeWidget({ title: "Water", blocks: [{ type: "counter", label: "Cups" }] });
  a.shown = null;
  await tools.showWidget({ id });
  assert.equal(a.shown, id);
  await assert.rejects(tools.showWidget({ id: "nope" }), /no widget/);
});

test("\"add a cup\" by voice changes the count like a tap", async () => {
  fakeGoogle();
  const { tools } = await setup();
  const { id } = await tools.makeWidget({ title: "Water", blocks: [{ type: "counter", label: "Cups", step: 1 }] });
  assert.deepEqual((await tools.tapWidget({ id, block: 0, op: "inc" })).values, { Cups: 1 });
  await assert.rejects(tools.tapWidget({ id, block: 0, op: "ask" }), /op must be/);
});
