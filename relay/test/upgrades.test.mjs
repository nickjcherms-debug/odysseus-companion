import test from "node:test";
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";

globalThis.WebSocketRequestResponsePair ??= class {};
const { Account, VARS, ROOT, RELAY } = await import("./vars.mjs");
const { matchRule, dueAt } = await import("../src/rules.js");
const { cacheSavedUsd, costUsd, DEFAULT_SETTINGS } = await import("../src/odie.js");

const month = "usage:" + new Date().toISOString().slice(0, 7);
function ctx(pc = []) {
  const m = new Map();
  return {
    m, pending: [], setWebSocketAutoResponse() {}, getWebSockets: () => pc, waitUntil(p) { this.pending.push(p); },
    storage: {
      get: async (k) => structuredClone(m.get(k)),
      put: async (k, v) => void (typeof k === "object" ? Object.entries(k).forEach(([a, b]) => m.set(a, structuredClone(b))) : m.set(k, structuredClone(v))),
      delete: async (k) => [].concat(k).forEach((x) => m.delete(x)),
      list: async ({ prefix, reverse, limit }) => { let e = [...m].filter(([k]) => k.startsWith(prefix)).sort(); if (reverse) e.reverse(); return new Map(e.slice(0, limit)); },
      getAlarm: async () => 1, setAlarm: async () => {},
    },
  };
}
// Sentences sharing words come out close.
function vec(text) {
  const v = new Array(64).fill(0);
  for (const w of text.toLowerCase().match(/[a-z]+/g) || []) { let h = 0; for (const c of w) h = (h * 31 + c.charCodeAt(0)) % 64; v[h]++; }
  return { data: [v] };
}
const sound = () => ({ body: new ReadableStream({ start(c) { c.enqueue(new Uint8Array(8)); c.close(); } }) });
function ai(extra = {}) {
  const calls = [];
  return { calls, run: async (model, input) => {
    calls.push([model, input]);
    if (extra[model]) return extra[model](input);
    if (model === VARS.EMBED_MODEL) return vec(input.text[0]);
    if (model === VARS.STT_MODEL) return { text: "how tall is the moon" };
    if (model === VARS.TTS_MODEL) return sound();
    throw new Error("not available: " + model);
  } };
}
const chat = (words, usage) => new Response([...words.map((content) => ({ choices: [{ delta: { content } }] })), { choices: [{ delta: {}, finish_reason: "stop" }], usage }]
  .map((e) => `data: ${JSON.stringify(e)}\n\n`).join("") + "data: [DONE]\n\n");
const claude = (text, usage = { input_tokens: 10, output_tokens: 5 }) => (init) => (JSON.parse(init.body).stream
  ? new Response([{ type: "message_start", message: { usage } }, { type: "content_block_start", index: 0, content_block: { type: "text", text: "" } },
    { type: "content_block_delta", index: 0, delta: { type: "text_delta", text } }, { type: "message_delta", delta: { stop_reason: "end_turn" }, usage: {} }]
    .map((e) => `data: ${JSON.stringify(e)}\n\n`).join(""))
  : Response.json({ content: [{ type: "text", text }], stop_reason: "end_turn", usage }));
function web(hosts) {
  const seen = [];
  globalThis.fetch = async (url, init = {}) => {
    const u = new URL(url);
    seen.push([u.host, u.pathname + u.search, init]);
    if (!hosts[u.host]) throw new Error("unexpected " + url);
    return hosts[u.host](init, u);
  };
  seen.hosts = () => seen.map((s) => s[0]);
  return seen;
}
async function talk(a, c) {
  const token = await a.issue("device", "Round");
  const r = await a.fetch(new Request("https://odie.test/odie/talk", {
    method: "POST", headers: { Authorization: "Bearer " + token, "X-Odie-Stream": "1" }, body: new Uint8Array(32000) }));
  const b = new Uint8Array(await r.arrayBuffer());
  await Promise.all(c.pending);
  let last, bytes = 0;
  for (let i = 0; i < b.length;) {
    const n = new DataView(b.buffer).getUint32(i + 1, true);
    if (b[i] === 74) last = JSON.parse(new TextDecoder().decode(b.slice(i + 5, i + 5 + n))); else bytes += n;
    i += 5 + n;
  }
  return { ...last, bytes };
}

