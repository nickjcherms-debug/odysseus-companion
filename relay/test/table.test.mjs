import test from "node:test";
import assert from "node:assert/strict";

globalThis.WebSocketRequestResponsePair ??= class {};
const { Account } = await import("./vars.mjs");
const { matchRule } = await import("../src/rules.js");

function fakeCtx() {
  const m = new Map();
  return {
    m, setWebSocketAutoResponse() {}, getWebSockets: () => [], waitUntil() {},
    storage: {
      get: async (k) => structuredClone(m.get(k)),
      put: async (k, v) => void (typeof k === "object" ? Object.entries(k).forEach(([a, b]) => m.set(a, structuredClone(b))) : m.set(k, structuredClone(v))),
      delete: async (k) => [].concat(k).forEach((x) => m.delete(x)),
      list: async ({ prefix }) => new Map([...m].filter(([k]) => k.startsWith(prefix))), getAlarm: async () => null, setAlarm: async () => {},
    },
  };
}

const players = (...names) => names.map((name, i) => ({ name, color: "#ff4fa3", me: i === 0, commander: "", life: 40, poison: 0, cmd: names.map(() => [0, 0]), out: false }));
const state = (id, v, extra = {}) => ({ id, v, mode: "commander", start: 40, turn: 0, round: 1, monarch: -1, initiative: -1, day: 0, over: false, winner: -1,
  started: Math.floor(Date.now() / 1000) - 1800, last: "", log: ["New commander game", "Kat -6 (34)"], players: players("Nick", "Kat", "Sam", "Alex"), ...extra });

async function setup() {
  const a = new Account(fakeCtx(), {});
  const app = await a.issue("session", "Phone"), dev = await a.issue("device", "Round");
  const call = (method, path, token, body) => a.fetch(new Request("https://odie.test" + path, {
    method, headers: token ? { Authorization: "Bearer " + token } : {}, body: body === undefined ? undefined : JSON.stringify(body) }));
  return { a, app, dev, call };
}

test("the device's game is kept, newest first, with a view link and one link per seat", async () => {
  const { app, dev, call } = await setup();
  const first = await (await call("POST", "/api/table", dev, state("aaaaaaaa", 3))).json();
  assert.match(first.code, /^[A-Za-z0-9]{10}$/);
  assert.equal(first.seats.length, 4);
  await call("POST", "/api/table", dev, state("aaaaaaaa", 2, { round: 9 }));
  const got = await (await call("GET", "/api/table", app)).json();
  assert.equal(got.state.v, 3);
  assert.equal(got.code, first.code);
  assert.equal((await call("POST", "/api/table", app, state("aaaaaaaa", 4))).status, 403);  // only the device posts games

  const view = await call("GET", `/t/${first.code}/state`);
  const pub = await view.json();
  assert.equal(pub.players[1].name, "Kat");
  assert.equal(pub.log, undefined);
  assert.equal(pub.seat, -1);
  const page = await call("GET", `/t/${first.code}`);
  assert.match(page.headers.get("content-type"), /text\/html/);
  assert.match(page.headers.get("content-security-policy"), /default-src 'none'/);

  const again = await (await call("POST", "/api/table", dev, state("bbbbbbbb", 1))).json();
  assert.notEqual(again.code, first.code);
  assert.equal((await call("GET", `/t/${first.code}/state`)).status, 404);
  assert.equal((await call("GET", `/t/${first.seats[0]}`)).status, 404);
  assert.equal((await call("GET", "/t/zzzzzzzzzz/state")).status, 404);
});

