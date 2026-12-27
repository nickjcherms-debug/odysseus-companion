// Morpheus account: one Durable Object holding everything that links your devices.
//
// Sign in with Google (desktop and phone)
//   GET  /auth/google/start?challenge=<sha256 hex of a secret>&name=<device name>
//        -> Google consent (sign-in + Gmail, Calendar, Drive) -> /auth/google/callback
//   POST /auth/token {verifier}  -> {token, email} once the browser sign-in finishes, else 202
//   Only ODIE_OWNER_EMAIL may sign in. The app polls with its secret, so a sign-in
//   started by one app can only be collected by that app.
//
// Link the round device (it has no keyboard)
//   POST /link/start            -> {code, poll}       the device shows the code
//   POST /link/approve {code}   (signed-in app)       -> {ok}
//   POST /link/poll {poll}      -> {status: "pending"} or {status: "ok", token}
//
// Signed-in apps (Bearer token)
//   GET  /api/me                GET/PUT /api/settings      GET/PUT /api/tools, DELETE /api/tools/<id>
//   GET  /api/usage             GET /api/devices, DELETE /api/devices/<id>
//   POST /odie/ask {text, history?}     -> {face, text, brain}     (phone chat without the PC)
//   GET  /account/pc  (WebSocket, desktop app)            lets the Worker use Odysseus as the brain
//   GET  /api/memory, DELETE /api/memory/<id>, POST /api/memory/sync
//   POST /api/memory {texts}, POST /api/memory/search {query}   used by Odysseus on the owner's PC
//   POST or DELETE /api/studio/approvals, DELETE /api/studio/approvals/<id>, GET /api/studio/decisions,
//   POST /api/studio/spend   Odysseus Studio on the owner's PC: its cards in Needs you, and what it spent
//   GET  /api/approvals, POST /api/approvals/<id> {approve}   the Needs you list: sending a draft or adding
//        an event that Morpheus proposed happens only when the person taps Approve in an app
//   GET  /api/widgets, DELETE /api/widgets/<id>, POST /api/widgets/<id> {block, op}
//        op: "inc" | "dec" (counter), "toggle" (check), "ask" (button), "refresh" (live)
//
// Family (owner only): GET /api/members, PUT /api/members {email, name, cap_usd, paused},
//   DELETE /api/members/<id>. Members sign in with their own Google account and get their own
//   object: private memory (mirrored to their own Drive), their own chat, a monthly limit the owner
//   sets. They use the owner's PC brain when it's online, else the Worker's Claude within that limit.
//   The round device, linking, tools and the PC connection stay the owner's.
//
// Memory: Morpheus saves lasting facts on its own ("[remember]" lines in its replies) and summarizes
// older conversation. Each memory has an embedding, and the closest ones are given to the brain
// with every question. An "Odie Memory" folder in Google Drive mirrors them as two Markdown files;
// edits and deletions made there come back here (checked every 30 minutes, or on "sync now").
// Linked round device (Bearer token)
//   POST /odie/talk  body: 16 kHz 16-bit mono PCM -> audio/wav + X-Odie-Face / X-Odie-Text / X-Odie-Volume
//   GET  /api/settings
//
//   GET  /api/speed   how long each step of an answer takes      GET /api/pictures/now   what the PC is drawing
//
// Models and optional paid services: wrangler.toml [vars], read through config.js.
// Secrets: ANTHROPIC_API_KEY, GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, ODIE_OWNER_EMAIL.

import {
  DEFAULT_SETTINGS, OLD_DEFAULT_RATES, systemPrompt, memoryPrompt, wavHeader, splitFace, costUsd, cleanSettings, cleanTool, jwtPayload,
  extractMemories, cosine, renderMemoryFile, parseMemoryFile, diffMemories,
  cacheSavedUsd, FAST_NOTE, CODE_TOOLS, CODE_TOOL_GUIDE, cleanText, clampInt, gmailRaw, cleanEvent, cleanWidget, MAX_WIDGETS,
} from "./odie.js";
import { Speaker, readClaudeStream, readChatStream } from "./speak.js";
import { fastLane, paidVoice } from "./config.js";
import { matchRule, dueAt, sayTime, sayDate, sayCard } from "./rules.js";
import { cleanAction, cleanPlaygroup, looksLikeGame, publicState, PAGE } from "./table.js";
import { webSearch, imageSearch } from "./search.js";

const GOOGLE_SCOPES = [
  "openid", "email",
  "https://www.googleapis.com/auth/gmail.readonly",
  "https://www.googleapis.com/auth/gmail.compose",   // drafts; Morpheus never sends without asking
  "https://www.googleapis.com/auth/gmail.send",      // only the morning report, only to you (dailyReport)
  "https://www.googleapis.com/auth/calendar.events",
  "https://www.googleapis.com/auth/drive.file",      // only files Morpheus makes or you pick
].join(" ");
const MAX_PCM = 16000 * 2 * 20;
const PC_WAIT_MS = 30_000;       // phone chat: the phone waits patiently
const PC_WAIT_VOICE_MS = 10_000;  // round device: leaves time for the fallback and speech before it gives up at 45 s
const VOICE_MAX_TOKENS = 150;     // spoken replies are a sentence or two; fewer tokens, sooner speech
const CODE_MAX_TOKENS = 800;      // room for a run_code script; spoken answers still stop at a sentence or two
const CODE_ROUNDS = 2;            // run_code scripts per question before Claude must answer
const CODE_TIMEOUT_MS = 10_000;   // per script; the round device gives up at 45 s
// Code Mode (Cloudflare's @cloudflare/codemode): one tool instead of many. Claude writes a script that
// chains the tools, and it runs in a sandboxed Dynamic Worker with no internet of its own.
// Loaded on first use: the package needs the Workers runtime, and the Node tests load this file.
let codemode;
async function loadCodemode() {
  if (codemode) return codemode;
  const lib = await import("@cloudflare/codemode");
  const tool = {
    name: "run_code",
    description: CODE_TOOL_GUIDE + "\n\n" + lib.generateTypesFromJsonSchema(CODE_TOOLS),
    input_schema: { type: "object", properties: { code: { type: "string" } }, required: ["code"] },
  };
  return (codemode = { lib, tool });
}
const HISTORY = 12;
/** At most HISTORY turns of {role: user|assistant, content: text up to 4000}; anything else is dropped. */
export function cleanHistory(h) {
  if (!Array.isArray(h)) return [];
  return h
    .filter((m) => m && (m.role === "user" || m.role === "assistant") && typeof m.content === "string" && m.content.trim())
    .slice(-HISTORY)
    .map((m) => ({ role: m.role, content: m.content.slice(0, 4000) }));
}  // messages of recent conversation Claude sees
const SUMMARIZE_AT = 12;  // older messages are summarized into memory in batches this size
const RECALL = 6;  // memories given to the brain with each question
const RERANK_FROM = 20;  // the reranker picks those from this many close matches
const RERANK_WAIT_MS = 800;  // it helps, but not enough to keep the owner waiting
const FAST_CHARS = 200;  // longer questions go to the usual brain
const FAST_WAIT_MS = 3_000;  // without a word by then, the usual brain takes over
const PICTURE_STEPS = ["waiting", "checking", "unloading_ollama", "loading_flux", "loading_wan", "rendering", "ready", "failed"];
const CARD_TTL = 24 * 3600_000;
const DRIVE = "https://www.googleapis.com";
const SYNC_EVERY = 30 * 60_000;
const CODE_CHARS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789";

const json = (obj, status = 200) =>
  new Response(JSON.stringify(obj), { status, headers: { "content-type": "application/json" } });
const page = (title, body) =>
  new Response(`<!doctype html><meta name="viewport" content="width=device-width"><title>${title}</title>`
    + `<body style="font:18px system-ui;background:#0C0A10;color:#F4EEF6;display:grid;place-items:center;min-height:90vh;text-align:center">`
    + `<div><h1 style="color:#FF4FA3">${title}</h1><p>${body}</p></div>`, { headers: { "content-type": "text/html" } });
// 10 letters and digits for a players' link. 62 isn't a power of two; the tiny bias doesn't matter for a guess-proof code.
const shareCode = () => [...crypto.getRandomValues(new Uint8Array(10))].map((b) => "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"[b % 62]).join("");
const cap = (n) => (typeof n === "number" ? `seat ${n + 1}` : n === "me" ? "You" : n.replace(/\b\w/g, (c) => c.toUpperCase()));
function sayAction(a) {
  const amount = (n) => `${Math.abs(n)}`;
  switch (a.a) {
    case "life": return `${cap(a.p)} ${a.n >= 0 ? "gain" + (a.p === "me" ? "" : "s") : "lose" + (a.p === "me" ? "" : "s")} ${amount(a.n)}.`;
    case "all": return `Everyone ${a.n >= 0 ? "gains" : "loses"} ${amount(a.n)}.`;
    case "cmd": return `${cap(a.p)} take${a.p === "me" ? "" : "s"} ${a.n} from ${a.from === "me" ? "your" : cap(a.from) + "'s"} ${a.partner ? "partner" : "commander"}.`;
    case "poison": return `${cap(a.p)} get${a.p === "me" ? "" : "s"} ${a.n} poison.`;
    case "token": return a.p === "me" ? `You're ${a.t === "monarch" ? "the monarch" : "taking the initiative"}.` : `${cap(a.p)} ${a.t === "monarch" ? "is the monarch" : "takes the initiative"}.`;
    case "turn": return "Next turn.";
    case "undo": return "Undone.";
    case "roll": return `Rolling a d${a.d}. It's on the screen.`;
    case "coin": return "Flipping. It's on the screen.";
    case "pick": return "Picking. It's on the screen.";
    case "day": return a.to === 2 ? "It's night." : "It's day.";
    case "end": return a.winner ? `${cap(a.winner)} win${a.winner === "me" ? "" : "s"}. Good game.` : "Game over. Good game.";
    default: return "Done.";
  }
}

