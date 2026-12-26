import test from "node:test";
import assert from "node:assert/strict";

globalThis.WebSocketRequestResponsePair ??= class {};
const { Account } = await import("../src/account.js");
const { matchRule, sayCard } = await import("../src/rules.js");
const { costUsd, DEFAULT_SETTINGS } = await import("../src/odie.js");

test("quick commands are recognized, whatever the greeting or punctuation", () => {
  assert.deepEqual(matchRule("Hey Morpheus, what time is it?"), { rule: "time" });
  assert.deepEqual(matchRule("what's the date today"), { rule: "date" });
  assert.deepEqual(matchRule("Set volume to 40%"), { rule: "volume", level: 40 });
  assert.deepEqual(matchRule("louder"), { rule: "volume", step: 10 });
  assert.deepEqual(matchRule("Morpheus remember that Kyle hosts game night on Fridays."),
    { rule: "remember", fact: "Kyle hosts game night on Fridays" });
  assert.deepEqual(matchRule("look up the card Liliana Vess"), { rule: "card", name: "Liliana Vess" });
  assert.deepEqual(matchRule("How much have you cost this month?"), { rule: "usage" });
});

test("anything else goes to the brain", () => {
  for (const t of ["what time does the store close", "remember me?", "what's the volume of a sphere", "tell me a joke"]) {
    assert.equal(matchRule(t), null, t);
  }
});

test("card text is short enough to say", () => {
  const said = sayCard({ name: "Llanowar Elves", mana_cost: "{G}", type_line: "Creature — Elf Druid",
    oracle_text: "{T}: Add {G}.", prices: { usd: "0.25" } });
  assert.equal(said, "Llanowar Elves, {G}. Creature — Elf Druid. {T}: Add {G}. It's about $0.25.");
  assert.ok(sayCard({ name: "X", type_line: "Y", oracle_text: "word ".repeat(200) }).length < 320);
});

test("Haiku 5.5 prices and cache reads are in the estimate", () => {
  const r = DEFAULT_SETTINGS.rates;
  assert.equal(r.claude_in_per_mtok, 0.1);
  assert.equal(r.claude_out_per_mtok, 0.5);
  assert.ok(Math.abs(costUsd({ claude_cache_read: 1e6, claude_cache_write: 1e6 }, r) - (0.01 + 0.125)) < 1e-9);
});

// ---- through the Account ----------------------------------------------------------
function fakeCtx() {
  const m = new Map();
  return {
    setWebSocketAutoResponse() {},
    getWebSockets: () => [],
    waitUntil() {},
    storage: {
      get: async (k) => structuredClone(m.get(k)),
      put: async (k, v) => (typeof k === "object" ? Object.entries(k).forEach(([a, b]) => m.set(a, structuredClone(b))) : m.set(k, structuredClone(v))),
      delete: async (k) => [].concat(k).forEach((x) => m.delete(x)),
      list: async ({ prefix }) => new Map([...m.keys()].filter((k) => k.startsWith(prefix)).sort().map((k) => [k, structuredClone(m.get(k))])),
      getAlarm: async () => null,
      setAlarm: async () => {},
    },
  };
}
const embedOnly = { run: async (model, input) => (model.includes("bge") ? { data: [[1, 0, 0]] } : (() => { throw new Error("no " + model); })()) };

function web({ claude = "[happy] Hi.", claudeStatus = 200 } = {}) {
  const calls = { claude: [], scryfall: 0 };
  globalThis.fetch = async (url, init = {}) => {
    const u = new URL(url);
    if (u.host === "api.anthropic.com") {
      calls.claude.push(JSON.parse(init.body));
      if (claudeStatus !== 200) return new Response("overloaded", { status: claudeStatus });
      return new Response(JSON.stringify({ content: [{ type: "text", text: claude }],
        usage: { input_tokens: 20, output_tokens: 5, cache_read_input_tokens: 600, cache_creation_input_tokens: 0 } }));
    }
    if (u.host === "api.scryfall.com") {
      calls.scryfall++;
      assert.ok(init.headers["User-Agent"]);
      if (u.searchParams.get("fuzzy") === "nothing real") return new Response("{}", { status: 404 });
      return new Response(JSON.stringify({ name: "Liliana Vess", mana_cost: "{3}{B}{B}", type_line: "Legendary Planeswalker — Liliana",
        oracle_text: "+1: Each player discards a card.", prices: { usd: "1.10" } }));
    }
    throw new Error("unexpected fetch " + url);
  };
  return calls;
}
const ask = async (a, token, text) => (await a.fetch(new Request("https://odie.test/odie/ask", {
  method: "POST", headers: { Authorization: "Bearer " + token }, body: JSON.stringify({ text }),
}))).json();

