// Odie account: one Durable Object holding everything that links your devices.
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
//   POST /odie/ask {text}       -> {face, text, brain}     (phone chat without the PC)
//   GET  /account/pc  (WebSocket, desktop app)            lets the Worker use Odysseus as the brain
// Linked round device (Bearer token)
//   POST /odie/talk  body: 16 kHz 16-bit mono PCM -> audio/wav + X-Odie-Face / X-Odie-Text / X-Odie-Volume
//   GET  /api/settings
//
// Secrets: ANTHROPIC_API_KEY, GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, ODIE_OWNER_EMAIL.

import {
  DEFAULT_SETTINGS, systemPrompt, wavHeader, splitFace, costUsd, cleanSettings, cleanTool, jwtPayload,
} from "./odie.js";

const GOOGLE_SCOPES = [
  "openid", "email",
  "https://www.googleapis.com/auth/gmail.readonly",
  "https://www.googleapis.com/auth/gmail.compose",   // drafts; Odie never sends without asking
  "https://www.googleapis.com/auth/calendar.events",
  "https://www.googleapis.com/auth/drive.file",      // only files Odie makes or you pick
].join(" ");
const MAX_PCM = 16000 * 2 * 20;
const HISTORY = 12;  // messages of recent conversation Claude sees
const CODE_CHARS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789";

const json = (obj, status = 200) =>
  new Response(JSON.stringify(obj), { status, headers: { "content-type": "application/json" } });
const page = (title, body) =>
  new Response(`<!doctype html><meta name="viewport" content="width=device-width"><title>${title}</title>`
    + `<body style="font:18px system-ui;background:#0C0A10;color:#F4EEF6;display:grid;place-items:center;min-height:90vh;text-align:center">`
    + `<div><h1 style="color:#FF4FA3">${title}</h1><p>${body}</p></div>`, { headers: { "content-type": "text/html" } });