test("the phone's actions wait in the inbox for the device, which can also wait for them", async () => {
  const { a, app, dev, call } = await setup();
  await call("POST", "/api/table", dev, state("aaaaaaaa", 1));
  assert.equal((await call("POST", "/api/table/do", app, { a: "life", p: 1, n: "x" })).status, 400);
  assert.equal((await call("POST", "/api/table/do", app, { a: "drop tables" })).status, 400);
  assert.equal((await call("POST", "/api/table/do", app, { a: "life", p: 1, n: -5 })).status, 200);
  assert.deepEqual((await (await call("GET", "/api/table/inbox", dev)).json()).actions, [{ a: "life", p: 1, n: -5 }]);
  assert.equal((await call("GET", "/api/table/inbox", app)).status, 403);

  a.inboxWaitMs = 30;
  const t = Date.now();
  assert.deepEqual((await (await call("GET", "/api/table/inbox", dev)).json()).actions, []);
  assert.ok(Date.now() - t >= 25);
  a.inboxWaitMs = 5000;
  const waiting = call("GET", "/api/table/inbox", dev);
  await new Promise((r) => setTimeout(r, 10));
  await call("POST", "/api/table/do", app, { a: "turn" });
  assert.deepEqual((await (await waiting).json()).actions, [{ a: "turn" }]);

  for (let i = 0; i < 55; i++) await call("POST", "/api/table/do", app, { a: "life", p: 0, n: i });
  const many = (await (await call("GET", "/api/table/inbox", dev)).json()).actions;
  assert.equal(many.length, 50);
  assert.equal(many[0].n, 5);
});

test("family members can't change the game", async () => {
  const a = new Account(fakeCtx(), {});
  await a.store.put("member", { id: "0123456789abcdef", name: "Kat" });
  const t = await a.issue("session", "Kat's phone");
  const r = await a.fetch(new Request("https://odie.test/api/table/do", { method: "POST", headers: { Authorization: "Bearer " + t }, body: JSON.stringify({ a: "turn" }) }));
  assert.equal(r.status, 403);
});

test("a seat's link changes only that seat; the view link changes nothing", async () => {
  const { dev, call } = await setup();
  const { code, seats } = await (await call("POST", "/api/table", dev, state("aaaaaaaa", 1))).json();
  assert.equal((await (await call("GET", `/t/${seats[1]}/state`)).json()).seat, 1);
  assert.equal((await call("POST", `/t/${seats[1]}/do`, null, { a: "life", n: -3 })).status, 200);
  assert.equal((await call("POST", `/t/${seats[1]}/do`, null, { a: "life", n: -1 })).status, 429);  // one a second
  assert.equal((await call("POST", `/t/${seats[2]}/do`, null, { a: "cmd", from: 0, partner: 0, n: 2 })).status, 200);
  assert.equal((await call("POST", `/t/${seats[3]}/do`, null, { a: "turn" })).status, 403);
  assert.equal((await call("POST", `/t/${seats[3]}/do`, null, { a: "cmd", from: 3, n: 2 })).status, 400);
  assert.equal((await call("POST", `/t/${code}/do`, null, { a: "life", n: -1 })).status, 403);
  const { actions } = await (await call("GET", "/api/table/inbox", dev)).json();
  assert.deepEqual(actions, [{ a: "life", p: 1, n: -3 }, { a: "cmd", p: 2, from: 0, partner: 0, n: 2 }]);
});

test("a finished game goes in the history, and its links stop", async () => {
  const { a, app, dev, call } = await setup();
  const { code } = await (await call("POST", "/api/table", dev, state("aaaaaaaa", 1))).json();
  await call("POST", "/api/table", dev, state("aaaaaaaa", 9, { over: true, winner: 2 }));
  await call("POST", "/api/table", dev, state("aaaaaaaa", 10, { over: true, winner: 2 }));  // undo-redo of the end doesn't count twice
  const games = await (await call("GET", "/api/table/games", app)).json();
  assert.equal(games.length, 1);
  assert.equal(games[0].winner, "Sam");
  assert.equal(games[0].minutes, 30);
  assert.equal((await call("GET", `/t/${code}/state`)).status, 404);
  assert.match((await a.reply("who won the last game")).text, /Sam won/);
  assert.match((await a.reply("how many games has Sam won")).text, /Sam has won 1 game/);
});

