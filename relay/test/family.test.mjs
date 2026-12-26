import test from "node:test";
import assert from "node:assert/strict";

globalThis.WebSocketRequestResponsePair ??= class {};
const { Account } = await import("../src/account.js");
const worker = (await import("../src/index.js")).default;

function fakeCtx() {
  const m = new Map();
  let alarm = null;
  return {
    setWebSocketAutoResponse() {},
    getWebSockets: () => [],
    storage: {
      get: async (k) => structuredClone(m.get(k)),
      put: async (k, v) => (typeof k === "object" ? Object.entries(k).forEach(([a, b]) => m.set(a, structuredClone(b))) : m.set(k, structuredClone(v))),
      delete: async (k) => [].concat(k).forEach((x) => m.delete(x)),
      deleteAll: async () => m.clear(),
      list: async ({ prefix, reverse, limit }) => {
        let keys = [...m.keys()].filter((k) => k.startsWith(prefix)).sort();
        if (reverse) keys.reverse();
        return new Map(keys.slice(0, limit ?? keys.length).map((k) => [k, structuredClone(m.get(k))]));
      },
      getAlarm: async () => alarm,
      setAlarm: async (t) => (alarm = t),
      deleteAlarm: async () => (alarm = null),
    },
  };
}

// A Durable Object namespace of Accounts, one per name, like Cloudflare's.
function familyEnv() {
  const objects = new Map();
  const env = { ANTHROPIC_API_KEY: "k", ODIE_OWNER_EMAIL: "me@example.com", GOOGLE_CLIENT_ID: "id", GOOGLE_CLIENT_SECRET: "s" };
  env.ACCOUNTS = {
    idFromName: (n) => n,
    get: (n) => {
      if (!objects.has(n)) objects.set(n, new Account(fakeCtx(), env));
      const a = objects.get(n);
      return { fetch: (req, init) => a.fetch(typeof req === "string" ? new Request(req, init) : req) };
    },
  };
  return { env, objects };
}

const send = (env, method, path, { token, body } = {}) => worker.fetch(new Request("https://odie.test" + path, {
  method, headers: token ? { Authorization: "Bearer " + token } : {}, body: body === undefined ? undefined : JSON.stringify(body),
}), env);

// Runs a Google sign-in for `email` through the owner's object and returns the app token it hands out.
async function signIn(env, email) {
  const verifier = "v".repeat(40) + email;
  const challenge = [...new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier)))]
    .map((b) => b.toString(16).padStart(2, "0")).join("");
  const start = await send(env, "GET", `/auth/google/start?challenge=${challenge}&name=Phone`);
  const state = new URL(start.headers.get("location")).searchParams.get("state");
  const payload = btoa(JSON.stringify({ email, email_verified: true })).replace(/=+$/, "");
  const realFetch = globalThis.fetch;
  globalThis.fetch = async () => new Response(JSON.stringify({ id_token: `x.${payload}.y`, refresh_token: "r", scope: "s" }));
  const page = await (await send(env, "GET", `/auth/google/callback?state=${state}&code=c`)).text();
  globalThis.fetch = realFetch;
  const got = await send(env, "POST", "/auth/token", { body: { verifier } });
  return { page, token: got.status === 200 ? (await got.json()).token : null };
}

test("the owner invites family; each gets a private Morpheus with the owner's limit", async () => {
  const { env, objects } = familyEnv();
  const owner = (await signIn(env, "me@example.com")).token;
  assert.ok(owner && !owner.includes("."));

  const stranger = await signIn(env, "someone@example.com");
  assert.equal(stranger.token, null);
  assert.match(stranger.page, /hasn't been invited/);

  const bad = await send(env, "PUT", "/api/members", { token: owner, body: { email: "nope" } });
  assert.equal(bad.status, 400);
  const added = await (await send(env, "PUT", "/api/members", { token: owner, body: { email: "Wife@Example.com", name: "Sam", cap_usd: 3 } })).json();
  assert.equal(added.email, "wife@example.com");

  const wife = (await signIn(env, "wife@example.com")).token;
  assert.match(wife, /^[a-f0-9]{16}\./, "a member's token names their own object");
  assert.equal((await (await send(env, "GET", "/api/me", { token: wife })).json()).role, "member");
  assert.equal((await (await send(env, "GET", "/api/me", { token: owner })).json()).role, "owner");

  // Her memory and settings are her own; the limit is the owner's to set.
  await objects.get("owner").store.put("mem:1", { id: "1", text: "my owner hates olives", kind: "fact", created: 1 });
  assert.deepEqual((await (await send(env, "GET", "/api/memory", { token: wife })).json()).items, []);
  const s = await (await send(env, "PUT", "/api/settings", { token: wife, body: { monthly_cap_usd: 99, personality: "cheerful" } })).json();
  assert.equal(s.monthly_cap_usd, 3);
  assert.equal(s.personality, "cheerful");
  assert.equal((await (await send(env, "GET", "/api/settings", { token: owner })).json()).personality, "");

  // Owner-only things stay the owner's.
  for (const [m, p] of [["GET", "/api/members"], ["POST", "/link/approve"], ["PUT", "/api/tools"]]) {
    assert.equal((await send(env, m, p, { token: wife, body: m === "GET" ? undefined : {} })).status, 403, p);
  }

  // With the PC away she gets the Worker's Claude, counted against her own limit.
  globalThis.fetch = async () => new Response(JSON.stringify({ content: [{ type: "text", text: "[happy] Hi Sam." }], usage: { input_tokens: 1000, output_tokens: 100 } }));
  const r = await (await send(env, "POST", "/odie/ask", { token: wife, body: { text: "hello" } })).json();
  assert.equal(r.text, "Hi Sam.");
  const list = await (await send(env, "GET", "/api/members", { token: owner })).json();
  assert.ok(list[0].spent_usd >= 0 && list[0].signed_in);

  // The owner's emergency stop pauses her too.
  await send(env, "PUT", "/api/settings", { token: owner, body: { paused: true } });
  assert.equal((await (await send(env, "POST", "/odie/ask", { token: wife, body: { text: "tell me a joke" } })).json()).brain, "paused");
  await send(env, "PUT", "/api/settings", { token: owner, body: { paused: false } });

  // Removing her deletes her Morpheus and signs her out everywhere.
  assert.equal((await send(env, "DELETE", "/api/members/" + added.id, { token: owner })).status, 200);
  assert.equal((await send(env, "GET", "/api/me", { token: wife })).status, 401);
  assert.equal((await (await send(env, "GET", "/api/members", { token: owner })).json()).length, 0);
});

test("a member's question uses the owner's PC when it's online", async () => {
  const { env, objects } = familyEnv();
  const owner = (await signIn(env, "me@example.com")).token;
  await send(env, "PUT", "/api/members", { token: owner, body: { email: "kid@example.com", name: "Alex", cap_usd: 2 } });
  const alex = (await signIn(env, "kid@example.com")).token;
  const hub = objects.get("owner");
  hub.askBridge = async (ask) => ({ text: "[happy] From the PC.", brain: "local", cost_usd: 0, asked: ask.text });
  const r = await (await send(env, "POST", "/odie/ask", { token: alex, body: { text: "what is a cat" } })).json();
  assert.deepEqual(r, { face: "happy", text: "From the PC.", brain: "local", cost_usd: 0 });
});
