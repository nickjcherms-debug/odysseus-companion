import test from "node:test";
import assert from "node:assert/strict";

globalThis.WebSocketRequestResponsePair ??= class {};
const { Account } = await import("../src/account.js");
const { Sentences, readClaudeStream } = await import("../src/speak.js");

function ctx(pc) {
  const m = new Map();
  return {
    pending: [], setWebSocketAutoResponse() {}, getWebSockets: () => (pc ? [pc] : []), waitUntil(p) { this.pending.push(p); },
    storage: {
      get: async (k) => structuredClone(m.get(k)), put: async (k, v) => void (typeof k === "object" ? Object.entries(k).forEach(([a, b]) => m.set(a, structuredClone(b))) : m.set(k, structuredClone(v))), delete: async (k) => void m.delete(k),
      list: async ({ prefix }) => new Map([...m].filter(([k]) => k.startsWith(prefix))), getAlarm: async () => null, setAlarm: async () => {},
    },
  };
}
const sleep = (ms) => new Promise((ok) => setTimeout(ok, ms));
const sse = (events, gap = 0) => new ReadableStream({
  async start(c) {
    for (const e of events) {
      if (gap) await sleep(gap);
      const bytes = new TextEncoder().encode(`event: x\ndata: ${JSON.stringify(e)}\n\n`);
      c.enqueue(bytes.slice(0, 9)); c.enqueue(bytes.slice(9));  // pieces that split lines
    }
    c.close();
  },
});
const words = (list, stop = "end_turn") => [
  { type: "message_start", message: { usage: { input_tokens: 10, output_tokens: 1 } } },
  { type: "content_block_start", index: 0, content_block: { type: "text", text: "" } },
  ...list.map((text) => ({ type: "content_block_delta", index: 0, delta: { type: "text_delta", text } })),
  { type: "content_block_stop", index: 0 }, { type: "message_delta", delta: { stop_reason: stop }, usage: { output_tokens: 9 } }, { type: "message_stop" }];

// Speech whose sound is the text itself, in odd-sized pieces, so order and completeness can be checked.
function voice(delays = {}) {
  const said = [];
  return { said, run: async (model, input) => {
    if (model.includes("whisper")) return { text: "tell me something" };
    if (!model.includes("aura")) throw new Error("not here");
    said.push([input.text, Date.now(), input.container]);
    await sleep(delays[said.length] || 0);
    const b = new TextEncoder().encode(input.text.length % 2 ? input.text + " " : input.text);
    return { body: new ReadableStream({ start(c) { c.enqueue(b.slice(0, 3)); c.enqueue(b.slice(3)); c.close(); } }) };
  } };
}
async function* frames(r) {
  let buf = new Uint8Array();
  for await (const b of r.body) {
    buf = Uint8Array.from([...buf, ...b]);
    while (buf.length >= 5) {
      const n = new DataView(buf.buffer).getUint32(1, true);
      if (buf.length < 5 + n) break;
      const body = new TextDecoder().decode(buf.slice(5, 5 + n));
      yield buf[0] === 74 ? JSON.parse(body) : { sound: body, bytes: n, at: Date.now() };
      buf = buf.slice(5 + n);
    }
  }
}
async function ask(a, brain = "cloud") {
  const token = await a.issue("device", "Round");
  await a.store.put("settings", { brain });
  const r = await a.fetch(new Request("https://odie.test/odie/talk", {
    method: "POST", headers: { Authorization: "Bearer " + token, "X-Odie-Stream": "1" }, body: new Uint8Array(32000) }));
  assert.equal(r.headers.get("content-type"), "application/x-morpheus", r.headers.get("content-type").includes("json") ? await r.text() : "");
  return r;
}
async function all(r) { const out = []; for await (const f of frames(r)) out.push(f); return out; }

test("sentences: whole ones only, tags and memory notes unspoken", () => {
  const got = [], s = new Sentences((t, f) => got.push([f, t]));
  for (const c of "[happy] Yes. Dr. Smith is in at 3.5 Main St. today! It opens at 9 a.m. on Monday.\n[remember] My owner likes tea.\nAll set") s.push(c);
  s.end();
  assert.deepEqual(got, [["happy", "Yes. Dr. Smith is in at 3.5 Main St. today!"], ["happy", "It opens at 9 a.m. on Monday."], ["happy", "All set"]]);
});