test("quick commands never call Claude", async () => {
  const a = new Account(fakeCtx(), { ANTHROPIC_API_KEY: "k", AI: embedOnly });
  const t = await a.issue("session", "Phone");
  const calls = web();
  assert.match((await ask(a, t, "What time is it?")).text, /^It's \d{1,2}:\d{2} (AM|PM)\.$/);
  const vol = await ask(a, t, "set volume to 30");
  assert.deepEqual(vol, { face: "happy", text: "Volume 30.", brain: "rule" });
  assert.equal((await a.settings()).volume, 30);
  await ask(a, t, "quieter");
  assert.equal((await a.settings()).volume, 20);
  assert.equal((await ask(a, t, "remember that my wife's birthday is in May")).face, "proud");
  assert.deepEqual((await a.memories()).map((m) => m.text), ["my wife's birthday is in May"]);
  assert.match((await ask(a, t, "how much have you cost this month")).text, /^About \$0\.00 of your \$10 this month/);
  assert.equal(calls.claude.length, 0);
});

test("card lookups use Scryfall once a day", async () => {
  const a = new Account(fakeCtx(), { ANTHROPIC_API_KEY: "k", AI: embedOnly });
  const t = await a.issue("session", "Phone");
  const calls = web();
  const first = await ask(a, t, "look up card Liliana Vess");
  assert.match(first.text, /^Liliana Vess, \{3\}\{B\}\{B\}\. Legendary Planeswalker/);
  await ask(a, t, "card liliana vess");
  assert.equal(calls.scryfall, 1);
  assert.match((await ask(a, t, "card nothing real")).text, /couldn't find a card called nothing real/);
});

test("Morpheus's instructions are cached and cache reads are counted", async () => {
  const a = new Account(fakeCtx(), { ANTHROPIC_API_KEY: "k", AI: embedOnly });
  const t = await a.issue("session", "Phone");
  const calls = web();
  await ask(a, t, "tell me a joke");
  assert.deepEqual(calls.claude[0].system[0].cache_control, { type: "ephemeral" });
  const u = await a.store.get("usage:" + new Date().toISOString().slice(0, 7));
  assert.equal(u.claude_cache_read, 600);
});

test("when Claude fails, the free small model answers; when both fail, a plain apology", async () => {
  const smallOk = { run: async (model, input) => {
    if (model.includes("bge")) return { data: [[1, 0, 0]] };
    assert.equal(input.messages[0].role, "system");
    return { response: "[neutral] Small model here." };
  } };
  const a = new Account(fakeCtx(), { ANTHROPIC_API_KEY: "k", AI: smallOk });
  const t = await a.issue("session", "Phone");
  web({ claudeStatus: 529 });
  assert.deepEqual(await ask(a, t, "tell me a joke"), { face: "neutral", text: "Small model here.", brain: "cloud-small" });

  const b = new Account(fakeCtx(), { ANTHROPIC_API_KEY: "k", AI: embedOnly });
  const t2 = await b.issue("session", "Phone");
  web({ claudeStatus: 401 });
  const r = await ask(b, t2, "tell me a joke");
  assert.equal(r.brain, "offline");
  assert.equal(r.face, "confused");
});

test("saved old Claude rates are replaced by Haiku 5.5's, edited ones are kept", async () => {
  const a = new Account(fakeCtx(), {});
  await a.store.put("settings", { rates: { claude_in_per_mtok: 1, claude_out_per_mtok: 7, stt_per_minute: 0.0005, tts_per_1k_chars: 0.015 } });
  const r = (await a.settings()).rates;
  assert.equal(r.claude_in_per_mtok, 0.1);
  assert.equal(r.claude_out_per_mtok, 7);
});

test("the device still gets the words when speech fails", async () => {
  const a = new Account(fakeCtx(), { ANTHROPIC_API_KEY: "k", AI: embedOnly });  // whisper and aura both fail
  const t = await a.issue("device", "Morpheus");
  web();
  const r = await a.fetch(new Request("https://odie.test/odie/talk", {
    method: "POST", headers: { Authorization: "Bearer " + t }, body: new Uint8Array(16000),
  }));
  assert.equal(r.status, 200);
  assert.match(decodeURIComponent(r.headers.get("x-odie-text")), /can't listen right now/);
  const wav = new Uint8Array(await r.arrayBuffer());
  assert.equal(wav.length, 44);
});