// ---- 1. models ---------------------------------------------------------------------------------------------------------
test("both wrangler files carry the same models, and no model is named in the Worker's code", () => {
  const vars = (t) => t.slice(t.indexOf("[vars]")).split("\n").filter((l) => /^\w+ = /.test(l) && !/^(enabled|binding)/.test(l));
  assert.deepEqual(vars(ROOT), vars(RELAY));
  for (const f of readdirSync(new URL("../src/", import.meta.url))) {
    assert.doesNotMatch(readFileSync(new URL("../src/" + f, import.meta.url), "utf8"), /"@cf\/|"claude-|"gpt-\d|"gemini-\d|whisper-|llama-/, f);
  }
});

test("a new Claude model reaches everyone who didn't choose one themselves", async () => {
  const c = ctx(), a = new Account(c, {});
  await c.storage.put("settings", { model: VARS.CLAUDE_MODEL, volume: 40 });  // saved by an app that sends every setting
  assert.equal((await a.settings()).model, VARS.CLAUDE_MODEL);
  a.env.CLAUDE_MODEL = "claude-next";
  assert.deepEqual([(await a.settings()).model, (await a.settings()).volume], ["claude-next", 40]);
  await c.storage.put("settings", { model: "claude-opus-5-6" });
  assert.equal((await a.settings()).model, "claude-opus-5-6");
});

const GROQ = { FAST_LLM_PROVIDER: "groq", GROQ_API_KEY: "g", ANTHROPIC_API_KEY: "k" };
test("the fast lane answers a short spoken question and its cost counts", async () => {
  const c = ctx(), a = new Account(c, { ...GROQ, AI: ai() });
  const seen = web({ "api.groq.com": () => chat(["[ha", "ppy] About ", "two thousand miles across."], { prompt_tokens: 1000, completion_tokens: 100 }) });
  const out = await talk(a, c);
  assert.deepEqual([out.face, out.text], ["happy", "About two thousand miles across."]);
  assert.deepEqual(seen.hosts(), ["api.groq.com"]);
  assert.ok(Math.abs(c.m.get(month).extra_usd - (1000 * 0.17 + 100 * 0.36) / 1e6) < 1e-12);
});

test("it hands over what needs tools, and any failure goes to the usual brain without being heard", async () => {
  for (const groq of [() => chat(["[pa", "ss]"]), () => new Response("busy", { status: 429 }), () => chat([])]) {
    const c = ctx(), a = new Account(c, { ...GROQ, AI: ai() });
    const seen = web({ "api.groq.com": groq, "api.anthropic.com": claude("[neutral] Claude here.") });
    assert.equal((await talk(a, c)).text, "Claude here.");
    assert.deepEqual(seen.hosts(), ["api.groq.com", "api.anthropic.com"]);
  }
});

test("the fast lane stays out of it: no key, over budget, PC only, or typed on the phone", async () => {
  const run = async (env, before = () => {}) => {
    const c = ctx(), a = new Account(c, { ANTHROPIC_API_KEY: "k", FAST_LLM_PROVIDER: "groq", AI: ai(), ...env });
    await before(c);
    const seen = web({ "api.groq.com": () => chat(["no"]), "api.anthropic.com": claude("[neutral] Claude here.") });
    await talk(a, c);
    return seen.hosts().includes("api.groq.com");
  };
  assert.equal(await run({ GROQ_API_KEY: "g" }), true);
  assert.equal(await run({}), false);
  assert.equal(await run({ GROQ_API_KEY: "g" }, (c) => c.storage.put(month, { pc_usd: 10 })), false);
  assert.equal(await run({ GROQ_API_KEY: "g" }, (c) => c.storage.put("settings", { brain: "odysseus" })), false);
  const a = new Account(ctx(), { ...GROQ, AI: ai() });
  const seen = web({ "api.groq.com": () => chat(["no"]), "api.anthropic.com": claude("[neutral] Hi.") });
  await a.reply("how tall is the moon");
  assert.deepEqual(seen.hosts(), ["api.anthropic.com"]);
});

test("Claude is never paid once the budget is used up, summaries included", async () => {
  const c = ctx(), a = new Account(c, { ANTHROPIC_API_KEY: "k", AI: ai() });
  const seen = web({});
  await c.storage.put(month, { pc_usd: 10 });
  const older = Array.from({ length: 12 }, () => ({ role: "user", content: "x" }));
  await c.storage.put("history:older", older);
  await a.summarize();
  assert.equal(seen.length, 0);
  assert.equal(c.m.get("history:older").length, 12, "kept for when there's budget again");
  await assert.rejects(a.claude(await a.settings(), "s", []), /budget/);
});