test("the first sentence is spoken before the answer is finished, and everything stays in order", async () => {
  const AI = voice({ 1: 60 });  // the first sentence's sound is the slowest to make
  const c = ctx(), a = new Account(c, { ANTHROPIC_API_KEY: "k", AI });
  globalThis.fetch = async (u, init) => { assert.equal(JSON.parse(init.body).stream, true); return new Response(sse(words(["[happy] The moon is ", "far away. It is ", "about 239,000 miles ", "from here. ", "Want ", "more facts?"]), 40)); };
  const got = await all(await ask(a));
  await Promise.all(c.pending);
  const sound = got.filter((f) => f.sound);
  assert.equal(sound.map((f) => f.sound).join("").replace(/ /g, ""), "Themoonisfaraway.Itisabout239,000milesfromhere.Wantmorefacts?");
  assert.ok(sound.every((f) => f.bytes % 2 === 0), "samples are never split");
  const shown = got.filter((f) => f.text !== undefined).map((f) => f.text);
  assert.equal(shown[0], "The moon is far away.");
  assert.equal(shown.at(-1), "The moon is far away. It is about 239,000 miles from here. Want more facts?");
  assert.equal(got[0].face, "happy");
  assert.equal(AI.said[0][2], "none");
  const speed = await a.speed();
  assert.equal(speed.count, 1);
  assert.ok(speed.speaking_ms < speed.written_ms, `spoke at ${speed.speaking_ms}, finished writing at ${speed.written_ms}`);
  assert.deepEqual((await a.store.get("history")).at(-1), { role: "assistant", content: "[happy] The moon is far away. It is about 239,000 miles from here. Want more facts?" });
});

test("the PC's words are spoken as they come, and a break partway isn't started over", async () => {
  let a;
  const sent = [];
  const pc = { send(raw) {
    const m = JSON.parse(raw);
    sent.push(m);
    if (m.type !== "ask") return;
    const back = (o) => a.webSocketMessage(null, JSON.stringify({ id: m.id, ...o }));
    setTimeout(() => back({ type: "part", text: "Your class starts at ten. " }), 5);
    setTimeout(() => back({ type: "part", text: "Bring the" }), 10);
    setTimeout(() => back({ type: "answer", text: null }), 15);
  } };
  const c = ctx(pc);
  a = new Account(c, { ANTHROPIC_API_KEY: "k", AI: voice() });
  globalThis.fetch = async () => { throw new Error("Claude must not be asked as well"); };
  const got = await all(await ask(a, "odysseus"));
  assert.equal(got.at(-1).text, "Your class starts at ten. Bring the");
  assert.deepEqual(sent.map((m) => m.type), ["warm", "ask"]);
  assert.equal(sent[1].parts, true);
});

test("a PC that only sends whole answers still works, and so does no voice at all", async () => {
  let a;
  const pc = { send(raw) { const m = JSON.parse(raw); if (m.type === "ask") setTimeout(() => a.webSocketMessage(null, JSON.stringify({ type: "answer", id: m.id, text: "[proud] Done." })), 5); } };
  const AI = { run: async (m) => { if (m.includes("whisper")) return { text: "do it" }; throw new Error("used up"); } };
  a = new Account(ctx(pc), { ANTHROPIC_API_KEY: "k", AI });
  const got = await all(await ask(a, "odysseus"));
  assert.ok(!got.some((f) => f.sound));
  assert.deepEqual([got.at(-1).face, got.at(-1).text], ["proud", "Done."]);
});

test("what it says before using a tool is spoken too, and a failure at any point still answers", async () => {
  const a = new Account(ctx(), { ANTHROPIC_API_KEY: "k", AI: voice() });
  globalThis.fetch = async () => new Response("overloaded", { status: 529 });
  const got = await all(await ask(a));
  assert.match(got.at(-1).text, /can't think right now/);
  const tool = await readClaudeStream(sse([
    { type: "message_start", message: { usage: {} } }, { type: "content_block_start", index: 0, content_block: { type: "tool_use", id: "t", name: "run_code", input: {} } },
    { type: "content_block_delta", index: 0, delta: { type: "input_json_delta", partial_json: '{"co' } }, { type: "content_block_delta", index: 0, delta: { type: "input_json_delta", partial_json: 'de":"1"}' } },
    { type: "content_block_stop", index: 0 }, { type: "message_delta", delta: { stop_reason: "tool_use" }, usage: {} }]), () => {});
  assert.deepEqual([tool.stop_reason, tool.content[0].input], ["tool_use", { code: "1" }]);
  await assert.rejects(readClaudeStream(sse(words(["cut"]).slice(0, 3)), () => {}), /broke off/);
});
