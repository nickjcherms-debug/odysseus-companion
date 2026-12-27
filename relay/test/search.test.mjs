import test from "node:test";
import assert from "node:assert/strict";

globalThis.WebSocketRequestResponsePair ??= class {};
const { Account } = await import("./vars.mjs");
const { matchRule } = await import("../src/rules.js");

function fakeCtx() {
  const m = new Map();
  return {
    setWebSocketAutoResponse() {}, getWebSockets: () => [], waitUntil() {},
    storage: {
      get: async (k) => structuredClone(m.get(k)),
      put: async (k, v) => void (typeof k === "object" ? Object.entries(k).forEach(([a, b]) => m.set(a, structuredClone(b))) : m.set(k, structuredClone(v))),
      delete: async (k) => [].concat(k).forEach((x) => m.delete(x)),
      list: async () => new Map(), getAlarm: async () => null, setAlarm: async () => {},
    },
  };
}

function web(down = false) {
  const asked = [];
  globalThis.fetch = async (url, init = {}) => {
    const u = String(url);
    asked.push({ u, ua: init.headers?.["User-Agent"] });
    if (down) return new Response("no", { status: 503 });
    if (u.includes("api.duckduckgo.com")) return Response.json(u.includes("zzqx") ? {} : { AbstractText: "The barn owl is a bird. It lives almost everywhere. It hunts at night. It is pale.", AbstractURL: "https://en.wikipedia.org/wiki/Barn_owl", AbstractSource: "Wikipedia" });
    if (u.includes("search/page")) return Response.json({ pages: u.includes("zzqx") ? [] : [{ key: "Barn_owl", title: "Barn owl" }] });
    if (u.includes("openverse")) return Response.json({ results: [
      { thumbnail: "https://api.openverse.org/v1/images/1/thumb/", foreign_landing_url: "https://www.flickr.com/photos/1", title: "Owl", creator: "Ann" },
      { thumbnail: "http://insecure.example/x.jpg", title: "skip me" },
    ] });
    return new Response("?", { status: 404 });
  };
  return asked;
}

test("search phrases are quick commands, with the owner's own wording", () => {
  assert.deepEqual(matchRule("Search for Barn Owls"), { rule: "search", query: "Barn Owls" });
  assert.deepEqual(matchRule("hey morpheus, look up Andy Weir"), { rule: "search", query: "Andy Weir" });
  assert.deepEqual(matchRule("who was Ada Lovelace?"), { rule: "search", query: "Ada Lovelace" });
  assert.deepEqual(matchRule("show me pictures of Red Pandas"), { rule: "images", query: "Red Pandas" });
  assert.deepEqual(matchRule("find some photos of the Golden Gate Bridge"), { rule: "images", query: "the Golden Gate Bridge" });
  assert.equal(matchRule("look up the card Sol Ring").rule, "card");
  assert.equal(matchRule("what time is it").rule, "time");
  for (const t of ["who is my sister", "tell me about our trip", "look up my calendar"]) assert.equal(matchRule(t), null, t);  // the owner's own things stay with the brain
});

test("a search answers from DuckDuckGo or Wikipedia with links; pictures come back for the phone", async () => {
  const asked = web();
  const a = new Account(fakeCtx(), {});
  const r = await a.reply("search for barn owls");
  assert.equal(r.text, "The barn owl is a bird. It lives almost everywhere. It hunts at night.");
  assert.equal(r.brain, "rule");
  assert.deepEqual(r.links.map((l) => l.url), ["https://en.wikipedia.org/wiki/Barn_owl", "https://en.wikipedia.org/wiki/Barn_owl"]);
  assert.ok(asked.every((x) => /Morpheus/.test(x.ua)));
  const p = await a.reply("show me pictures of owls");
  assert.deepEqual(p.images, [{ thumb: "https://api.openverse.org/v1/images/1/thumb/", url: "https://www.flickr.com/photos/1", title: "Owl", by: "Ann" }]);
  assert.match(p.text, /Here is a picture of owls/);
  assert.match((await a.reply("search for zzqx")).text, /couldn't find anything about zzqx/);
});

test("when search is down it says so instead of hanging", async () => {
  web(true);
  const a = new Account(fakeCtx(), {});
  const r = await a.reply("look up owls");
  assert.notEqual(r.brain, "rule");  // the rule failed, so it falls through to a brain (here: none, an apology)
});