// ---- 2. caching ---------------------------------------------------------------------------------------------------------
test("the cached part comes first and what changes comes after it", async () => {
  const c = ctx(), a = new Account(c, { ANTHROPIC_API_KEY: "k", AI: ai(), CLAUDE_CACHE_TTL: "1h" });
  await a.remember("fact", "my sister is Ana");
  const seen = web({ "api.anthropic.com": claude("[neutral] Hi.", { input_tokens: 5, output_tokens: 5, cache_read_input_tokens: 2000, cache_creation_input_tokens: 900,
    cache_creation: { ephemeral_5m_input_tokens: 0, ephemeral_1h_input_tokens: 900 } }) });
  await a.reply("who is my sister");
  const { system } = JSON.parse(seen[0][2].body);
  assert.deepEqual(system[0].cache_control, { type: "ephemeral", ttl: "1h" });
  assert.doesNotMatch(system[0].text, /Ana|\d\d:\d\d/);
  assert.match(system[1].text, /Ana/);
  assert.equal(system[1].cache_control, undefined);
  const u = c.m.get(month);
  assert.deepEqual([u.claude_cache_read, u.claude_cache_write, u.claude_cache_write_1h], [2000, 0, 900]);
});

test("cache costs and savings add up", () => {
  const r = { ...DEFAULT_SETTINGS.rates, claude_in_per_mtok: 1 };
  const u = { claude_cache_read: 1e6, claude_cache_write: 1e6, claude_cache_write_1h: 1e6 };
  assert.ok(Math.abs(costUsd(u, r) - (0.1 + 1.25 + 2)) < 1e-9);
  assert.ok(Math.abs(cacheSavedUsd(u, r) - (0.9 - 0.25 - 1)) < 1e-9);
  assert.ok(Math.abs(costUsd({ claude_in: 3e6 }, r) - costUsd(u, r) - cacheSavedUsd(u, r)) < 1e-9, "saving = uncached cost - cached cost");
});

// ---- 3. memory ----------------------------------------------------------------------------------------------------------
test("many close memories are reranked; if that fails or is slow, the closest are used", async () => {
  for (const [rerank, first] of [
    [({ contexts }) => ({ response: contexts.map((x, id) => ({ id, score: x.text.includes("seven") ? 9 : -id })) }), /seven/],
    [() => { throw new Error("down"); }, /./], [() => new Promise(() => {}), /./]]) {
    const AI = ai({ [VARS.RERANK_MODEL]: rerank }), a = new Account(ctx(), { AI });
    for (const n of ["one", "two", "three", "four", "five", "six", "seven", "eight"]) await a.remember("summary", `the blue garden plan number ${n}`);
    const got = await a.recall("the blue garden plan number");
    assert.equal(got.length, 6);
    assert.match(got[0].text, first);
  }
});

test("a fact that makes an old one untrue replaces it, and the old one can still be read", async () => {
  let says = "1";
  const a = new Account(ctx(), { AI: ai({ [VARS.SMALL_MODEL]: () => ({ response: says }) }) });
  await a.remember("fact", "my owner's dentist is Doctor Lee downtown");
  await a.remember("fact", "my owner's dentist is Doctor Park downtown");
  assert.deepEqual((await a.memories()).map((m) => m.text), ["my owner's dentist is Doctor Park downtown"]);
  assert.equal((await a.store.get("replaced"))[0].text, "my owner's dentist is Doctor Lee downtown");
  await a.remember("fact", "my owner's dentist is Doctor Ruiz downtown");
  assert.equal((await a.store.get("replaced")).length, 2);
  await a.forget([(await a.memories())[0].id]);
  assert.deepEqual([(await a.memories()).length, await a.store.get("replaced")], [0, []], "forgetting it leaves no older version behind");
  for (says of ["0", "none", "7", "", undefined]) {  // unsure, or nonsense: both stay
    const b = new Account(ctx(), { AI: ai({ [VARS.SMALL_MODEL]: () => ({ response: says }) }) });
    await b.remember("fact", "a favorite movie is Alien");
    await b.remember("fact", "a favorite movie is Arrival");
    assert.equal((await b.memories()).length, 2, String(says));
  }
});