const randomHex = (n) => [...crypto.getRandomValues(new Uint8Array(n))].map((b) => b.toString(16).padStart(2, "0")).join("");
const month = () => new Date().toISOString().slice(0, 7);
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

      const who = await this.auth(request);
      if (!who) return json({ error: "Sign in again" }, 401);
      const app = who.kind === "session";

      if (p === "/odie/talk" && request.method === "POST") return await this.talk(request);
      if (p === "/api/settings" && request.method === "GET") return json(await this.settings());
      if (!app) return json({ error: "Not allowed from the round device" }, 403);

      if (p === "/link/approve" && request.method === "POST") return await this.linkApprove(request);
      if (p === "/api/me") return json({ email: (await this.store.get("google"))?.email || null, name: who.name });
      if (p === "/api/settings" && request.method === "PUT") {
        const s = cleanSettings(await request.json(), await this.settings());
        await this.store.put("settings", s);
        return json(s);
      }
      if (p === "/api/tools" && request.method === "GET") return json(await this.tools());
      if (p === "/api/tools" && request.method === "PUT") return await this.saveTool(request);
      if (p.startsWith("/api/tools/") && request.method === "DELETE") {
        const id = p.slice("/api/tools/".length);
        await this.store.put("tools", (await this.tools()).filter((t) => t.id !== id));
        return json({ ok: true });
      }
      if (p === "/api/usage") return json(await this.usageReport());
      if (p === "/api/devices" && request.method === "GET") return json(await this.devices());
      if (p.startsWith("/api/devices/") && request.method === "DELETE") return await this.removeDevice(p.slice(13));
      if (p === "/odie/ask" && request.method === "POST") {
        const { text } = await request.json();
        if (typeof text !== "string" || !text.trim() || text.length > 4000) return json({ error: "Say something" }, 400);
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
    if (!entry) return null;
    if (Date.now() - (entry.seen || 0) > 3600_000) await this.store.put(key, { ...entry, seen: Date.now() });
    return entry;
  }

  async issue(kind, name) {
    const token = randomHex(32);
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
    if (!/^[a-f0-9]{64}$/.test(challenge)) return page("Can't sign in", "Start the sign-in from the Odie app.");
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
      login_hint: this.env.ODIE_OWNER_EMAIL || "",
      state,
    });
    return Response.redirect(g.toString(), 302);
  }

  async googleCallback(url) {
    const state = url.searchParams.get("state") || "";
    const pending = await this.store.get("oauth:" + state);
    await this.store.delete("oauth:" + state);
    if (!pending || pending.exp < Date.now()) return page("Sign-in expired", "Start again from the Odie app.");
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
    if (!owner || !who.email_verified || who.email.toLowerCase() !== owner) {
      return page("Not your Odie", `${escapeHtml(who.email)} isn't the account this Odie belongs to.`);
    }
    const old = (await this.store.get("google")) || {};
    await this.store.put("google", {
      email: who.email,
      refresh_token: t.refresh_token || old.refresh_token,
      scope: t.scope,
    });
    const token = await this.issue("session", pending.name);
    await this.store.put("pending:" + pending.challenge, { token, email: who.email, exp: Date.now() + 600_000 });
    return page("You're signed in", `Signed in as ${escapeHtml(who.email)}. Go back to the Odie app; you can close this tab.`);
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
    await this.store.delete(["poll:" + poll, "link:" + code]);
    return json({ status: "ok", token: link.token });
  }

  // ---- settings, tools, usage --------------------------------------------------
  async settings() {
    const s = (await this.store.get("settings")) || {};
    return { ...DEFAULT_SETTINGS, ...s, rates: { ...DEFAULT_SETTINGS.rates, ...s.rates } };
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

  async addUsage(delta) {
    const key = "usage:" + month();
    const u = (await this.store.get(key)) || {};
    for (const [k, v] of Object.entries(delta)) u[k] = (u[k] || 0) + v;
    await this.store.put(key, u);
  }

  async usageReport() {
    const s = await this.settings();
    const months = [...(await this.store.list({ prefix: "usage:", reverse: true, limit: 6 })).entries()]
      .map(([k, u]) => ({ month: k.slice(6), ...u, cost_usd: Math.round(costUsd(u, s.rates) * 100) / 100 }));
    return { cap_usd: s.monthly_cap_usd, months };
  }

  // ---- the brain ----------------------------------------------------------------
  async reply(text) {
    const s = await this.settings();
    const used = costUsd((await this.store.get("usage:" + month())) || {}, s.rates);
    if (used >= s.monthly_cap_usd) {
      return { face: "confused", text: "I've hit this month's budget. Raise the cap in settings if you need me.", brain: "cap" };
    }
    const history = (await this.store.get("history")) || [];
    let raw, brain = s.brain;
    if (s.brain === "odysseus") {
      raw = await this.askPc(text).catch(() => null);
      if (raw == null) brain = "cloud-fallback";  // PC off or Odysseus not answering
    }
    if (raw == null) raw = await this.askClaude(s, history, text);
    const out = splitFace(raw);
    history.push({ role: "user", content: text }, { role: "assistant", content: raw });
    await this.store.put("history", history.slice(-HISTORY));
    return { ...out, brain };
  }

  async askClaude(s, history, text) {
    const r = await fetch("https://api.anthropic.com/v1/messages", {
      method: "POST",
      headers: { "x-api-key": this.env.ANTHROPIC_API_KEY, "anthropic-version": "2023-06-01", "content-type": "application/json" },
      body: JSON.stringify({
        model: s.model,
        max_tokens: 300,
        system: systemPrompt(s, await this.tools()),
        messages: [...history, { role: "user", content: text }],
      }),
    });
    if (!r.ok) throw new Error(`Claude ${r.status}: ${(await r.text()).slice(0, 200)}`);
    const data = await r.json();
    await this.addUsage({ claude_in: data.usage?.input_tokens || 0, claude_out: data.usage?.output_tokens || 0, requests: 1 });
    return data.content.filter((c) => c.type === "text").map((c) => c.text).join(" ");
  }

  askPc(text) {
    const pc = this.ctx.getWebSockets("pc")[0];
    if (!pc) return Promise.reject(new Error("PC offline"));
    const id = randomHex(8);
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => { this.waiting.delete(id); reject(new Error("PC timeout")); }, 30_000);
      this.waiting.set(id, (answer) => { clearTimeout(timer); resolve(answer); });
      pc.send(JSON.stringify({ type: "ask", id, text }));
    });
  }

  webSocketMessage(ws, msg) {
    let m;
    try { m = JSON.parse(msg); } catch { return; }
    if (m.type === "answer" && typeof m.text === "string") this.waiting.get(m.id)?.(m.text.slice(0, 4000));
    if (m.type === "answer") this.waiting.delete(m.id);
  }

  // ---- the round device ----------------------------------------------------------
  async talk(request) {
    const pcm = new Uint8Array(await request.arrayBuffer());
    if (pcm.length < 8000 || pcm.length > MAX_PCM) return new Response("Audio must be 0.25 to 20 seconds", { status: 400 });
    const wav = new Uint8Array(44 + pcm.length);
    wav.set(wavHeader(pcm.length));
    wav.set(pcm, 44);
    const s = await this.settings();

    let out = { face: "confused", text: "Sorry, I couldn't hear you. Try again?" };
    try {
      const heard = ((await this.env.AI.run("@cf/openai/whisper", { audio: [...wav] })).text || "").trim();
      await this.addUsage({ stt_seconds: pcm.length / 32000 });
      if (heard) out = await this.reply(heard);
    } catch (e) {
      console.error("odie talk:", e.message);
      out = { face: "confused", text: "My brain hiccuped. Try again in a moment." };
    }
    await this.addUsage({ tts_chars: out.text.length });
    // shortcut: a stock Aura voice; the custom voice runs on the phone in a later step.
    const audio = await this.env.AI.run(
      "@cf/deepgram/aura-1",
      { text: out.text, speaker: s.voice, encoding: "linear16", container: "wav", sample_rate: 16000 },
      { returnRawResponse: true },
    );
    return new Response(audio.body ?? audio, {
      headers: {
        "content-type": "audio/wav",
        "x-odie-face": out.face,
        "x-odie-text": encodeURIComponent(out.text).slice(0, 4000),
        "x-odie-volume": String(s.volume),
      },
    });
  }
}
