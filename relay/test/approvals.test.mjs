import test from "node:test";
import assert from "node:assert/strict";

globalThis.WebSocketRequestResponsePair ??= class {};
const { Account } = await import("../src/account.js");
const { cleanEvent, CODE_TOOLS } = await import("../src/odie.js");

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

test("a proposed email waits for Approve, then sends once", async () => {
  const google = fakeGoogle();
  const { app, dev, call, tools } = await setup();
  const r = await tools.askToSend({ draft_id: "d1" });
  assert.equal(r.waiting_for_approval, true);
  assert.ok(!google.some((c) => c.url.includes("/send")), "nothing is sent yet");

  assert.equal((await call("GET", "/api/approvals", dev)).status, 403, "the round device can't approve");
  const [item] = await (await call("GET", "/api/approvals", app)).json();
  assert.equal(item.summary, 'Send the email "Game night" to sam@example.com', "the summary comes from Gmail");

  const ok = await (await call("POST", "/api/approvals/" + item.id, app, { approve: true })).json();
  assert.equal(ok.message, "Sent");
  const sends = google.filter((c) => c.url.endsWith("/drafts/send"));
  assert.equal(sends.length, 1);
  assert.deepEqual(JSON.parse(sends[0].body), { id: "d1" });
  assert.equal((await call("POST", "/api/approvals/" + item.id, app, { approve: true })).status, 404, "a second tap does nothing");
});

test("a proposed event can be denied, and bad events never reach the list", async () => {
  const google = fakeGoogle();
  const { app, call, tools } = await setup();
  const start = new Date(Date.now() + 86400_000);
  await tools.askToAddEvent({ title: "Game night\nBcc", start: start.toISOString(), end: new Date(+start + 3600_000).toISOString() });
  const [item] = await (await call("GET", "/api/approvals", app)).json();
  assert.match(item.summary, /^Add "Game night Bcc" to your calendar on /);
  assert.equal((await (await call("POST", "/api/approvals/" + item.id, app, { approve: false })).json()).message, "Cancelled");
  assert.ok(!google.some((c) => c.url.includes("/events")), "denied: nothing added");
  assert.deepEqual(await (await call("GET", "/api/approvals", app)).json(), []);

  await assert.rejects(() => tools.askToSend({ draft_id: "../x" }));
  await assert.rejects(() => tools.askToSend({ draft_id: "gone" }));
  assert.throws(() => cleanEvent({ title: "t", start: "2026-12-21T10:00", end: "2026-12-21T11:00" }), /time zone/);
  assert.throws(() => cleanEvent({ title: "t", start: "2026-12-21T11:00Z", end: "2026-12-21T10:00Z" }), /end after/);
  assert.throws(() => cleanEvent({ title: "t", start: "2099-01-01T10:00Z", end: "2099-01-01T11:00Z" }), /out of range/);
  assert.ok(CODE_TOOLS.askToSend && CODE_TOOLS.askToAddEvent);
});