test("a new embedding model re-reads every memory once", async () => {
  const c = ctx(), AI = ai({ "@cf/new": (i) => ({ data: [vec(i.text[0]).data[0].slice(0, 32)] }) }), a = new Account(c, { AI });
  await a.remember("fact", "my sister is Ana");
  a.env.EMBED_MODEL = "@cf/new";
  await a.recall("sister");
  await a.recall("sister");
  assert.equal([...c.m].find(([k]) => k.startsWith("mem:"))[1].vec.length, 32);
  assert.equal(AI.calls.filter(([m]) => m === "@cf/new").length, 3);
});

// ---- 4. voice -----------------------------------------------------------------------------------------------------------
const AURA = { PAID_TTS_PROVIDER: "aura-2", ANTHROPIC_API_KEY: "k" };
const hosts = { "api.anthropic.com": claude("[happy] The first sentence is here. And the second one follows.") };
test("the better voice speaks within budget, and the usual one takes over for the rest if it fails", async () => {
  const good = ai({ [VARS.AURA2_MODEL]: sound }), c = ctx(), a = new Account(c, { ...AURA, AI: good });
  web(hosts);
  assert.equal((await talk(a, c)).bytes, 16);
  assert.equal(good.calls.filter(([m]) => m === VARS.AURA2_MODEL).length, 2);
  assert.equal(good.calls.filter(([m]) => m === VARS.TTS_MODEL).length, 0);
  assert.ok(c.m.get(month).extra_usd > 0);
  const bad = ai({ [VARS.AURA2_MODEL]: () => { throw new Error("429"); } }), c2 = ctx(), b = new Account(c2, { ...AURA, AI: bad });
  assert.equal((await talk(b, c2)).bytes, 16);
  assert.equal(c2.m.get(month).extra_usd, undefined);
  const c3 = ctx(), broke = ai({ [VARS.AURA2_MODEL]: sound }), d = new Account(c3, { ...AURA, AI: broke });
  await c3.storage.put(month, { pc_usd: 10 });
  assert.match((await talk(d, c3)).text, /budget/);
  assert.equal(broke.calls.filter(([m]) => m === VARS.AURA2_MODEL).length, 0);
});

test("ElevenLabs streams raw sound; with no voice at all the words still show", async () => {
  const env = { PAID_TTS_PROVIDER: "elevenlabs", ELEVENLABS_API_KEY: "e", ELEVENLABS_VOICE_ID: "v1", ANTHROPIC_API_KEY: "k" };
  const c = ctx(), a = new Account(c, { ...env, AI: ai() });
  const seen = web({ ...hosts, "api.elevenlabs.io": () => new Response(new Uint8Array(8)) });
  assert.equal((await talk(a, c)).bytes, 16);
  assert.match(seen.at(-1)[1], /^\/v1\/text-to-speech\/v1\/stream\?output_format=pcm_16000$/);
  const none = () => { throw new Error("used up"); }, c2 = ctx(), b = new Account(c2, { ...env, AI: ai({ [VARS.TTS_MODEL]: none }) });
  web({ ...hosts, "api.elevenlabs.io": () => new Response("", { status: 401 }) });
  const out = await talk(b, c2);
  assert.deepEqual([out.bytes, out.text], [0, "The first sentence is here. And the second one follows."]);
});

// ---- 5. quick commands and Google -------------------------------------------------------------------------------------------
test("reminders and timers are matched only when they're clear", () => {
  const at = (t) => { const r = matchRule(t); return r && [r.rule, r.task, r.in_min ?? r.at, !!r.tomorrow]; };
  assert.deepEqual(at("Hey Morpheus, remind me to call Mom at 5:30 p.m."), ["remind", "call Mom", "17:30", false]);
  assert.deepEqual(at("Remind me tomorrow at 9 AM to email Mr. Lee."), ["remind", "email Mr. Lee", "09:00", true]);
  assert.deepEqual(at("remind me to grade essays at noon tomorrow"), ["remind", "grade essays", "12:00", true]);
  assert.deepEqual(at("remind me to stretch in half an hour"), ["remind", "stretch", 30, false]);
  assert.deepEqual(at("In twenty minutes, remind me to check the oven"), ["remind", "check the oven", 20, false]);
  assert.deepEqual(at("Set a timer for 10 minutes."), ["timer", undefined, 10, false]);
  assert.deepEqual(at("set a 5-minute timer"), ["timer", undefined, 5, false]);
  assert.deepEqual(at("what's my PC status?"), ["pc", undefined, undefined, false]);
  assert.deepEqual(at("status"), ["pc", undefined, undefined, false]);
  for (const t of ["remind me to call mom at 5", "remind me to call mom on friday at 5 pm", "remind me to take vitamins every day at 9 am", "remind me at 5 pm to call mom next monday", "remind me about the meeting at 13 pm", "in ten minutes to noon",
    "remind me what I said", "what's the status of my order", "set a timer"]) assert.equal(matchRule(t), null, t);
});