const randomHex = (n) => [...crypto.getRandomValues(new Uint8Array(n))].map((b) => b.toString(16).padStart(2, "0")).join("");
const month = () => new Date().toISOString().slice(0, 7);
// The time zone's offset from UTC right now, in seconds (the device keeps no time zone rules; it asks every minute).
export function utcOffset(timeZone, now = new Date()) {
  const p = Object.fromEntries(new Intl.DateTimeFormat("en-US", { timeZone, hourCycle: "h23", year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", second: "2-digit" }).formatToParts(now).map((x) => [x.type, x.value]));
  return Math.round((Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute, p.second) - Math.floor(now.getTime() / 1000) * 1000) / 1000);
}
const localDay = (timeZone, now = new Date()) => new Intl.DateTimeFormat("sv-SE", { timeZone }).format(now);

// Seconds until the next midnight in timeZone. shortcut: on a clock-change night it's an hour off, which only moves one update.
export function untilMidnight(timeZone, now = new Date()) {
  const [h, m, s] = new Intl.DateTimeFormat("en-GB", { timeZone, hour12: false, hour: "2-digit", minute: "2-digit", second: "2-digit" })
    .format(now).split(":").map(Number);
  return 86400 - ((h % 24) * 3600 + m * 60 + s);
}
const escapeHtml = (s) => String(s).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);

export async function sha256Hex(text) {
  const d = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return [...new Uint8Array(d)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

export class Account {
  constructor(ctx, env) {
    this.ctx = ctx;
    this.env = env;
    this.store = ctx.storage;
    this.waiting = new Map();  // Odysseus requests waiting for the PC's answer
    this.parts = new Map();    // and where its words go as they arrive
    this.ctx.setWebSocketAutoResponse(new WebSocketRequestResponsePair("ping", "pong"));
  }

  async fetch(request) {
    const url = new URL(request.url);
    const p = url.pathname;
    try {
      if (p === "/auth/google/start") return await this.googleStart(url);
      if (p === "/auth/google/callback") return await this.googleCallback(url);
      if (p === "/auth/token" && request.method === "POST") return await this.collectToken(request);
      if (p === "/link/start" && request.method === "POST") return await this.linkStart();
      if (p === "/link/poll" && request.method === "POST") return await this.linkPoll(request);

      if (p.startsWith("/internal/")) return await this.internal(p, request);  // only other Morpheus objects reach these
      if (p.startsWith("/t/")) return await this.tablePublic(p, request);       // the players' page: its code is the key

      const who = await this.auth(request);
      if (!who) return json({ error: "Sign in again" }, 401);
      const app = who.kind === "session";
      const member = await this.store.get("member");
      if (member && /^\/(link\/|account\/pc|odie\/talk|api\/members|api\/tools|api\/studio\/)/.test(p)) {
        return json({ error: "Only the person who set up this Morpheus can do that" }, 403);
      }

      if (p === "/odie/talk" && request.method === "POST") return await this.talk(request);
      if (p === "/api/settings" && request.method === "GET") return json({ ...(await this.settings()), pc_models: this.env.PC_MODELS, report: (await this.store.get("report:status")) || null });
      if (p === "/api/speed" && request.method === "GET") return json(await this.speed());
      if (p === "/api/update-wait" && request.method === "GET") return await this.updateWait(url, who);
      if (p === "/api/device-cmd" && request.method === "POST") {  // clock face and always-on choices from the apps
        if (member) return json({ error: "Only the person who set up this Morpheus can do that" }, 403);
        const b = await request.json().catch(() => ({}));
        const cmd = {};
        if (["morpheus", "digital", "analog", "robot"].includes(b.face)) cmd.face = b.face;
        if (["charging", "always", "never"].includes(b.aod)) cmd.aod = b.aod;
        if (!Object.keys(cmd).length) return json({ error: "Choose a face or an always-on setting" }, 400);
        await this.deviceDo(cmd);
        return json({ ok: true });
      }
      if (p === "/api/device-update" && request.method === "GET") {
        return json({ ...((await this.store.get("device:build")) || {}), status: (await this.store.get("device:status")) || null, steps: (await this.store.get("steps:days")) || {} });
      }
      if (p === "/api/device" && request.method === "POST") {  // the round device's check-in: its battery, and what to do
        if (who.kind !== "device") return json({ error: "Round device only" }, 403);
        const b = await request.json().catch(() => ({}));
        const steps = Number.isInteger(b.steps) && b.steps >= 0 && b.steps < 200_000 ? b.steps : null;
        const day = /^\d{4}-\d{2}-\d{2}$/.test(b.steps_day) ? b.steps_day : null;
        await this.store.put("device:status", { battery: Number.isInteger(b.battery) && b.battery >= 0 && b.battery <= 100 ? b.battery : null,
          charging: b.charging === true, on_battery: b.on_battery === true, brightness: clampInt(b.brightness, 5, 100, 100),
          steps, steps_day: day, face: ["morpheus", "digital", "analog", "robot"].includes(b.face) ? b.face : null, aod: ["charging", "always", "never"].includes(b.aod) ? b.aod : null,
          timers: clampInt(b.timers, 0, 9, 0), alarms: clampInt(b.alarms, 0, 9, 0), at: Date.now() });
        if (steps !== null && day) {  // a week of daily totals
          const week = { ...((await this.store.get("steps:days")) || {}), [day]: steps };
          await this.store.put("steps:days", Object.fromEntries(Object.entries(week).sort().slice(-8)));
        }
        return json({ ...(await this.takeDeviceCmd()), utc_offset: utcOffset((await this.settings()).timezone) });
      }
      if (p === "/api/table" && request.method === "POST") {
        return who.kind === "device" ? await this.tablePost(await request.json().catch(() => null), url) : json({ error: "Round device only" }, 403);
      }
      if (p === "/api/table/inbox" && request.method === "GET") {
        return who.kind === "device" ? json({ actions: await this.tableWait() }) : json({ error: "Round device only" }, 403);
      }
      // The round screen shows and taps widgets; removing one is done by voice or in an app.
      if (p === "/api/widgets" && request.method === "GET") return json(await this.widgets());
      if (p.startsWith("/api/widgets/") && request.method === "POST") return await this.widgetAct(p.slice(13), await request.json());
      if (!app) return json({ error: "Not allowed from the round device" }, 403);
      if (p === "/api/changes" && request.method === "POST") {
        return member ? json({ error: "Only the person who set up this Morpheus can do that" }, 403) : await this.addChanges(await request.json());
      }

      if (p === "/api/table" && request.method === "GET") {
        const c = await this.store.get("table:codes");
        return json({ state: (await this.store.get("table:state")) || null, code: c?.view || null, seats: c?.seats || [], base: url.origin,
          pending: ((await this.store.get("table:inbox")) || []).length });
      }
      if (p === "/api/table/games" && request.method === "GET") return json((await this.store.get("table:games")) || []);
      if (p === "/api/playgroup" && request.method === "GET") return json((await this.store.get("playgroup")) || []);
      if ((p === "/api/table/do" || p === "/api/playgroup") && member) return json({ error: "Only the person who set up this Morpheus can do that" }, 403);
      if (p === "/api/table/do" && request.method === "POST") {
        const a = cleanAction(await request.json().catch(() => null));
        if (!a) return json({ error: "Not a game action" }, 400);
        await this.tableSend(a);
        return json({ ok: true });
      }
      if (p === "/api/playgroup" && request.method === "PUT") {
        const list = cleanPlaygroup(await request.json().catch(() => null));
        if (!list) return json({ error: "Up to 12 players, each with a name (24 letters at most) and a color like #ff4fa3" }, 400);
        await this.store.put("playgroup", list);
        return json({ ok: true });
      }

      if (p === "/link/approve" && request.method === "POST") return await this.linkApprove(request);
      if (p === "/api/me") {
        return json({ email: (await this.store.get("google"))?.email || null, name: who.name, role: member ? "member" : "owner" });
      }
      if (p === "/api/settings" && request.method === "PUT") {
        const input = await request.json();
        const before = await this.settings();
        if (member) for (const k of ["monthly_cap_usd", "paused", "rates", "model"]) delete input[k];  // the owner's to set
        const s = cleanSettings(input, before);
        if (s.model === this.env.CLAUDE_MODEL) delete s.model;  // so it follows wrangler.toml when that changes
        await this.store.put("settings", s);
        if (!member && s.paused !== before.paused) await this.pushPolicies();
        return json(await this.settings());
      }
      if (p === "/api/approvals" && request.method === "GET") return app ? json(await this.approvals()) : json({ error: "Apps only" }, 403);
      if (p.startsWith("/api/approvals/") && request.method === "POST") {
        if (!app) return json({ error: "Approve from the phone or desktop app" }, 403);
        return await this.decide(p.slice(15), (await request.json()).approve === true);
      }
      if (p.startsWith("/api/widgets/") && request.method === "DELETE") return json(await this.removeWidget(p.slice(13)));
      if (p === "/api/members" && request.method === "GET") return json(await this.memberReport());
      if (p === "/api/members" && request.method === "PUT") return await this.saveMember(await request.json());
      if (p.startsWith("/api/members/") && request.method === "DELETE") return await this.removeMember(p.slice(13));
      if (p === "/api/tools" && request.method === "GET") return json(await this.tools());
      if (p === "/api/tools" && request.method === "PUT") return await this.saveTool(request);
      if (p.startsWith("/api/tools/") && request.method === "DELETE") {
        const id = p.slice("/api/tools/".length);
        await this.store.put("tools", (await this.tools()).filter((t) => t.id !== id));
        return json({ ok: true });
      }
      if (p === "/api/usage") return json(await this.usageReport());
      if (p === "/api/memory" && request.method === "GET") {
        return json({ items: await this.memories(), replaced: (await this.store.get("replaced")) || [], drive: (await this.store.get("drive:status")) || {} });
      }
      if (p.startsWith("/api/memory/") && request.method === "DELETE") {
        await this.forget([p.slice("/api/memory/".length)]);
        await this.memoryChanged();
        return json({ ok: true });
      }
      if (p === "/api/memory" && request.method === "POST") {
        const { texts } = await request.json();
        if (!Array.isArray(texts) || !texts.length || texts.length > 100
          || !texts.every((t) => typeof t === "string" && t.trim() && t.length <= 2000)) return json({ error: "Nothing to remember" }, 400);
        // One fact replaces an older one that says nearly the same, as Morpheus's own do. A copied list is kept as written.
        const clean = texts.map((t) => t.replace(/\s+/g, " ").trim());  // the Drive file has one line for each
        for (const t of clean) await this.remember("fact", t, { sync: clean.length === 1 });
        await this.memoryChanged();
        return json({ added: texts.length });
      }
      if (p === "/api/memory/search" && request.method === "POST") {
        const { query } = await request.json();
        if (typeof query !== "string" || !query.trim() || query.length > 2000) return json({ error: "Say what to look for" }, 400);
        return json({ items: (await this.recall(query.trim())).map(({ id, kind, text }) => ({ id, kind, text })) });
      }
      if (p === "/api/studio/approvals" && request.method === "DELETE") {  // the PC app started again: its old cards are dead
        await this.store.put("approvals", (await this.approvals()).filter((a) => a.kind !== "studio"));
        await this.store.delete("studio:decisions");
        return json({ ok: true });
      }
      if (p === "/api/studio/approvals" && request.method === "POST") return await this.studioCard(await request.json());
      if (p.startsWith("/api/studio/approvals/") && request.method === "DELETE") {
        const id = p.slice("/api/studio/approvals/".length);
        await this.store.put("approvals", (await this.approvals()).filter((a) => a.kind !== "studio" || a.id !== id));
        return json({ ok: true });
      }
      if (p === "/api/studio/decisions" && request.method === "GET") {
        const list = (await this.store.get("studio:decisions")) || [];
        if (list.length) await this.store.delete("studio:decisions");
        return json(list);
      }
      if (p === "/api/studio/spend" && request.method === "POST") {
        const { cost_usd: cost } = await request.json();
        if (typeof cost !== "number" || !(cost >= 0 && cost <= 20)) return json({ error: "Not an amount" }, 400);
        await this.addUsage({ pc_usd: cost });
        return json(await this.usageReport());
      }
      if (p === "/api/memory/sync" && request.method === "POST") {
        await this.syncDrive();
        return json((await this.store.get("drive:status")) || {});
      }
      if (p === "/api/pictures/now" && request.method === "GET") {  // what the PC's graphics card is making, for the phone
        const m = await this.store.get("making");
        return json({ now: m && Date.now() - m.at < (["ready", "failed"].includes(m.step) ? 60_000 : 15 * 60_000) ? m : null });
      }
      if (p === "/api/devices" && request.method === "GET") return json(await this.devices());
      if (p.startsWith("/api/devices/") && request.method === "DELETE") return await this.removeDevice(p.slice(13));
      if (p === "/odie/ask" && request.method === "POST") {
        const { text, history } = await request.json();
        if (typeof text !== "string" || !text.trim() || text.length > 4000) return json({ error: "Say something" }, 400);
        // The phone sends the open conversation, so a new chat starts fresh and an old one carries on.
        if (history !== undefined) await this.store.put("history", cleanHistory(history));
        return json(await this.reply(text.trim()));
      }
      if (p === "/account/pc" && request.headers.get("Upgrade") === "websocket") {
        for (const ws of this.ctx.getWebSockets("pc")) ws.close(4000, "Another PC connected");
        const pair = new WebSocketPair();
        this.ctx.acceptWebSocket(pair[1], ["pc"]);
        return new Response(null, { status: 101, webSocket: pair[0] });
      }
      return json({ error: "Not found" }, 404);
    } catch (e) {
      console.error("account:", p, e.stack || e.message);
      return json({ error: "Something went wrong" }, 500);
    }
  }

  // ---- tokens ---------------------------------------------------------------
  async auth(request) {
    const h = request.headers.get("Authorization") || "";
    if (!h.startsWith("Bearer ")) return null;
    const key = "tok:" + (await sha256Hex(h.slice(7).trim()));
    const entry = await this.store.get(key);
    if (!entry) {
      console.warn("auth: token not recognized", new URL(request.url).pathname);  // never the token itself
      return null;
    }
    if (Date.now() - (entry.seen || 0) > 3600_000) await this.store.put(key, { ...entry, seen: Date.now() });
    return entry;
  }

  async issue(kind, name) {
    const member = await this.store.get("member");
    const token = (member ? member.id + "." : "") + randomHex(32);
    const id = randomHex(8);
    const sha = await sha256Hex(token);
    await this.store.put({ ["tok:" + sha]: { kind, id, name, created: Date.now(), seen: Date.now() }, ["dev:" + id]: sha });
    return token;
  }

  async devices() {
    const list = [...(await this.store.list({ prefix: "tok:" })).values()];
    return list.map(({ kind, id, name, created, seen }) => ({ kind, id, name, created, seen }));
  }

  async removeDevice(id) {
    const sha = await this.store.get("dev:" + id);
    if (!sha) return json({ error: "No such device" }, 404);
    await this.store.delete(["tok:" + sha, "dev:" + id]);
    return json({ ok: true });
  }

  // ---- Google sign-in ---------------------------------------------------------
  async googleStart(url) {
    const challenge = url.searchParams.get("challenge") || "";
    if (!/^[a-f0-9]{64}$/.test(challenge)) return page("Can't sign in", "Start the sign-in from the Morph app.");
    const name = (url.searchParams.get("name") || "App").slice(0, 40);
    const state = randomHex(16);
    await this.store.put("oauth:" + state, { challenge, name, exp: Date.now() + 600_000 });
    const g = new URL("https://accounts.google.com/o/oauth2/v2/auth");
    g.search = new URLSearchParams({
      client_id: this.env.GOOGLE_CLIENT_ID,
      redirect_uri: url.origin + "/auth/google/callback",
      response_type: "code",
      scope: GOOGLE_SCOPES,
      access_type: "offline",
      prompt: "consent",
      include_granted_scopes: "true",
      state,
    });
    return Response.redirect(g.toString(), 302);
  }

  async googleCallback(url) {
    const state = url.searchParams.get("state") || "";
    const pending = await this.store.get("oauth:" + state);
    await this.store.delete("oauth:" + state);
    if (!pending || pending.exp < Date.now()) return page("Sign-in expired", "Start again from the Morph app.");
    const code = url.searchParams.get("code");
    if (!code) return page("Sign-in cancelled", "You can close this tab.");

    const r = await fetch("https://oauth2.googleapis.com/token", {
      method: "POST",
      headers: { "content-type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({
        code, client_id: this.env.GOOGLE_CLIENT_ID, client_secret: this.env.GOOGLE_CLIENT_SECRET,
        redirect_uri: url.origin + "/auth/google/callback", grant_type: "authorization_code",
      }),
    });
    const t = await r.json();
    if (!r.ok || !t.id_token) return page("Google sign-in failed", "Try again in a moment.");
    const who = jwtPayload(t.id_token);
    const owner = (this.env.ODIE_OWNER_EMAIL || "").trim().toLowerCase();
    const email = (who.email || "").toLowerCase();
    if (owner && who.email_verified && email !== owner) {  // maybe a family member
      const m = (await this.members()).find((x) => x.email === email);
      if (!m) return page("Not on this Morpheus", `${escapeHtml(who.email)} hasn't been invited. Ask whoever set up Morpheus to add you.`);
      if (m.paused) return page("Paused", "Your Morpheus access is paused. Ask whoever set up Morpheus to turn it back on.");
      const r = await this.memberStub(m.id).fetch("https://odie/internal/signin", {
        method: "POST",
        body: JSON.stringify({ id: m.id, name: pending.name, email: who.email, refresh_token: t.refresh_token, scope: t.scope,
          policy: await this.policyFor(m) }),
      });
      const { token } = await r.json();
      await this.store.put("pending:" + pending.challenge, { token, email: who.email, exp: Date.now() + 600_000 });
      return page("You're signed in", `Welcome, ${escapeHtml(m.name || who.email)}. Go back to the Morph app; you can close this tab.`);
    }
    if (!owner || !who.email_verified || email !== owner) {
      return page("Not your Morpheus", `${escapeHtml(who.email)} isn't the account this Morpheus belongs to.`);
    }
    const old = (await this.store.get("google")) || {};
    await this.store.put("google", {
      email: who.email,
      refresh_token: t.refresh_token || old.refresh_token,
      scope: t.scope,
    });
    this.access = null;
    if (!(await this.ctx.storage.getAlarm())) await this.ctx.storage.setAlarm(Date.now() + 5_000);
    const token = await this.issue("session", pending.name);
    await this.store.put("pending:" + pending.challenge, { token, email: who.email, exp: Date.now() + 600_000 });
    return page("You're signed in", `Signed in as ${escapeHtml(who.email)}. Go back to the Morph app; you can close this tab.`);
  }

  async collectToken(request) {
    const { verifier } = await request.json();
    if (typeof verifier !== "string" || verifier.length < 32) return json({ error: "Bad request" }, 400);
    const key = "pending:" + (await sha256Hex(verifier));
    const got = await this.store.get(key);
    if (!got || got.exp < Date.now()) return json({ status: "pending" }, 202);
    await this.store.delete(key);
    return json({ token: got.token, email: got.email });
  }

  // ---- linking the round device -----------------------------------------------
  async linkStart() {
    const bytes = crypto.getRandomValues(new Uint8Array(6));
    const code = [...bytes].map((b) => CODE_CHARS[b % CODE_CHARS.length]).join("");
    const poll = randomHex(32);
    await this.store.put({ ["link:" + code]: { poll, exp: Date.now() + 600_000 }, ["poll:" + poll]: code });
    return json({ code, poll });
  }

  async linkApprove(request) {
    const { code, name } = await request.json();
    const key = "link:" + String(code || "").toUpperCase().replace(/[^A-Z0-9]/g, "");
    const link = await this.store.get(key);
    if (!link || link.exp < Date.now()) return json({ error: "That code isn't on any device right now" }, 404);
    link.token = await this.issue("device", String(name || "Round device").slice(0, 40));
    await this.store.put(key, link);
    return json({ ok: true });
  }

  async linkPoll(request) {
    const { poll } = await request.json();
    const code = await this.store.get("poll:" + poll);
    const link = code && (await this.store.get("link:" + code));
    if (!link || link.exp < Date.now()) return json({ status: "expired" }, 410);
    if (!link.token) return json({ status: "pending" });
    // The answer can get lost on the way (a slow or dropped connection), so the device may ask again: keep giving
    // the same token for two minutes, then forget the code.
    if (!link.given) {
      link.given = Date.now();
      link.exp = Math.min(link.exp, link.given + 120_000);
      await this.store.put("link:" + code, link);
    }
    return json({ status: "ok", token: link.token });
  }

  // ---- settings, tools, usage --------------------------------------------------
  async settings() {
    const s = (await this.store.get("settings")) || {};
    if (s.model && s.model === this.env.CLAUDE_MODEL) {  // saved before models moved to wrangler.toml, without ever being chosen
      delete s.model;
      await this.store.put("settings", s);
    }
    const rates = { ...s.rates };
    for (const [k, old] of Object.entries(OLD_DEFAULT_RATES)) if (rates[k] === old) delete rates[k];
    const out = { ...DEFAULT_SETTINGS, model: this.env.CLAUDE_MODEL, ...s, rates: { ...DEFAULT_SETTINGS.rates, ...rates } };
    const policy = await this.store.get("policy");  // a family member: the owner sets these
    if (policy) Object.assign(out, { monthly_cap_usd: policy.cap_usd, paused: policy.paused, rates: policy.rates || out.rates });
    return out;
  }

  async tools() {
    return (await this.store.get("tools")) || [];
  }

  async saveTool(request) {
    const tool = cleanTool(await request.json());
    if (!tool) return json({ error: "A tool needs a name and instructions" }, 400);
    const list = (await this.tools()).filter((t) => t.id !== tool.id);
    if (list.length >= 100) return json({ error: "100 tools at most" }, 400);
    list.push(tool);
    await this.store.put("tools", list);
    return json(tool);
  }

  // One at a time: several sentences are spoken at once, and each adds its cost.
  addUsage(delta) {
    return (this.adding = (this.adding || Promise.resolve()).catch(() => {}).then(async () => {
      const key = "usage:" + month();
      const u = (await this.store.get(key)) || {};
      for (const [k, v] of Object.entries(delta)) u[k] = (u[k] || 0) + v;
      await this.store.put(key, u);
    }));
  }

  // ---- family -------------------------------------------------------------------------
  memberStub(id) { return this.env.ACCOUNTS.get(this.env.ACCOUNTS.idFromName("member:" + id)); }
  ownerStub() { return this.env.ACCOUNTS.get(this.env.ACCOUNTS.idFromName("owner")); }
  async members() { return (await this.store.get("members")) || []; }

  async policyFor(m) {
    const s = await this.settings();
    return { cap_usd: m.cap_usd, paused: !!(m.paused || s.paused), rates: s.rates };
  }

  async pushPolicies() {
    for (const m of await this.members()) {
      await this.memberStub(m.id).fetch("https://odie/internal/policy", { method: "POST", body: JSON.stringify(await this.policyFor(m)) });
    }
  }

  async memberReport() {
    const list = [];
    for (const m of await this.members()) {
      const r = await this.memberStub(m.id).fetch("https://odie/internal/usage", { method: "POST" });
      const u = r.ok ? await r.json() : {};
      list.push({ ...m, spent_usd: u.months?.[0]?.month === month() ? u.months[0].cost_usd : 0, signed_in: !!u.signed_in });
    }
    return list;
  }

  async saveMember(input) {
    const email = String(input.email || "").trim().toLowerCase();
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email) || email.length > 120) return json({ error: "Enter their Google email address" }, 400);
    if (email === (this.env.ODIE_OWNER_EMAIL || "").trim().toLowerCase()) return json({ error: "That's you, the owner" }, 400);
    const cap = Number(input.cap_usd ?? 5);
    if (!(cap >= 0 && cap <= 100)) return json({ error: "The monthly limit must be $0 to $100" }, 400);
    const list = await this.members();
    let m = list.find((x) => x.email === email);
    if (!m) {
      if (list.length >= 10) return json({ error: "Morpheus supports up to 10 family members" }, 400);
      m = { id: randomHex(8), email, added: Date.now() };
      list.push(m);
    }
    Object.assign(m, { name: String(input.name || email.split("@")[0]).slice(0, 40), cap_usd: cap, paused: !!input.paused });
    await this.store.put("members", list);
    await this.memberStub(m.id).fetch("https://odie/internal/policy", { method: "POST", body: JSON.stringify(await this.policyFor(m)) });
    return json(m);
  }

  async removeMember(id) {
    const list = await this.members();
    if (!list.some((m) => m.id === id)) return json({ error: "No such family member" }, 404);
    await this.memberStub(id).fetch("https://odie/internal/wipe", { method: "POST" });
    await this.store.put("members", list.filter((m) => m.id !== id));
    return json({ ok: true });
  }

  // Calls between Morpheus's own objects. index.js never routes /internal/ from outside.
  async internal(p, request) {
    const body = request.method === "POST" ? await request.json().catch(() => ({})) : {};
    if (p === "/internal/signin") {
      const old = (await this.store.get("google")) || {};
      await this.store.put({
        member: { id: body.id },
        policy: body.policy,
        google: { email: body.email, refresh_token: body.refresh_token || old.refresh_token, scope: body.scope },
      });
      this.access = null;
      if (!(await this.ctx.storage.getAlarm())) await this.ctx.storage.setAlarm(Date.now() + 5_000);
      return json({ token: await this.issue("session", body.name) });
    }
    if (p === "/internal/policy") {
      await this.store.put("policy", body);
      return json({ ok: true });
    }
    if (p === "/internal/usage") return json({ ...(await this.usageReport()), signed_in: !!(await this.store.get("google")) });
    if (p === "/internal/wipe") {
      await this.ctx.storage.deleteAlarm?.();
      await this.ctx.storage.deleteAll();
      return json({ ok: true });
    }
    if (p === "/internal/pc") return json({ connected: await this.pcConnected() });
    if (p === "/internal/askpc") {
      const answer = await this.askBridge(body.ask, Math.min(Number(body.waitMs) || PC_WAIT_MS, PC_WAIT_MS)).catch(() => null);
      return answer ? json(answer) : json({ error: "PC unavailable" }, 503);
    }
    return json({ error: "Not found" }, 404);
  }

  async usageReport() {
    const s = await this.settings();
    const months = [...(await this.store.list({ prefix: "usage:", reverse: true, limit: 6 })).entries()]
      .map(([k, u]) => ({ month: k.slice(6), ...u, cost_usd: Math.round(costUsd(u, s.rates) * 100) / 100, cache_saved_usd: Math.round(cacheSavedUsd(u, s.rates) * 1e4) / 1e4 }));
    return { cap_usd: s.monthly_cap_usd, months };
  }

  async overBudget(s) {
    return costUsd((await this.store.get("usage:" + month())) || {}, s.rates) >= s.monthly_cap_usd;
  }

  // ---- the brain ----------------------------------------------------------------
  // voice: the round device is waiting on the line, so the PC gets less time before the Worker answers itself.
  // say: called with pieces of the answer as they're written. mark: called with the name of each step as it ends.
  async reply(text, { voice = false, showing = "", say = null, mark = () => {} } = {}) {
    this.shown = null;  // set by the showWidget tool during this answer
    const quick = matchRule(text);
    if (quick) {
      const out = await this.runRule(quick).catch((e) => (console.error("rule:", quick.rule, e.message), null));
      if (out) {
        await this.addUsage({ rules: 1 });
        say?.(`[${out.face}] ${out.text}`);
        return { ...out, brain: "rule" };
      }
    }
    const s = await this.settings();
    if (s.paused) return { face: "confused", text: "I'm paused. Turn me back on from the desktop app.", brain: "paused" };
    if (await this.overBudget(s)) {
      return { face: "confused", text: "I've hit this month's budget. Raise the cap in settings if you need me.", brain: "cap" };
    }
    const history = (await this.store.get("history")) || [];
    const recalled = await this.recall(text).catch((e) => (console.error("recall:", e.message), []));
    mark("remembered");
    let said = "";
    const tell = say && ((piece) => { said += piece; say(piece); });
    let raw, brain = s.brain, cost;
    const onScreen = showing && (await this.widgets()).find((w) => w.id === showing);
    const widgetTalk = this.env.LOADER && s.brain === "auto"
      && (await this.aboutWidgets(text) || (onScreen && /\b(this|it|that|here)\b/i.test(text)));
    const lane = voice && s.brain !== "odysseus" && !onScreen && !widgetTalk && text.length <= FAST_CHARS && fastLane(this.env);
    if (lane) {
      raw = await this.fast(lane, s, recalled, [...history, { role: "user", content: text }], tell)
        .catch((e) => (console.error("fast lane:", e.message), said || null));  // a break partway isn't started over
      if (raw != null) brain = "fast";
      if (raw != null && !said) say?.(raw);
    }
    if (raw == null && (s.brain === "odysseus" || (s.brain === "auto" && !widgetTalk))) {
      const notes = recalled.length ? `\n\n(What you remember about me: ${recalled.map((m) => m.text).join("; ")})` : "";
      const ask = { text: text + notes };
      if (s.brain === "auto") {
        Object.assign(ask, {
          mode: "auto",
          system: [systemPrompt(s, await this.tools()), memoryPrompt(recalled)].filter(Boolean).join("\n\n"),
          messages: [...history, { role: "user", content: text }],
          voice,
        });
      }
      const pc = await this.askPc(ask, voice ? PC_WAIT_VOICE_MS : PC_WAIT_MS, tell).catch(() => null);
      if (pc) {
        raw = pc.text;
        if (!said) say?.(raw);
        if (s.brain === "auto") brain = pc.brain;
        cost = pc.cost_usd;
        await this.addUsage({ requests: 1, pc_usd: cost });
      } else if (said) raw = said;  // it broke off partway; starting over with another AI would say it twice
      else brain = "cloud-fallback";  // PC off, or none of its AIs could answer
    }
    if (raw == null) {
      const system = [{ type: "text", text: systemPrompt(s, await this.tools()), cache_control: this.cacheFor() }];
      const notes = memoryPrompt(recalled);
      if (notes) system.push({ type: "text", text: notes });
      if (onScreen) system.push({ type: "text", text: `The round screen is showing the widget "${onScreen.title}" (id ${onScreen.id}); "this" or "it" probably means it.` });
      const messages = [...history, { role: "user", content: text }];
      try {
        raw = await this.claude(s, system, messages, voice ? VOICE_MAX_TOKENS : 300, tell);
      } catch (e) {  // Claude down, out of credit or bad key: the free small model, then a plain apology
        console.error("claude:", e.message);
        if (said) raw = said;
        else {
          raw = await this.small(system, messages).catch((e2) => (console.error("small model:", e2.message), null));
          brain = raw == null ? "offline" : "cloud-small";
          raw ??= "[confused] I can't think right now. Try again in a little while.";
          say?.(raw);
        }
      }
    }
    const { text: spoken, facts } = extractMemories(raw);
    if (s.memory_auto) for (const f of facts) await this.remember("fact", f).catch((e) => console.error("remember:", e.message));
    const out = splitFace(spoken);
    history.push({ role: "user", content: text }, { role: "assistant", content: spoken });
    const older = history.splice(0, Math.max(0, history.length - HISTORY));
    await this.store.put("history", history);
    if (older.length) {
      const pending = [...((await this.store.get("history:older")) || []), ...older];
      await this.store.put("history:older", pending);
      if (pending.length >= SUMMARIZE_AT) this.ctx.waitUntil(this.summarize().catch((e) => console.error("summarize:", e.message)));
    }
    if (this.shown) out.widget = this.shown;
    return cost === undefined ? { ...out, brain } : { ...out, brain, cost_usd: cost };
  }

  // Stored between questions, so Claude charges a tenth for the part that never changes. Order matters: Claude caches a
  // request from its start (tools, then system, then messages) up to a mark, so whatever changes goes after the marks.
  cacheFor() { return { type: "ephemeral", ...(this.env.CLAUDE_CACHE_TTL === "1h" ? { ttl: "1h" } : {}) }; }

  // A short spoken question to a quicker AI. Resolves to null when it hands the question over.
  async fast(lane, s, recalled, messages, say) {
    const system = [systemPrompt(s, []), FAST_NOTE, memoryPrompt(recalled), `It's ${sayDate(new Date(), s.timezone)}, ${sayTime(new Date(), s.timezone)}.`].filter(Boolean).join("\n\n");
    const abort = new AbortController();
    let timer = setTimeout(() => abort.abort(), FAST_WAIT_MS);
    let text = "", passed = null, usage = null;
    const onText = (piece) => {
      clearTimeout(timer);
      timer = setTimeout(() => abort.abort(), FAST_WAIT_MS);
      text += piece;
      if (passed === false) return say?.(piece);
      const start = text.trimStart().toLowerCase();
      if (passed || (start.length < 6 && "[pass]".startsWith(start))) return;
      passed = start.startsWith("[pass]");
      if (!passed) say?.(text);
    };
    try {
      const r = await fetch(lane.url, {
        method: "POST", signal: abort.signal, headers: { authorization: "Bearer " + lane.key, "content-type": "application/json" },
        body: JSON.stringify({ model: lane.model, stream: true, stream_options: { include_usage: true }, max_tokens: 400,
          ...(lane.model.includes("gpt-oss") ? { reasoning_effort: "low", include_reasoning: false } : {}),
          messages: [{ role: "system", content: system }, ...messages] }),
      });
      if (!r.ok) throw new Error(`${r.status}: ${(await r.text()).slice(0, 200)}`);
      usage = await readChatStream(r.body, onText);
    } finally {
      clearTimeout(timer);
      if (text || usage) {  // without the provider's own count, a token is about three letters
        const tin = usage?.prompt_tokens ?? JSON.stringify([system, messages]).length / 3, tout = usage?.completion_tokens ?? 400;
        await this.addUsage({ extra_usd: (tin * lane.in_per_mtok + tout * lane.out_per_mtok) / 1e6, fast_requests: 1, requests: passed ? 0 : 1 });
      }
    }
    if (!text.trim()) throw new Error("no answer");
    return passed ? null : text;
  }

  // With a Worker Loader bound, Claude gets the single run_code tool (Code Mode); without one it just talks.
  async claude(s, system, messages, maxTokens = 300, say = null) {
    if (await this.overBudget(s)) throw new Error("this month's budget is used up");
    const tools = this.env.LOADER ? [(await loadCodemode()).tool].map((t, i, all) => (i === all.length - 1 ? { ...t, cache_control: this.cacheFor() } : t)) : null;
    const convo = [...messages];
    for (let round = 0; ; round++) {
      const body = { ...(say ? { stream: true } : {}), model: s.model, max_tokens: tools ? Math.max(maxTokens, CODE_MAX_TOKENS) : maxTokens, system, messages: convo };
      if (tools) Object.assign(body, { tools }, round >= CODE_ROUNDS ? { tool_choice: { type: "none" } } : {});
      const r = await fetch("https://api.anthropic.com/v1/messages", {
        method: "POST",
        headers: { "x-api-key": this.env.ANTHROPIC_API_KEY, "anthropic-version": "2023-06-01", "content-type": "application/json" },
        body: JSON.stringify(body),
      });
      if (!r.ok) throw new Error(`Claude ${r.status}: ${(await r.text()).slice(0, 200)}`);
      const data = say ? await readClaudeStream(r.body, say) : await r.json();
      const u = data.usage || {}, hour = u.cache_creation?.ephemeral_1h_input_tokens || 0;
      await this.addUsage({
        claude_in: u.input_tokens || 0, claude_out: u.output_tokens || 0,
        claude_cache_read: u.cache_read_input_tokens || 0, claude_cache_write: (u.cache_creation_input_tokens || 0) - hour, claude_cache_write_1h: hour,
        requests: round ? 0 : 1, code_runs: round ? 1 : 0,
      });
      const text = data.content.filter((c) => c.type === "text").map((c) => c.text).join(" ").trim();
      const calls = data.content.filter((c) => c.type === "tool_use");
      if (data.stop_reason !== "tool_use" || !calls.length || round >= CODE_ROUNDS) {
        if (!text) say?.("[confused] That got away from me. Try asking a simpler way.");
        return text || "[confused] That got away from me. Try asking a simpler way.";
      }
      say?.("\n");  // whatever it said before using its tools is a sentence of its own
      convo.push({ role: "assistant", content: data.content });
      convo.push({ role: "user", content: await Promise.all(calls.map((c) => this.runCode(c))) });
    }
  }

  async runCode(call) {
    try {
      const { lib } = await loadCodemode();
      const executor = new lib.DynamicWorkerExecutor({ loader: this.env.LOADER, timeout: CODE_TIMEOUT_MS });
      const out = await executor.execute(lib.normalizeCode(String(call.input?.code || "")), this.codeTools());
      const content = JSON.stringify(out.error ? { error: out.error, logs: out.logs } : { result: out.result, logs: out.logs }) ?? "null";
      return { type: "tool_result", tool_use_id: call.id, content: content.slice(0, 8000), ...(out.error ? { is_error: true } : {}) };
    } catch (e) {
      console.error("run_code:", e.message);
      return { type: "tool_result", tool_use_id: call.id, content: "run_code failed: " + e.message, is_error: true };
    }
  }

  // The functions a run_code script can call (CODE_TOOLS in odie.js describes them to Claude).
  codeTools() {
    const google = async (method, path, body) => {
      if (!(await this.googleToken())) throw new Error("Google isn't linked. Sign in again from the desktop app.");
      return this.drive(method, path, body ? { body: JSON.stringify(body), type: "application/json" } : {});
    };
    return {
      now: async () => {
        const { timezone } = await this.settings();
        const d = new Date();
        return { iso: d.toISOString(), spoken: `${sayDate(d, timezone)}, ${sayTime(d, timezone)}`, timezone };
      },
      recall: async ({ query } = {}) => (await this.recall(cleanText(query, 300))).map((m) => m.text),
      remember: async ({ fact } = {}) => (await this.remember("fact", cleanText(fact, 300)), "saved"),
      card: async ({ name } = {}) => (await this.card(cleanText(name, 80))).text,
      calendar: async ({ days } = {}) => {
        const from = new Date();
        const to = new Date(from.getTime() + clampInt(days, 1, 14, 1) * 86400_000);
        const q = new URLSearchParams({
          timeMin: from.toISOString(), timeMax: to.toISOString(), singleEvents: "true", orderBy: "startTime", maxResults: "25",
        });
        const r = await google("GET", "/calendar/v3/calendars/primary/events?" + q);
        return (r?.items || []).map((e) => ({
          summary: e.summary || "(no title)", start: e.start?.dateTime || e.start?.date, end: e.end?.dateTime || e.end?.date,
          ...(e.location ? { location: e.location } : {}),
        }));
      },
      gmailSearch: async ({ query, max } = {}) => {
        const q = new URLSearchParams({ q: cleanText(query, 300), maxResults: String(clampInt(max, 1, 10, 5)) });
        const list = await google("GET", "/gmail/v1/users/me/messages?" + q);
        return Promise.all((list?.messages || []).map(async ({ id }) => {
          const m = await google("GET", `/gmail/v1/users/me/messages/${id}?format=metadata`
            + "&metadataHeaders=From&metadataHeaders=Subject&metadataHeaders=Date");
          const h = Object.fromEntries((m?.payload?.headers || []).map((x) => [x.name.toLowerCase(), x.value]));
          return { from: h.from, subject: h.subject, date: h.date, snippet: m?.snippet };
        }));
      },
      gmailDraft: async ({ to, subject, body } = {}) => {
        const d = await google("POST", "/gmail/v1/users/me/drafts", { message: { raw: gmailRaw(to, subject, body) } });
        return { saved: true, draft_id: d?.id };
      },
      // The person reads a summary built from Gmail itself, not from what the model says the draft is.
      askToSend: async ({ draft_id } = {}) => {
        const id = cleanText(draft_id, 100);
        if (!/^[A-Za-z0-9_-]+$/.test(id)) throw new Error("not a draft id");
        const d = await google("GET", `/gmail/v1/users/me/drafts/${id}?format=metadata`);
        if (!d) throw new Error("no such draft");
        const h = Object.fromEntries((d.message?.payload?.headers || []).map((x) => [x.name.toLowerCase(), x.value]));
        return this.propose({ kind: "send", draft_id: id, summary: `Send the email "${h.subject || "(no subject)"}" to ${h.to || "?"}` });
      },
      webSearch: async ({ query } = {}) => webSearch(cleanText(query, 120)),
      imageSearch: async ({ query } = {}) => (await imageSearch(cleanText(query, 100), 5)).map(({ title, url }) => ({ title, url })),
      weather: async ({ place } = {}) => {
        const g = await (await fetch("https://geocoding-api.open-meteo.com/v1/search?count=1&name="
          + encodeURIComponent(cleanText(place, 80)))).json();
        const at = g?.results?.[0];
        if (!at) throw new Error("no place called " + place);
        const q = new URLSearchParams({ latitude: at.latitude, longitude: at.longitude, timezone: "auto", forecast_days: "1",
          current: "temperature_2m,weather_code", daily: "temperature_2m_max,temperature_2m_min,precipitation_probability_max",
          temperature_unit: "fahrenheit" });
        const w = await (await fetch("https://api.open-meteo.com/v1/forecast?" + q)).json();
        return { place: `${at.name}, ${at.admin1 || at.country || ""}`, now_f: w?.current?.temperature_2m,
          weather_code: w?.current?.weather_code, high_f: w?.daily?.temperature_2m_max?.[0], low_f: w?.daily?.temperature_2m_min?.[0],
          rain_chance: w?.daily?.precipitation_probability_max?.[0] };
      },
      makeWidget: async (input = {}) => {
        const list = await this.widgets();
        const old = input.replace_id ? list.find((w) => w.id === input.replace_id) : null;
        if (input.replace_id && !old) throw new Error("no widget with that id; call listWidgets");
        if (!old && list.length >= MAX_WIDGETS) throw new Error(`the owner already has ${MAX_WIDGETS} widgets; ask which to remove`);
        const w = cleanWidget(input, old);
        if (w.pin && list.filter((x) => x.pin && x.id !== w.id).length >= 2) {
          throw new Error("two widgets are already around your face; unpin one first (makeWidget with pin: false)");
        }
        await this.store.put("widgets", old ? list.map((x) => (x.id === old.id ? w : x)) : [...list, w]);
        return { id: w.id, title: w.title };
      },
      showWidget: async ({ id } = {}) => {
        const w = (await this.widgets()).find((x) => x.id === id);
        if (!w) throw new Error("no widget with that id; call listWidgets");
        this.shown = w.id;
        return { showing: w.title };
      },
      tapWidget: async ({ id, block, op } = {}) => {
        if (!["inc", "dec", "toggle"].includes(op)) throw new Error('op must be "inc", "dec" or "toggle"');
        const r = await (await this.widgetAct(cleanText(id, 40), { block, op })).json();
        if (r.error) throw new Error(r.error);
        return { title: r.widget.title, values: r.widget.values };
      },
      listWidgets: async () => (await this.widgets()).map(({ id, title, reset, icon, color, pin, blocks }) => ({ id, title, reset, icon, color, pin, blocks })),
      removeWidget: async ({ id } = {}) => this.removeWidget(cleanText(id, 40)),
      deviceStatus: async () => ({ battery: await this.batteryText(), ...(((await this.store.get("device:status")) || {})) }),
      setDevice: async ({ brightness, screen, restart, wifi_setup } = {}) => {
        const cmd = {};
        if (Number.isFinite(brightness)) cmd.brightness = Math.max(5, Math.min(100, Math.round(brightness)));
        if (screen === "off") cmd.screen = "off";
        if (restart === true) cmd.restart = true;
        if (wifi_setup === true) cmd.wifi_setup = true;
        if (!Object.keys(cmd).length) throw new Error("say what to change: brightness 5-100, screen \"off\", restart or wifi_setup");
        await this.deviceDo(cmd);
        return { done: cmd, when: "now if the round device asked, otherwise within a minute" };
      },
      askToAddEvent: async (input = {}) => {
        const event = cleanEvent(input);
        const { timezone } = await this.settings();
        const when = new Date(event.start.dateTime);
        return this.propose({ kind: "event", event,
          summary: `Add "${event.summary}" to your calendar on ${sayDate(when, timezone)} at ${sayTime(when, timezone)}` });
      },
    };
  }

  // ---- widgets --------------------------------------------------------------------
  async widgets() {
    const list = (await this.store.get("widgets")) || [];
    const today = new Intl.DateTimeFormat("en-CA", { timeZone: (await this.settings()).timezone }).format(new Date());
    let changed = false;
    for (const w of list) {
      if (w.reset !== "daily" || w.day === today) continue;
      Object.assign(w, { values: {}, day: today });
      changed = true;
    }
    if (changed) await this.store.put("widgets", list);
    return list;
  }

  async removeWidget(id) {
    const list = await this.widgets();
    const w = list.find((x) => x.id === id);
    if (!w) return { removed: false };
    await this.store.put("widgets", list.filter((x) => x.id !== id));
    return { removed: true, title: w.title };
  }

  async aboutWidgets(text) {
    if (/\b(widgets?|tracker|checklist)\b/i.test(text)) return true;
    const t = text.toLowerCase();
    return ((await this.store.get("widgets")) || []).some((w) => t.includes(w.title.toLowerCase()));
  }

  async widgetAct(id, { block, op } = {}) {
    const find = async () => {
      const list = await this.widgets();
      return [list, list.find((x) => x.id === id)];
    };
    let [list, w] = await find();
    const b = w?.blocks[Number.isInteger(block) ? block : -1];
    if (!b) return json({ error: "That widget has changed. Pull down to refresh." }, 404);
    if (b.type === "button" && op === "ask") return json({ widget: w, reply: await this.reply(b.ask) });
    if (b.type === "counter" && (op === "inc" || op === "dec")) {
      w.values[b.label] = Math.max(0, (w.values[b.label] || 0) + (op === "inc" ? b.step : -b.step));
    } else if (b.type === "check" && op === "toggle") {
      w.values[b.label] = !w.values[b.label];
    } else if (b.type === "live" && op === "refresh") {
      const last = w.live?.[block];
      if (last && Date.now() - last.at < b.every_min * 60_000) return json({ widget: w });  // fresh enough: no AI cost
      const text = await this.liveAnswer(b.ask);
      [list, w] = await find();  // the answer takes seconds; save onto the latest copy so no tap is lost
      if (w?.blocks[block]?.ask !== b.ask) return json({ error: "That widget has changed. Pull down to refresh." }, 404);
      w.live = { ...w.live, [block]: { text, at: Date.now() } };
    } else return json({ error: "That doesn't work on this part of the widget" }, 400);
    await this.store.put("widgets", list);
    return json({ widget: w });
  }

  // A live block's text: one short line from Claude with its tools, kept out of the chat history.
  async liveAnswer(ask) {
    const s = await this.settings();
    if (s.paused) return "Morpheus is paused.";
    if (await this.overBudget(s)) return "This month's budget is used up.";
    const system = [{ type: "text", text: systemPrompt(s, []) + "\nThis answer is shown as text on a small widget, not spoken: one short line, no face tag." }];
    try {
      return splitFace(extractMemories(await this.claude(s, system, [{ role: "user", content: ask }], 200)).text).text.slice(0, 200);
    } catch (e) {
      console.error("widget live:", e.message);
      return "Couldn't check just now.";
    }
  }

  // ---- the Needs you list -----------------------------------------------------------
  async approvals() {
    const week = Date.now() - 7 * 86400_000;
    return ((await this.store.get("approvals")) || []).filter((a) => a.created > week);
  }

  async propose(item) {
    const list = await this.approvals();
    if (list.length >= 20) throw new Error("the Needs you list is full; ask the owner to clear it first");
    const a = { id: randomHex(8), created: Date.now(), ...item };
    await this.store.put("approvals", [...list, a]);
    return { waiting_for_approval: true, where: "the Needs you list in the phone app" };
  }

  // A card from Odysseus Studio. The PC does the work; this only shows the card and passes the answer back.
  async studioCard({ id, title, details }) {
    const list = await this.approvals();
    if (list.filter((a) => a.kind === "studio").length >= 10) return json({ error: "Too many cards" }, 409);  // leaves room for Morpheus's own
    if (!/^[0-9a-f]{16}$/.test(id) || list.some((a) => a.id === id) || typeof title !== "string" || !title.trim()
      || title.length > 200 || typeof details !== "string" || details.length > 20000) return json({ error: "Bad card" }, 400);
    await this.propose({ id, kind: "studio", summary: title, details });
    return json({ ok: true });
  }

  async decide(id, approve) {
    const list = await this.approvals();
    const a = list.find((x) => x.id === id);
    if (!a) return json({ error: "That request has already been handled or expired" }, 404);
    await this.store.put("approvals", list.filter((x) => x.id !== id));  // one tap, one action, even on a retry
    if (a.kind === "studio") {
      const done = (await this.store.get("studio:decisions")) || [];
      await this.store.put("studio:decisions", [...done, { id, approve }].slice(-50));
      return json({ ok: true, message: approve ? "Approved. Sent to your PC." : "Cancelled" });
    }
    if (!approve) return json({ ok: true, message: "Cancelled" });
    try {
      if (!(await this.googleToken())) throw new Error("Google isn't linked");
      if (a.kind === "send") await this.drive("POST", "/gmail/v1/users/me/drafts/send", { body: JSON.stringify({ id: a.draft_id }), type: "application/json" });
      if (a.kind === "event") await this.drive("POST", "/calendar/v3/calendars/primary/events", { body: JSON.stringify(a.event), type: "application/json" });
    } catch (e) {
      return json({ error: `Couldn't do it: ${e.message}` }, 502);
    }
    return json({ ok: true, message: a.kind === "send" ? "Sent" : "Added to your calendar" });
  }

  async small(system, messages) {
    const r = await this.env.AI.run(this.env.SMALL_MODEL, {
      messages: [{ role: "system", content: system.map((b) => b.text).join("\n\n") }, ...messages],
      max_tokens: 200,
    });
    await this.addUsage({ fallbacks: 1 });
    if (!r?.response) throw new Error("no answer");
    return r.response;
  }

  // ---- the Table life counter (the round device owns the game; table.js) -----------------------
  inboxWaitMs = 25_000;
  inboxWaiters = [];
  seatAt = new Map();

  async tableSend(action) {
    const q = [...((await this.store.get("table:inbox")) || []), action].slice(-50);
    await this.store.put("table:inbox", q);
    this.inboxWaiters.splice(0).forEach((wake) => wake());
  }

  async tableTake() {
    const q = (await this.store.get("table:inbox")) || [];
    if (q.length) await this.store.delete("table:inbox");
    return q;
  }

  async tableWait() {
    let q = await this.tableTake();
    if (q.length) return q;
    await new Promise((resolve) => {
      const t = setTimeout(resolve, this.inboxWaitMs);
      this.inboxWaiters.push(() => { clearTimeout(t); resolve(); });
    });
    return await this.tableTake();
  }

  async tablePost(s, url) {
    if (!looksLikeGame(s) || JSON.stringify(s).length > 20_000) return json({ error: "Not a game" }, 400);
    const was = await this.store.get("table:state");
    let codes = await this.store.get("table:codes");
    const reply = () => json({ ok: true, code: codes?.view || null, seats: codes?.seats || [], base: url.origin });
    if (was?.id === s.id && s.v <= was.v) return reply();  // an older copy, sent late
    if (codes && codes.id !== s.id) {
      await this.store.delete([codes.view, ...codes.seats].map((c) => "tcode:" + c));
      codes = null;
    }
    await this.store.put("table:state", s);
    if (s.over) {
      if ((await this.store.get("table:recorded")) !== s.id) {
        const name = (i) => s.players[i]?.name || null;
        const games = [...((await this.store.get("table:games")) || []), { id: s.id, mode: s.mode, winner: name(s.winner),
          players: s.players.map((p) => ({ name: p.name, commander: p.commander || "" })), started: s.started || null,
          minutes: s.started > 0 ? Math.round((Date.now() / 1000 - s.started) / 60) : null, ended: Date.now() }].slice(-100);
        await this.store.put({ "table:games": games, "table:recorded": s.id });
      }
      if (codes) await this.store.delete(["table:codes", ...[codes.view, ...codes.seats].map((c) => "tcode:" + c)]);
      codes = null;
    } else if (!codes) {
      codes = { id: s.id, view: shareCode(), seats: s.players.map(() => shareCode()) };
      await this.store.put({ "table:codes": codes, ["tcode:" + codes.view]: { id: s.id, seat: -1 },
        ...Object.fromEntries(codes.seats.map((c, i) => ["tcode:" + c, { id: s.id, seat: i }])) });
    }
    return reply();
  }

  // /t/<code> (the page), /t/<code>/state, /t/<code>/do: no sign-in, so a code that's gone is just "not found".
  async tablePublic(p, request) {
    const m = p.match(/^\/t\/([A-Za-z0-9]{10})(\/state|\/do)?$/);
    const entry = m && (await this.store.get("tcode:" + m[1]));
    const s = entry && (await this.store.get("table:state"));
    if (!s || s.id !== entry.id || s.over) return new Response("This game has ended.", { status: 404 });
    if (!m[2] && request.method === "GET") {
      return new Response(PAGE, { headers: { "content-type": "text/html; charset=utf-8", "cache-control": "no-store", "referrer-policy": "no-referrer",
        "content-security-policy": "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'" } });
    }
    if (m[2] === "/state" && request.method === "GET") return json(publicState(s, entry.seat));
    if (m[2] !== "/do" || request.method !== "POST") return new Response("Not found", { status: 404 });
    if (entry.seat < 0) return json({ error: "This link can only watch" }, 403);
    const b = await request.json().catch(() => ({}));
    if (!["life", "poison", "cmd"].includes(b?.a)) return json({ error: "Your link changes your own life, poison and commander damage" }, 403);
    if (b.a === "cmd" && (b.from === entry.seat || !(b.from < s.players.length))) return json({ error: "Whose commander?" }, 400);
    const a = cleanAction({ ...b, p: entry.seat });
    if (!a) return json({ error: "Not a game action" }, 400);
    if (Date.now() - (this.seatAt.get(m[1]) || 0) < 1000) return json({ error: "One moment" }, 429);
    this.seatAt.set(m[1], Date.now());
    await this.tableSend(a);
    return json({ ok: true });
  }

  async tableRule(q) {
    if (q.newgame) {
      const group = (await this.store.get("playgroup")) || [];
      const find = (n) => group.find((g) => g.name.toLowerCase().startsWith(n.toLowerCase()));
      const said = q.newgame.names.split(/\s*,\s*(?:and\s+)?|\s+and\s+|\s*&\s*/).map((n) => n.trim()).filter(Boolean);
      const players = [];
      const me = group.find((g) => g.me);
      if (me) players.push(me);
      for (const n of said) {
        const g = find(n) || { name: n.replace(/\b\w/g, (c) => c.toUpperCase()).slice(0, 24) };
        if (!players.some((p) => p.name === g.name)) players.push(g);
      }
      if (!players.length) return { face: "confused", text: "Who's playing? Say start a commander game with, then the names." };
      if (players.length > 6) return { face: "confused", text: "The table holds six players at most." };
      const action = cleanAction({ a: "new", mode: q.newgame.mode, players: players.map(({ name, color, me: m }) => ({ name, ...(color ? { color } : {}), ...(m ? { me: true } : {}) })) });
      if (!action) return { face: "confused", text: "I couldn't use one of those names." };
      await this.tableSend(action);
      const names = players.map((p) => p.name);
      return { face: "happy", text: `New ${q.newgame.mode === "dnd" ? "D&D" : q.newgame.mode} game: ${names.length > 1 ? names.slice(0, -1).join(", ") + " and " + names.at(-1) : names[0]}.` };
    }
    await this.tableSend(q.action);
    return { face: "happy", text: sayAction(q.action) };
  }

  async tableLog(q) {
    if (q.ask === "life") {
      const s = await this.store.get("table:state");
      const p = s?.players.find((x) => (q.who === "me" ? x.me : x.name.toLowerCase().startsWith(q.who)));
      if (!p) return { face: "confused", text: s ? "I don't see that player at the table." : "There's no game going." };
      return { face: "neutral", text: s.mode === "dnd" ? `${p.name} has ${p.hp} hit points.` : `${p.name} is at ${p.life}${p.poison ? `, with ${p.poison} poison` : ""}.` };
    }
    const games = (await this.store.get("table:games")) || [];
    if (!games.length) return { face: "neutral", text: "No finished games yet." };
    if (q.ask === "last") {
      const g = games.at(-1);
      return { face: "neutral", text: g.winner ? `${g.winner} won the last game${g.minutes ? `, after ${g.minutes} minutes` : ""}.` : "The last game ended without a winner." };
    }
    const mine = q.who === "me" ? (await this.store.get("playgroup") || []).find((g) => g.me)?.name?.toLowerCase() : q.who;
    const won = games.filter((g) => g.winner && mine && g.winner.toLowerCase().startsWith(mine)).length;
    const name = q.who === "me" ? "You have" : `${q.who[0].toUpperCase() + q.who.slice(1)} has`;
    return { face: "neutral", text: `${name} won ${won} game${won === 1 ? "" : "s"} of the last ${games.length}.` };
  }

  // ---- the round device's own controls -------------------------------------------------------
  // Commands wait here until the device takes them: with the answer if it asked, or at its next check-in (a minute).
  async deviceDo(cmd) {
    const was = await this.store.get("device:cmd");
    const keep = was && Date.now() - was.at < 10 * 60_000 ? was.cmd : {};
    await this.store.put("device:cmd", { cmd: { ...keep, ...cmd }, at: Date.now() });
  }

  async takeDeviceCmd() {
    const c = await this.store.get("device:cmd");
    if (!c) return {};
    await this.store.delete("device:cmd");
    return Date.now() - c.at < 10 * 60_000 ? c.cmd : {};  // "screen off" an hour later isn't what was meant
  }

  async batteryText() {
    const s = await this.store.get("device:status");
    if (!s || s.battery == null || Date.now() - s.at > 10 * 60_000) return "I can't read my battery right now.";
    return `My battery is at ${s.battery} percent${s.charging ? " and charging" : s.on_battery ? "" : ", and I'm plugged in"}.`;
  }

  // ---- quick commands (rules.js), answered without AI ---------------------------------
  async runRule(q) {
    const s = await this.settings();
    const now = new Date();
    if (q.rule === "time") return { face: "neutral", text: `It's ${sayTime(now, s.timezone)}.` };
    if (q.rule === "date") return { face: "neutral", text: `It's ${sayDate(now, s.timezone)}.` };
    if (q.rule === "volume") {
      const volume = Math.max(0, Math.min(100, q.level ?? s.volume + q.step));
      await this.store.put("settings", { ...((await this.store.get("settings")) || {}), volume });
      return { face: "happy", text: `Volume ${volume}.` };
    }
    if (q.rule === "remember") {
      await this.remember("fact", q.fact);
      return { face: "proud", text: "Got it. I'll remember that." };
    }
    if (q.rule === "usage") {
      const u = (await this.store.get("usage:" + month())) || {};
      const cost = costUsd(u, s.rates);
      return { face: "neutral", text: `About $${cost.toFixed(2)} of your $${s.monthly_cap_usd} this month, `
        + `over ${u.requests || 0} AI answers and ${u.rules || 0} quick ones.` };
    }
    if (q.rule === "card") return this.card(q.name);
    if (q.rule === "search") {
      const r = await webSearch(q.query);
      return r.text ? { face: "happy", text: r.text, links: r.links }
        : r.links.length ? { face: "neutral", text: `I found pages about ${q.query}. They're on your phone.`, links: r.links }
          : { face: "confused", text: `I couldn't find anything about ${q.query}.` };
    }
    if (q.rule === "images") {
      const images = await imageSearch(q.query);
      return images.length ? { face: "happy", text: `Here ${images.length === 1 ? "is a picture" : `are ${images.length} pictures`} of ${q.query}. They're on your phone.`, images }
        : { face: "confused", text: `I couldn't find pictures of ${q.query}.` };
    }
    if (q.rule === "battery") return { face: "neutral", text: await this.batteryText() };
    if (q.rule === "device") {
      await this.deviceDo(q.cmd);
      return { face: "happy", text: q.say };
    }
    if (q.rule === "pc") {
      return await this.pcConnected() ? { face: "happy", text: "Your PC is connected and ready." }
        : { face: "neutral", text: "Your PC isn't connected right now. I can still answer from the cloud." };
    }
    if (q.rule === "timer") {
      const n = q.in_min;
      if (!(n >= 1 && n <= 1440)) return null;
      await this.deviceDo({ timer: { seconds: Math.round(n * 60) } });
      const said = n < 60 ? `${n} minute${n === 1 ? "" : "s"}` : `${+(n / 60).toFixed(2)} hour${n === 60 ? "" : "s"}`;
      return { face: "proud", text: `Timer set for ${said}. It rings on the round device.` };
    }
    if (q.rule === "alarm") {
      if (q.weekdays) return null;  // shortcut: only daily or one-time alarms; the brain says what it can do
      await this.deviceDo({ alarm: { at: q.at, daily: q.daily } });
      const [h, m] = q.at.split(":").map(Number);
      return { face: "proud", text: `Alarm set for ${h % 12 || 12}:${String(m).padStart(2, "0")} ${h < 12 ? "AM" : "PM"}${q.daily ? " every day" : ""}.` };
    }
    if (q.rule === "watch") {
      await this.deviceDo(q.cmd);
      return { face: "happy", text: q.say };
    }
    if (q.rule === "table") return this.tableRule(q);
    if (q.rule === "tablelog") return this.tableLog(q);
    if (q.rule === "steps") {
      const st = await this.store.get("device:status");
      return st?.steps_day === localDay(s.timezone, now) && Number.isInteger(st.steps)
        ? { face: "proud", text: `You've taken ${st.steps.toLocaleString("en-US")} steps today.` }
        : { face: "neutral", text: "I don't have today's steps yet. Carry me along and ask again." };
    }
    if (q.rule === "remind") {
      const due = dueAt(q, s.timezone, now);
      if (!due) return null;
      if (!(await this.googleToken().catch(() => null))) return { face: "confused", text: "I need your Google Calendar for that. Sign in again from the Morph app." };
      const task = q.task && q.task.replace(/\bmy\b/gi, "your");
      await this.drive("POST", "/calendar/v3/calendars/primary/events", { type: "application/json", body: JSON.stringify({
        summary: q.task ? q.task[0].toUpperCase() + q.task.slice(1) : "Timer", start: due.start, end: due.end, transparency: "transparent",
        reminders: { useDefault: false, overrides: [{ method: "popup", minutes: 0 }] },
      }) });
      return { face: "proud", text: task ? `Okay. Your calendar will remind you ${due.say}: ${task}.` : `Timer set. Your calendar will alert you ${due.say}.` };
    }
    return null;
  }

  async card(name) {
    const key = "card:" + name.toLowerCase();
    const cached = await this.store.get(key);
    if (cached && cached.exp > Date.now()) return { face: "neutral", text: cached.text };
    const r = await fetch("https://api.scryfall.com/cards/named?fuzzy=" + encodeURIComponent(name), {
      headers: { "User-Agent": "OdieAssistant/1.0", Accept: "application/json" },
    });
    if (r.status === 404) return { face: "confused", text: `I couldn't find a card called ${name}.` };
    if (!r.ok) throw new Error(`Scryfall ${r.status}`);
    const text = sayCard(await r.json());
    await this.store.put(key, { text, exp: Date.now() + CARD_TTL });
    return { face: "neutral", text };
  }

  // ---- memory ------------------------------------------------------------------------
  async embed(text) {
    const r = await this.env.AI.run(this.env.EMBED_MODEL, { text: [text] });
    return r.data[0];
  }

  async memories() {
    return [...(await this.store.list({ prefix: "mem:" })).values()]
      .map(({ id, kind, text, created }) => ({ id, kind, text, created }))
      .sort((a, b) => a.created - b.created);
  }

  // shortcut: compares against every memory in turn; fine for thousands, move to Vectorize past ~20k.
  async recall(text) {
    const all = await this.vectors();
    if (!all.length) return [];
    const q = await this.embed(text);
    const close = all.map((m) => ({ m, score: cosine(q, m.vec) }))
      .filter((x) => x.score > 0.5)
      .sort((a, b) => b.score - a.score)
      .slice(0, RERANK_FROM);
    return (await this.rerank(text, close))
      .slice(0, RECALL)
      .map(({ m }) => ({ ...m, text: `(${new Date(m.created).toISOString().slice(0, 10)}) ${m.text}` }));
  }

  // Every memory with its embedding. Another model's embeddings can't be compared, so a new EMBED_MODEL re-reads them all once.
  async vectors() {
    const all = [...(await this.store.list({ prefix: "mem:" })).values()];
    const made = await this.store.get("embed:model");
    if (made === this.env.EMBED_MODEL) return all;
    if (made) for (const m of all) await this.store.put("mem:" + m.id, Object.assign(m, { vec: await this.embed(m.text) }));
    await this.store.put("embed:model", this.env.EMBED_MODEL);
    return all;
  }

  // Embeddings find what's near; the reranker reads the question and each memory together and puts the useful ones first.
  async rerank(query, close) {
    if (!this.env.RERANK_MODEL || close.length <= RECALL) return close;  // they'd all be used anyway
    let timer;
    try {
      const r = await Promise.race([
        this.env.AI.run(this.env.RERANK_MODEL, { query, contexts: close.map(({ m }) => ({ text: m.text })) }),
        new Promise((_, no) => { timer = setTimeout(() => no(new Error("too slow")), RERANK_WAIT_MS); }),
      ]);
      const best = [...r.response].sort((a, b) => b.score - a.score).map(({ id }) => close[id]).filter(Boolean);
      return best.length ? best : close;
    } catch (e) {
      console.error("rerank:", e.message);
      return close;
    } finally {
      clearTimeout(timer);
    }
  }

  // Saves a memory. A fact replaces an older one that says nearly the same, or that it makes out of date.
  // `beside`: facts added together with this one, which stay whatever they say.
  async remember(kind, text, { sync = true, supersede = sync, beside = new Set() } = {}) {
    const all = kind === "fact" && supersede ? await this.vectors() : [];
    const vec = await this.embed(text);
    const near = all.filter((m) => m.kind === "fact" && !beside.has(m.id)).map((m) => ({ m, score: cosine(vec, m.vec) }))
      .filter((x) => x.score > 0.7).sort((a, b) => b.score - a.score);
    const same = near.filter((x) => x.score > 0.93).map((x) => x.m);
    const stale = same.length ? null : await this.outOfDate(text, near.slice(0, 5).map((x) => x.m));
    const old = stale ? [stale] : same;
    const id = randomHex(8);
    await this.store.put("mem:" + id, { id, kind, text, vec, created: Date.now() });
    if (old.length) {
      await this.store.delete(old.map((m) => "mem:" + m.id));
      const kept = old.filter((m) => m.text !== text).map((m) => ({ text: m.text, by: text, at: Date.now() }));
      if (kept.length) await this.store.put("replaced", [...((await this.store.get("replaced")) || []), ...kept].slice(-50));
    }
    if (sync) await this.memoryChanged();
    return id;
  }

  // What it had replaced goes too, so nothing about a forgotten fact is left behind.
  async forget(ids) {
    const texts = (await Promise.all(ids.map((id) => this.store.get("mem:" + id)))).filter(Boolean).map((m) => m.text);
    await this.store.delete(ids.map((id) => "mem:" + id));
    const gone = new Set(texts), all = (await this.store.get("replaced")) || [];
    for (const r of [...all].reverse()) if (gone.has(r.by)) gone.add(r.text);  // A replaced by B replaced by C: forgetting C forgets all three
    const kept = all.filter((r) => !gone.has(r.by));
    if (kept.length !== all.length) await this.store.put("replaced", kept);
  }

  // Which of these facts can't be true any more now that the new one is? Similar wording alone can't tell
  // ("my dentist is Dr. Lee" and "my dentist is Dr. Park" clash; two favorite movies don't), so the free small model judges.
  async outOfDate(text, olds) {
    if (!olds.length) return null;
    try {
      const r = await this.env.AI.run(this.env.SMALL_MODEL, { max_tokens: 5, temperature: 0, messages: [
        { role: "system", content: "You keep a list of facts about one person. Decide whether a new fact makes one old fact out of date: both are about the "
          + "same thing and can't both be true now. Facts that can both be true don't count. Reply with only that old fact's number, or 0 for none." },
        { role: "user", content: olds.map((m, i) => `${i + 1}. ${m.text}`).join("\n") + `\n\nNew fact: ${text}` },
      ] });
      const n = /^\D{0,3}(\d)\b/.exec(String(r?.response ?? "").trim());
      return (n && olds[Number(n[1]) - 1]) || null;
    } catch (e) {  // both stay
      console.error("out of date:", e.message);
      return null;
    }
  }

  async summarize() {
    const older = (await this.store.get("history:older")) || [];
    if (older.length < SUMMARIZE_AT || await this.overBudget(await this.settings())) return;  // they wait for next month's budget
    await this.store.delete("history:older");
    const transcript = older.map((m) => `${m.role === "user" ? "Owner" : "Morpheus"}: ${m.content}`).join("\n");
    const summary = await this.claude(await this.settings(),
      "Summarize this part of a conversation between Morpheus (an AI companion) and its owner in one or two plain sentences, "
      + "keeping names, decisions and plans. No preamble.",
      [{ role: "user", content: transcript.slice(0, 12000) }], 150);
    await this.remember("summary", `[${new Date().toISOString().slice(0, 10)}] ${summary.trim()}`);
  }

  async memoryChanged() {
    await this.store.put("drive:dirty", true);
    const next = await this.ctx.storage.getAlarm();
    if (!next || next > Date.now() + 60_000) await this.ctx.storage.setAlarm(Date.now() + 60_000);
  }

  async alarm() {
    await this.syncDrive();
    await this.dailyReport().catch((e) => console.error("daily report:", e.message));
    if ((await this.store.get("google"))?.refresh_token) await this.ctx.storage.setAlarm(Date.now() + SYNC_EVERY);
  }

  // ---- nightly device updates and the morning report ------------------------------------------
  // The round device asks how long to wait before installing a new build, and says which build it runs.
  async updateWait(url, who) {
    if (who.kind !== "device") return json({ error: "Round device only" }, 403);
    const build = Number(url.searchParams.get("build"));
    const was = (await this.store.get("device:build")) || {};
    if (Number.isInteger(build) && build >= 0 && build !== was.build) {
      await this.store.put("device:build", { build, at: Date.now(), ...(was.build !== undefined ? { from: was.build } : {}) });
    }
    return new Response(String(untilMidnight((await this.settings()).timezone)));
  }

  // What changed on the PC overnight (new skills and tools, and later Morpheus's own improvements), for the report.
  async addChanges(input) {
    const items = Array.isArray(input?.items) ? input.items : [];
    if (!items.length || items.length > 50) return json({ error: "Say what changed" }, 400);
    const clean = items.map((c) => ({ what: String(c?.what ?? "").slice(0, 300).trim(), why: String(c?.why ?? "").slice(0, 300).trim(),
      undo: String(c?.undo ?? "").slice(0, 200).trim(), at: Date.now() })).filter((c) => c.what);
    if (!clean.length) return json({ error: "Say what changed" }, 400);
    await this.store.put("changes", [...((await this.store.get("changes")) || []), ...clean].slice(-200));
    return json({ ok: true });
  }

  // Once a day after 7 AM where the owner is: what changed, sent from their own Gmail to themselves.
  async dailyReport(now = new Date()) {
    if (await this.store.get("member")) return;
    const s = await this.settings();
    const [day, time] = new Intl.DateTimeFormat("sv-SE", { timeZone: s.timezone, dateStyle: "short", timeStyle: "short" }).format(now).split(" ");
    if (time < "07:00" || (await this.store.get("report:day")) === day) return;
    const g = await this.store.get("google");
    if (!g?.refresh_token || !g.email) return;
    const since = (await this.store.get("report:at")) || now.getTime() - 86400_000;
    const changes = ((await this.store.get("changes")) || []).filter((c) => c.at > since);
    const device = (await this.store.get("device:build")) || {};
    const u = (await this.store.get("usage:" + month())) || {}, speed = await this.speed();
    const replaced = ((await this.store.get("replaced")) || []).filter((r) => r.at > since);
    const lines = [`Good morning. Here's what changed in Morpheus since yesterday's report.`, "",
      "WHAT CHANGED",
      ...(changes.length ? changes.map((c) => `- ${c.what}${c.why ? ` (${c.why})` : ""}${c.undo ? `\n  To undo: ${c.undo}` : ""}`) : ["- Nothing new."]),
      "", "ROUND DEVICE",
      device.at > since ? `- Updated itself to build ${device.build}${device.from !== undefined ? ` (from ${device.from})` : ""}.`
        : device.build !== undefined ? `- Still on build ${device.build}. No new build, or it couldn't install one (it keeps the old one if so).` : "- Hasn't checked in yet.",
      ...(replaced.length ? ["", "MEMORY", ...replaced.map((r) => `- Replaced "${r.text}" with "${r.by}".`)] : []),
      "", "THIS MONTH",
      `- About $${costUsd(u, s.rates).toFixed(2)} of your $${s.monthly_cap_usd} budget, ${u.requests || 0} AI answers, ${u.rules || 0} free quick ones.`,
      ...(speed.speaking_ms != null ? [`- Typical time until it starts talking: ${(speed.speaking_ms / 1000).toFixed(1)} seconds.`] : []),
      "", "Morpheus sends this only to you. Turn it off on the desktop app's Morpheus page."];
    if (!s.daily_report) return void (await this.store.put("report:day", day));
    try {
      await this.drive("POST", "/gmail/v1/users/me/messages/send", { type: "application/json",
        body: JSON.stringify({ raw: gmailRaw(g.email, `Morpheus daily report, ${sayDate(now, s.timezone)}`, lines.join("\n")) }) });
      await this.store.put({ "report:day": day, "report:at": now.getTime(), "report:status": { ok: true, at: now.getTime() } });
    } catch (e) {  // usually the sign-in from before the report existed, without permission to send
      await this.store.put({ "report:day": day, "report:status": { ok: false, at: now.getTime(),
        error: /403|insufficient/i.test(e.message) ? "Sign in with Google again on the Morpheus page to allow the morning report." : e.message.slice(0, 200) } });
    }
  }

  // ---- Google Drive mirror -------------------------------------------------------------
  // The desktop app, phone and round device often ask at once. They share one refresh, and its answer until it expires.
  async googleToken() {
    if (this.access && this.access.exp > Date.now()) return this.access.token;
    return (this.refreshing ??= this.refreshGoogle().finally(() => { this.refreshing = null; }));
  }

  async refreshGoogle() {
    const g = await this.store.get("google");
    if (!g?.refresh_token) return null;
    const r = await fetch("https://oauth2.googleapis.com/token", {
      method: "POST",
      headers: { "content-type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({
        client_id: this.env.GOOGLE_CLIENT_ID, client_secret: this.env.GOOGLE_CLIENT_SECRET,
        refresh_token: g.refresh_token, grant_type: "refresh_token",
      }),
    });
    const t = await r.json();
    if (!r.ok || !t.access_token) throw new Error(`Google refused the saved sign-in (${t.error || r.status}). Sign in again.`);
    // Someone may have signed in again meanwhile; then this one is good for this request but isn't kept.
    if ((await this.store.get("google"))?.refresh_token === g.refresh_token) this.access = { token: t.access_token, exp: Date.now() + (t.expires_in - 60) * 1000 };
    return t.access_token;
  }

  async drive(method, path, { body, type } = {}) {
    const r = await fetch(DRIVE + path, {
      method,
      headers: { Authorization: "Bearer " + (await this.googleToken()), ...(type ? { "content-type": type } : {}) },
      body,
    });
    if (r.status === 404) return null;
    if (!r.ok) throw new Error(`Google ${r.status}: ${(await r.text()).slice(0, 200)}`);
    return path.includes("alt=media") ? r.text() : r.json();
  }

  async driveCreate(name, mimeType, parent, content) {
    const meta = { name, mimeType, ...(parent ? { parents: [parent] } : {}) };
    if (content == null) return this.drive("POST", "/drive/v3/files?fields=id", { body: JSON.stringify(meta), type: "application/json" });
    const boundary = "odie" + randomHex(8);
    const body = `--${boundary}\r\ncontent-type: application/json\r\n\r\n${JSON.stringify(meta)}\r\n`
      + `--${boundary}\r\ncontent-type: text/markdown\r\n\r\n${content}\r\n--${boundary}--`;
    return this.drive("POST", "/upload/drive/v3/files?uploadType=multipart&fields=id,md5Checksum",
      { body, type: "multipart/related; boundary=" + boundary });
  }

  async syncDrive() {
    const status = { connected: false, last_sync: null, error: "" };
    try {
      if (!(await this.googleToken())) {
        status.error = "Sign in with Google to mirror memory to Drive.";
        return;
      }
      status.connected = true;
      let folder = await this.store.get("drive:folder");
      if (folder) {
        const f = await this.drive("GET", `/drive/v3/files/${folder}?fields=trashed`);
        if (!f || f.trashed) folder = null;
      }
      if (!folder) {
        folder = (await this.driveCreate("Odie Memory", "application/vnd.google-apps.folder")).id;
        await this.store.put("drive:folder", folder);
      }
      const dirty = await this.store.get("drive:dirty");
      for (const [kind, name] of [["fact", "facts.md"], ["summary", "conversation-summaries.md"]]) {
        let rec = await this.store.get("drive:" + kind);
        let pulled = false;
        if (rec) {
          const meta = await this.drive("GET", `/drive/v3/files/${rec.id}?fields=md5Checksum,trashed`);
          if (!meta || meta.trashed) rec = null;
          else if (meta.md5Checksum !== rec.md5) {  // edited in Drive (or on the PC's G: drive)
            const lines = parseMemoryFile(await this.drive("GET", `/drive/v3/files/${rec.id}?alt=media`));
            const mine = (await this.memories()).filter((m) => m.kind === kind);
            const { add, remove } = diffMemories(mine, lines);
            await this.forget(remove);
            const beside = new Set();  // lines added in one edit don't replace each other
            for (const t of add) beside.add(await this.remember(kind, t, { sync: false, supersede: true, beside }));
            pulled = true;
          }
        }
        if (rec && !dirty && !pulled) continue;
        const content = renderMemoryFile(kind, (await this.memories()).filter((m) => m.kind === kind));
        const saved = rec
          ? await this.drive("PATCH", `/upload/drive/v3/files/${rec.id}?uploadType=media&fields=md5Checksum`, { body: content, type: "text/markdown" })
          : await this.driveCreate(name, "text/markdown", folder, content);
        await this.store.put("drive:" + kind, { id: rec?.id || saved.id, md5: saved.md5Checksum });
      }
      await this.store.put("drive:dirty", false);
      status.last_sync = Date.now();
    } catch (e) {
      status.error = e.message;
      console.error("drive sync:", e.message);
    } finally {
      await this.store.put("drive:status", status);
    }
  }

  async pcConnected() {
    if (await this.store.get("member")) {
      const r = await this.ownerStub().fetch("https://odie/internal/pc", { method: "POST" });
      return r.ok && (await r.json()).connected;
    }
    const ws = this.ctx.getWebSockets("pc")[0];
    const ping = ws && this.ctx.getWebSocketAutoResponseTimestamp?.(ws);  // it pings every 30 seconds; none yet when it has just connected
    return !!ws && (!ping || Date.now() - ping.getTime() < 120_000);
  }

  async askPc(ask, waitMs = PC_WAIT_MS, onPart = null) {
    if (await this.store.get("member")) {  // the PC is connected to the owner's object
      const r = await this.ownerStub().fetch("https://odie/internal/askpc", { method: "POST", body: JSON.stringify({ ask, waitMs }) });
      if (!r.ok) throw new Error("PC unavailable");
      return r.json();
    }
    return this.askBridge(ask, waitMs, onPart);
  }

  askBridge(ask, waitMs, onPart = null) {
    const pc = this.ctx.getWebSockets("pc")[0];
    if (!pc) return Promise.reject(new Error("PC offline"));
    const id = randomHex(8);
    return new Promise((resolve, reject) => {
      const late = () => { this.waiting.delete(id); this.parts.delete(id); reject(new Error("PC timeout")); };
      let timer = setTimeout(late, waitMs);
      if (onPart) this.parts.set(id, (piece) => { clearTimeout(timer); timer = setTimeout(late, waitMs); onPart(piece); });
      this.waiting.set(id, (answer) => { clearTimeout(timer); this.parts.delete(id); answer ? resolve(answer) : reject(new Error("PC had no answer")); });
      pc.send(JSON.stringify({ type: "ask", id, ...ask, ...(onPart ? { parts: true } : {}) }));
    });
  }

  webSocketMessage(ws, msg) {
    let m;
    try { m = JSON.parse(msg); } catch { return; }
    if (m.type === "part") return void (typeof m.text === "string" && this.parts.get(m.id)?.(m.text.slice(0, 4000)));
    if (m.type === "picture" && PICTURE_STEPS.includes(m.step)) {  // how far along, never what's being drawn
      return this.store.put("making", { kind: m.kind === "video" ? "video" : "image", step: m.step, progress: Math.min(1, Math.max(0, Number(m.progress) || 0)), at: Date.now() });
    }
    if (m.type !== "answer") return;
    const cost = Number(m.cost_usd);
    this.waiting.get(m.id)?.(typeof m.text === "string" && m.text.trim()
      ? { text: m.text.slice(0, 4000), brain: ["local", "gemini", "claude", "openai", "odysseus"].includes(m.brain) ? m.brain : "pc",
          cost_usd: cost >= 0 && cost < 5 ? cost : 0 }
      : null);
    this.waiting.delete(m.id);
  }

  // ---- the round device ----------------------------------------------------------
  // Whisper turbo takes base64 and can trim silence first (vad_filter), so it starts sooner than the
  // original model, which needs the audio as a 100k-element number array. The original stays as a fallback.
  async transcribe(wav) {
    try {
      let bin = "";
      for (let i = 0; i < wav.length; i += 0x8000) bin += String.fromCharCode(...wav.subarray(i, i + 0x8000));
      const r = await this.env.AI.run(this.env.STT_MODEL, { audio: btoa(bin), language: "en", vad_filter: true });
      return r.text || "";
    } catch (e) {
      console.error("whisper turbo:", e.message);
      return (await this.env.AI.run(this.env.STT_FALLBACK_MODEL, { audio: [...wav] })).text || "";
    }
  }

  async talk(request) {
    // This starts while the owner is still talking, so the PC can load its model in the meantime.
    try { this.ctx.getWebSockets("pc")[0]?.send(JSON.stringify({ type: "warm" })); } catch {}  // only a head start
    const pcm = new Uint8Array(await request.arrayBuffer());
    const steps = { start: Date.now() };
    const mark = (step) => { steps[step] ??= Date.now() - steps.start; };
    if (pcm.length < 8000 || pcm.length > MAX_PCM) return new Response("Audio must be 0.25 to 20 seconds", { status: 400 });
    const wav = new Uint8Array(44 + pcm.length);
    wav.set(wavHeader(pcm.length));
    wav.set(pcm, 44);

    let out = { face: "confused", text: "Sorry, I couldn't hear you. Try again?" };
    let heard = null;
    try {
      heard = (await this.transcribe(wav)).trim();
      mark("heard");
      await this.addUsage({ stt_seconds: pcm.length / 32000 });
    } catch (e) {  // usually today's free Workers AI allowance is used up
      console.error("odie listen:", e.message);
      out = { face: "confused", text: "I can't listen right now; today's free speech allowance may be used up. The phone app still works." };
    }
    if (request.headers.get("x-odie-stream") === "1") return this.talkStream(request, heard, out, steps, mark);
    if (heard) {
      try {
        out = await this.reply(heard, { voice: true, mark, showing: (request.headers.get("x-odie-showing") || "").slice(0, 40) });
      } catch (e) {
        console.error("odie talk:", e.message);
        out = { face: "confused", text: "My brain hiccuped. Try again in a moment." };
      }
    }
    mark("written");
    const after = await this.settings();  // a quick command may have just changed the volume
    // shortcut: a stock Aura voice; the custom voice runs on the phone or PC in a later phase.
    let body = wavHeader(0);  // no voice: the device still shows the words
    try {
      const audio = await this.env.AI.run(
        this.env.TTS_MODEL,
        { text: out.text, speaker: after.voice, encoding: "linear16", container: "wav", sample_rate: 16000 },
        { returnRawResponse: true },
      );
      body = audio.body ?? audio;
      await this.addUsage({ tts_chars: out.text.length });
      mark("speaking");
      await this.timed(steps, out.brain);
    } catch (e) {
      console.error("odie speak:", e.message);
    }
    return new Response(body, {
      headers: {
        "content-type": "audio/wav",
        "x-odie-face": out.face,
        "x-odie-text": encodeURIComponent(out.text).slice(0, 4000),
        "x-odie-volume": String(after.volume),
        "x-odie-widget": out.widget || "",
      },
    });
  }

  // The same answer, spoken sentence by sentence while it's being written (frames: see speak.js).
  async talkStream(request, heard, sorry, steps, mark) {
    const { readable, writable } = new TransformStream();
    const writer = writable.getWriter();
    const s = await this.settings();
    let better = (await this.overBudget(s)) ? null : paidVoice(this.env);
    const speaker = new Speaker({
      volume: s.volume,
      write: (bytes) => writer.write(bytes),
      tts: async (text) => {
        if (better) {
          try {
            const sound = await better.run(text, s.voice);
            await this.addUsage({ extra_usd: text.length / 1000 * better.usd_per_1k, paid_tts_chars: text.length });
            return sound;
          } catch (e) {
            console.error("paid voice:", e.message);
            better = null;  // the rest of this answer keeps to one voice
          }
        }
        const r = await this.env.AI.run(this.env.TTS_MODEL, { text, speaker: s.voice, encoding: "linear16", container: "none", sample_rate: 16000 }, { returnRawResponse: true });
        await this.addUsage({ tts_chars: text.length });
        return r.body ?? r;
      },
    });
    const run = async () => {
      try {
        let out = sorry;
        if (heard) {
          const say = (piece) => { mark("first_words"); speaker.push(piece); };
          out = await this.reply(heard, { voice: true, showing: (request.headers.get("x-odie-showing") || "").slice(0, 40), say, mark })
            .catch((e) => (console.error("odie talk:", e.message), { face: "confused", text: "My brain hiccuped. Try again in a moment." }));
        }
        if (!speaker.spoke && !speaker.sentences.rest.trim()) speaker.push(`[${out.face}] ${out.text}`);
        mark("written");
        await speaker.end();
        const device = await this.takeDeviceCmd();
        const table = await this.tableTake();  // game actions go with the answer, so the device doesn't wait for its next ask
        if (table.length) device.table = table;
        await speaker.show({ face: speaker.sentences.face, text: speaker.said.slice(0, 1000), volume: (await this.settings()).volume, widget: out.widget || "",
          ...(Object.keys(device).length ? { device } : {}) });
        if (speaker.first) steps.speaking = speaker.first - steps.start;
        await this.timed(steps, out.brain);
        await writer.close();
      } catch (e) {  // the device hung up
        console.error("odie stream:", e.message);
        await writer.abort(e).catch(() => {});
      }
    };
    this.ctx.waitUntil(run());
    return new Response(readable, { headers: { "content-type": "application/x-morpheus" } });
  }

  // How long each step took after the owner stopped talking, for the last 60 spoken questions. No words are kept.
  async timed({ start, ...steps }, brain) {
    const list = (await this.store.get("timings")) || [];
    await this.store.put("timings", [...list, { at: start, brain: brain || "none", ...steps }].slice(-60));
  }

  async speed() {
    const list = (await this.store.get("timings")) || [];
    const middle = (k) => {
      const v = list.map((t) => t[k]).filter((x) => x >= 0).sort((a, b) => a - b);
      return v.length ? v[v.length >> 1] : null;
    };
    return { count: list.length, ...Object.fromEntries(["heard", "remembered", "first_words", "written", "speaking"].map((k) => [k + "_ms", middle(k)])), recent: list.slice(-20) };
  }
}