test("the playgroup: up to 12 names with colors", async () => {
  const { app, call } = await setup();
  const group = [{ name: "Nick", color: "#ff4fa3", me: true }, { name: "Kat", color: "#55aaff" }, { name: "Sam", color: "#ffcc33" }];
  assert.equal((await call("PUT", "/api/playgroup", app, group)).status, 200);
  assert.deepEqual(await (await call("GET", "/api/playgroup", app)).json(), group.map((p) => ({ me: false, ...p })));
  const lots = Array.from({ length: 13 }, (_, i) => ({ name: "P" + i, color: "#ffffff" }));
  assert.equal((await call("PUT", "/api/playgroup", app, lots)).status, 400);
  assert.equal((await call("PUT", "/api/playgroup", app, [{ name: "<b>", color: "red" }])).status, 400);
});

test("table phrases become actions for the device", () => {
  const t = (s) => { const m = matchRule(s); assert.equal(m?.rule, "table", s); return m.action; };
  assert.deepEqual(t("Kat took 6 from my commander"), { a: "cmd", p: "kat", from: "me", partner: 0, n: 6 });
  assert.deepEqual(t("Hey Morpheus, Sam takes 3 from Kat's partner"), { a: "cmd", p: "sam", from: "kat", partner: 1, n: 3 });
  assert.deepEqual(t("I gain 3"), { a: "life", p: "me", n: 3 });
  assert.deepEqual(t("Alex loses five life"), { a: "life", p: "alex", n: -5 });
  assert.deepEqual(t("everyone loses 2"), { a: "all", n: -2 });
  assert.deepEqual(t("Kat gets 2 poison"), { a: "poison", p: "kat", n: 2 });
  assert.deepEqual(t("I'm the monarch"), { a: "token", t: "monarch", p: "me" });
  assert.deepEqual(t("Sam takes the initiative"), { a: "token", t: "initiative", p: "sam" });
  assert.deepEqual(t("next turn"), { a: "turn" });
  assert.deepEqual(t("undo that"), { a: "undo" });
  assert.deepEqual(t("roll a d20 plus 5"), { a: "roll", d: 20, mod: 5 });
  assert.deepEqual(t("roll a d6"), { a: "roll", d: 6, mod: 0 });
  assert.deepEqual(t("flip a coin"), { a: "coin" });
  assert.deepEqual(t("pick a random player"), { a: "pick" });
  assert.deepEqual(t("it's night"), { a: "day", to: 2 });
  assert.deepEqual(t("Kat wins"), { a: "end", winner: "kat" });
  assert.deepEqual(matchRule("start a commander game with Kat and Sam").newgame, { mode: "commander", names: "kat and sam" });
  for (const s of ["set a timer for 5 minutes", "remind me to call Kat in 5 minutes", "what time is it", "I lose my keys"]) assert.notEqual(matchRule(s)?.rule, "table", s);
});

test("a spoken new game takes names and colors from the playgroup, you first", async () => {
  const { a, app, dev, call } = await setup();
  await call("PUT", "/api/playgroup", app, [{ name: "Nick", color: "#ff4fa3", me: true }, { name: "Kat", color: "#55aaff" }, { name: "Sam", color: "#ffcc33" }]);
  const out = await a.reply("start a commander game with kat and Sam");
  assert.match(out.text, /Nick, Kat and Sam/);
  const { actions } = await (await call("GET", "/api/table/inbox", dev)).json();
  assert.deepEqual(actions, [{ a: "new", mode: "commander", players: [{ name: "Nick", color: "#ff4fa3", me: true }, { name: "Kat", color: "#55aaff" }, { name: "Sam", color: "#ffcc33" }] }]);
  await call("POST", "/api/table", dev, state("aaaaaaaa", 4));
  assert.match((await a.reply("what's Kat's life")).text, /Kat is at 40/);
});