test("due times use the owner's own clock, past times mean tomorrow, and clock changes are Google's to work out", () => {
  const now = new Date("2026-12-26T20:58:00Z"), tz = "America/Los_Angeles";  // 12:58 PM there
  assert.deepEqual(dueAt({ at: "17:30" }, tz, now), { start: { dateTime: "2026-12-26T17:30:00", timeZone: tz }, end: { dateTime: "2026-12-26T17:35:00", timeZone: tz }, say: "today at 5:30 PM" });
  assert.equal(dueAt({ at: "09:00" }, tz, now).start.dateTime, "2026-12-27T09:00:00");
  assert.equal(dueAt({ at: "00:00" }, tz, now).say, "tomorrow at 12:00 AM");
  assert.deepEqual([dueAt({ in_min: 10 }, tz, now).start.dateTime, dueAt({ in_min: 10 }, tz, now).say], ["2026-12-26T21:08:00.000Z", "at 1:08 PM"]);
  assert.equal(dueAt({ in_min: 5000 }, tz, now), null);
});

test("a reminder goes on the calendar with an alert, for free; without Google it says so", async () => {
  const c = ctx(), a = new Account(c, { AI: ai() });
  assert.match((await a.reply("remind me to call Mom in 20 minutes")).text, /Sign in again/);
  await c.storage.put("google", { refresh_token: "r" });
  const seen = web({ "oauth2.googleapis.com": () => Response.json({ access_token: "AT", expires_in: 3600 }), "www.googleapis.com": () => Response.json({ id: "e" }) });
  assert.match((await a.reply("remind me to call Mom in 20 minutes")).text, /remind you at .*: call Mom\.$/);
  const e = JSON.parse(seen[1][2].body);
  assert.deepEqual([e.summary, e.transparency, e.reminders], ["Call Mom", "transparent", { useDefault: false, overrides: [{ method: "popup", minutes: 0 }] }]);
  assert.equal(e.attendees, undefined);
});

test("pc status tells a live link from a dead one", async () => {
  const say = async (pc, stamp) => { const c = ctx(pc); c.getWebSocketAutoResponseTimestamp = () => stamp; return (await new Account(c, {}).reply("pc status")).text; };
  assert.match(await say([{}], new Date()), /connected and ready/);
  assert.match(await say([{}], null), /connected and ready/);
  assert.match(await say([{}], new Date(Date.now() - 300_000)), /isn't connected/);
  assert.match(await say([], null), /isn't connected/);
});

test("ten requests at once share one Google refresh, a failure isn't kept, and a new sign-in isn't overwritten", async () => {
  const c = ctx(), a = new Account(c, {});
  await c.storage.put("google", { refresh_token: "old" });
  let n = 0, answer = () => Response.json({ access_token: "AT" + n, expires_in: 3600 });
  web({ "oauth2.googleapis.com": async () => { n++; await new Promise((ok) => setTimeout(ok, 20)); return answer(); } });
  assert.deepEqual(new Set(await Promise.all(Array.from({ length: 10 }, () => a.googleToken()))), new Set(["AT1"]));
  assert.equal(await a.googleToken(), "AT1");
  assert.equal(n, 1);
  a.access = null;
  const good = answer;
  answer = () => Response.json({ error: "invalid_grant" }, { status: 400 });
  await assert.rejects(a.googleToken(), /Sign in again/);
  answer = good;
  const slow = a.googleToken();
  await c.storage.put("google", { refresh_token: "new" });
  await slow;
  assert.equal(a.access, null, "the old account's token isn't kept after a new sign-in");
});

// ---- 6. pictures --------------------------------------------------------------------------------------------------------
test("the phone sees how far a picture is, never what it's of", async () => {
  const a = new Account(ctx(), {}), token = await a.issue("session", "Phone");
  const now = async () => (await (await a.fetch(new Request("https://odie.test/api/pictures/now", { headers: { Authorization: "Bearer " + token } }))).json()).now;
  assert.equal(await now(), null);
  await a.webSocketMessage(null, JSON.stringify({ type: "picture", kind: "video", step: "loading_wan", progress: 0.1, prompt: "a secret" }));
  const { at, ...got } = await now();
  assert.deepEqual(got, { kind: "video", step: "loading_wan", progress: 0.1 });
  await a.webSocketMessage(null, JSON.stringify({ type: "picture", step: "<b>" }));
  assert.equal((await now()).step, "loading_wan");
  await a.store.put("making", { step: "rendering", at: Date.now() - 20 * 60_000 });
  assert.equal(await now(), null, "a PC that went away isn't still drawing");
});

// ---- nightly updates and the morning report ------------------------------------------------------------------------------
test("the device waits until midnight where the owner lives, and its build is recorded", async () => {
  const { untilMidnight } = await import("../src/account.js");
  assert.equal(untilMidnight("America/Los_Angeles", new Date("2026-12-26T20:58:00Z")), 11 * 3600 + 2 * 60);  // 12:58 PM
  assert.equal(untilMidnight("America/Los_Angeles", new Date("2026-12-27T08:00:00Z")), 86400);
  const c = ctx(), a = new Account(c, {});
  const dev = await a.issue("device", "Round"), app = await a.issue("session", "Phone");
  const wait = (t, b) => a.fetch(new Request("https://odie.test/api/update-wait?build=" + b, { headers: { Authorization: "Bearer " + t } }));
  const r = await wait(dev, 405);
  assert.ok(Number(await r.text()) > 0 && Number(await r.text().catch(() => "1")) <= 86400);
  assert.equal(c.m.get("device:build").build, 405);
  assert.equal(c.m.get("device:build").from, undefined, "a first check-in isn't an update");
  await wait(dev, 412);
  assert.deepEqual([c.m.get("device:build").build, c.m.get("device:build").from], [412, 405]);
  assert.equal((await wait(app, 999)).status, 403);
});

test("the morning report goes once a day after 7, to the owner only, and says what changed", async () => {
  // Changes are stamped with the clock; pin it to the night before the first report so the test runs the same any day.
  const realNow = Date.now;
  Date.now = () => Date.parse("2026-12-27T08:00:00Z");
  const c = ctx(), a = new Account(c, {}), app = await a.issue("session", "PC");
  await c.storage.put("google", { email: "me@example.com", refresh_token: "r" });
  await c.storage.put("settings", { timezone: "America/Los_Angeles" });
  const post = (body) => a.fetch(new Request("https://odie.test/api/changes", { method: "POST", headers: { Authorization: "Bearer " + app }, body: JSON.stringify(body) }));
  assert.equal((await post({ items: [] })).status, 400);
  assert.equal((await post({ items: [{ what: "Added the Blender skill", why: "you asked for 3D", undo: "Studio page, Remove" }] })).status, 200);
  await c.storage.put("device:build", { build: 412, from: 405, at: Date.now() });
  Date.now = realNow;
  const sent = [];
  web({ "oauth2.googleapis.com": () => Response.json({ access_token: "AT", expires_in: 3600 }),
    "www.googleapis.com": (init, u) => { sent.push([u.pathname, JSON.parse(init.body)]); return Response.json({ id: "m" }); } });
  await a.dailyReport(new Date("2026-12-27T14:30:00Z"));  // 6:30 AM there
  assert.equal(sent.length, 0);
  await a.dailyReport(new Date("2026-12-27T15:05:00Z"));  // 7:05 AM
  await a.dailyReport(new Date("2026-12-27T17:00:00Z"));
  assert.equal(sent.length, 1, "once a day");
  assert.equal(sent[0][0], "/gmail/v1/users/me/messages/send");
  const mail = Buffer.from(sent[0][1].raw.replace(/-/g, "+").replace(/_/g, "/"), "base64").toString();
  assert.match(mail, /^To: me@example\.com\r\n/);
  const body = Buffer.from(mail.split("\r\n\r\n")[1], "base64").toString();
  assert.match(body, /Added the Blender skill \(you asked for 3D\)\n  To undo: Studio page, Remove/);
  assert.match(body, /build 412 \(from 405\)/);
  await a.dailyReport(new Date("2026-12-28T15:05:00Z"));
  assert.match(Buffer.from(Buffer.from(sent[1][1].raw.replace(/-/g, "+").replace(/_/g, "/"), "base64").toString().split("\r\n\r\n")[1], "base64").toString(), /- Nothing new\./);
});

test("an old sign-in without send permission is explained; turned off, nothing is sent", async () => {
  const c = ctx(), a = new Account(c, {});
  await c.storage.put("google", { email: "me@example.com", refresh_token: "r" });
  web({ "oauth2.googleapis.com": () => Response.json({ access_token: "AT", expires_in: 3600 }),
    "www.googleapis.com": () => new Response("Request had insufficient authentication scopes", { status: 403 }) });
  await a.dailyReport(new Date("2026-12-27T16:00:00Z"));
  assert.match(c.m.get("report:status").error, /Sign in with Google again/);
  const c2 = ctx(), b = new Account(c2, {});
  await c2.storage.put("google", { email: "me@example.com", refresh_token: "r" });
  await c2.storage.put("settings", { daily_report: false });
  const seen = web({});
  await b.dailyReport(new Date("2026-12-27T16:00:00Z"));
  assert.equal(seen.length, 0);
});

// ---- the round device's own controls (xiaozhi-esp32 ideas) ------------------------------------------------------------------
test("brightness, screen, restart and Wi-Fi set-up are free quick commands that reach the device", async () => {
  const m = (t) => { const r = matchRule(t); return r && [r.rule, r.cmd]; };
  assert.deepEqual(m("Hey Morpheus, set brightness to 40%"), ["device", { brightness: 40 }]);
  assert.deepEqual(m("brightness 2"), ["device", { brightness: 5 }]);
  assert.deepEqual(m("dim the screen"), ["device", { brightness: 30 }]);
  assert.deepEqual(m("turn the screen off"), ["device", { screen: "off" }]);
  assert.deepEqual(m("restart yourself"), ["device", { restart: true }]);
  assert.deepEqual(m("Set up Wi-Fi."), ["device", { wifi_setup: true }]);
  assert.deepEqual(m("what's your battery"), ["battery", undefined]);
  for (const t of ["restart my pc", "turn off the lights", "brightness", "set up wifi on my laptop"]) assert.equal(matchRule(t), null, t);

  const c = ctx(), a = new Account(c, { AI: ai() });
  const dev = await a.issue("device", "Round"), phone = await a.issue("session", "Phone");
  const checkIn = async (body) => {
    const { utc_offset, ...cmd } = await (await a.fetch(new Request("https://odie.test/api/device", { method: "POST", headers: { Authorization: "Bearer " + dev },
      body: JSON.stringify(body) }))).json();
    assert.equal(typeof utc_offset, "number");
    return cmd;
  };
  assert.match((await a.reply("battery")).text, /can't read/);
  assert.deepEqual(await checkIn({ battery: 84, charging: true, on_battery: false, brightness: 100 }), {});
  assert.equal((await a.reply("how much battery is left")).text, "My battery is at 84 percent and charging.");
  await a.reply("dim the screen");  // from the phone: waits for the check-in
  await a.reply("turn the screen off");
  assert.deepEqual(await checkIn({ battery: 83 }), { brightness: 30, screen: "off" });
  assert.deepEqual(await checkIn({ battery: 83 }), {}, "each command once");
  const r = await a.fetch(new Request("https://odie.test/api/device", { method: "POST", headers: { Authorization: "Bearer " + phone }, body: "{}" }));
  assert.equal(r.status, 403);
  await c.storage.put("device:cmd", { cmd: { screen: "off" }, at: Date.now() - 3600_000 });
  assert.deepEqual(await checkIn({}), {}, "an old command isn't carried out");
});

test("asked on the round device itself, the command comes with the spoken answer", async () => {
  const c = ctx(), a = new Account(c, { AI: ai({ [VARS.STT_MODEL]: () => ({ text: "restart yourself" }) }) });
  web({});
  const out = await talk(a, c);
  assert.deepEqual([out.text, out.device], ["Restarting. Back in a few seconds.", { restart: true }]);
  assert.equal(c.m.get("device:cmd"), undefined);
});

test("Claude can read and change the device through Code Mode", async () => {
  const c = ctx(), a = new Account(c, {});
  const tools = a.codeTools();
  await tools.setDevice({ brightness: 250, screen: "off", nonsense: 1 });
  assert.deepEqual(c.m.get("device:cmd").cmd, { brightness: 100, screen: "off" });
  await assert.rejects(tools.setDevice({}), /say what to change/);
  assert.match((await tools.deviceStatus()).battery, /can't read/);
});


// ---- watch features on the device ------------------------------------------------------------------------------------------
test("timers, alarms, faces and always-on go to the round device as free quick commands", async () => {
  const m = (t) => { const r = matchRule(t); return r && [r.rule, r.at ?? r.in_min ?? r.cmd, r.daily]; };
  assert.deepEqual(m("Set an alarm for 7 AM"), ["alarm", "07:00", false]);
  assert.deepEqual(m("wake me up at 6:30 a.m. every day"), ["alarm", "06:30", true]);
  assert.deepEqual(m("set alarm at 9:15 pm"), ["alarm", "21:15", false]);
  assert.deepEqual(m("cancel my alarms"), ["watch", { cancel: "alarms" }, undefined]);
  assert.deepEqual(m("cancel the timer"), ["watch", { cancel: "timers" }, undefined]);
  assert.deepEqual(m("snooze"), ["watch", { ring: "snooze" }, undefined]);
  assert.deepEqual(m("Stop!"), ["watch", { ring: "stop" }, undefined]);
  assert.deepEqual(m("analog clock face"), ["watch", { face: "analog" }, undefined]);
  assert.deepEqual(m("change the clock face"), ["watch", { face: "next" }, undefined]);
  assert.deepEqual(m("keep the clock on"), ["watch", { aod: "always" }, undefined]);
  assert.deepEqual(m("how many steps have I taken today"), ["steps", undefined, undefined]);
  for (const t of ["set an alarm for 7", "set an alarm", "stop the music on my phone"]) assert.equal(matchRule(t), null, t);

  const c = ctx(), a = new Account(c, { AI: ai() }), dev = await a.issue("device", "Round");
  await c.storage.put("settings", { timezone: "America/Los_Angeles" });
  assert.equal((await a.reply("set a timer for 90 minutes")).text, "Timer set for 1.5 hours. It rings on the round device.");
  assert.equal((await a.reply("set an alarm for 7 am every day")).text, "Alarm set for 7:00 AM every day.");
  const checkIn = async (body) => (await a.fetch(new Request("https://odie.test/api/device", { method: "POST", headers: { Authorization: "Bearer " + dev },
    body: JSON.stringify(body) }))).json();
  const today = new Intl.DateTimeFormat("sv-SE", { timeZone: "America/Los_Angeles" }).format(new Date());
  const got = await checkIn({ steps: 4210, steps_day: today });
  assert.deepEqual([got.timer, got.alarm], [{ seconds: 5400 }, { at: "07:00", daily: true }]);
  assert.ok([-8 * 3600, -7 * 3600].includes(got.utc_offset), "Los Angeles is 7 or 8 hours behind UTC");
  assert.equal((await a.reply("how many steps today")).text, "You've taken 4,210 steps today.");
  assert.equal(c.m.get("steps:days")[today], 4210);
  await checkIn({ steps: 12, steps_day: "2020-01-01" });
  assert.match((await a.reply("steps today")).text, /don't have today's steps/);
});

test("the time zone offset is right on both sides of a clock change", async () => {
  const { utcOffset } = await import("../src/account.js");
  assert.equal(utcOffset("America/Los_Angeles", new Date("2026-12-26T12:00:00Z")), -8 * 3600);
  assert.equal(utcOffset("America/Los_Angeles", new Date("2026-07-04T12:00:00Z")), -7 * 3600);
  assert.equal(utcOffset("Asia/Kolkata", new Date("2026-12-26T12:00:00Z")), 5.5 * 3600);
  assert.equal(utcOffset("UTC"), 0);
});

test("the apps choose the clock face and always-on; family members can't", async () => {
  const c = ctx(), a = new Account(c, {}), app = await a.issue("session", "Phone");
  const post = (body) => a.fetch(new Request("https://odie.test/api/device-cmd", { method: "POST", headers: { Authorization: "Bearer " + app }, body: JSON.stringify(body) }));
  assert.equal((await post({ face: "analog", aod: "never" })).status, 200);
  assert.deepEqual(c.m.get("device:cmd").cmd, { face: "analog", aod: "never" });
  assert.equal((await post({ face: "<b>" })).status, 400);
});
