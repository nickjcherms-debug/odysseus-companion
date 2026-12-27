// Morpheus relay: lets the Morph phone app reach the Odysseus desktop app from
// anywhere, without opening a port on the home router.
//
// Both sides connect OUT to this Worker over WebSockets. Each PC gets one
// "room" (a Durable Object). The relay only forwards frames; everything the
// phone and PC say to each other is encrypted end to end with a key that was
// shared through the pairing QR code, which the relay never sees.
//
//   PC:    wss://<relay>/pc/<room>       Authorization: Bearer <pc secret>
//                                         X-Odie-Register: <REGISTRATION_KEY>  (first time only)
//   Phone: wss://<relay>/phone/<room>?dev=<device id>
//                                         Authorization: Bearer <relay token>
//
// The PC tells its room which phones may connect ("sync": device id -> SHA-256
// of that phone's relay token). Removing a phone there disconnects it at once.

import { Account } from "./account.js";

export { Account };

const ROOM_RE = /^[a-f0-9]{32}$/;
const DEV_RE = /^[A-Za-z0-9_-]{8,64}$/;
const MAX_FRAME = 4 * 1024 * 1024;

async function sha256Hex(text) {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

function sameString(a, b) {
  // Constant-time comparison of two strings of equal length.
  if (typeof a !== "string" || typeof b !== "string" || a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

function bearer(request) {
  const h = request.headers.get("Authorization") || "";
  return h.startsWith("Bearer ") ? h.slice(7).trim() : "";
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname === "/" || url.pathname === "/health") {
      return new Response("odie relay ok\n", { headers: { "content-type": "text/plain" } });
    }
    // Morpheus accounts: the owner's object holds sign-in, device linking and the family list; each
    // family member has their own object (private memory, own limit). A member's tokens start with
    // their member id, so the token alone says which object to use.
    if (/^\/(auth|link|api|odie|account)\//.test(url.pathname)) {
      const m = bearer(request).match(/^([a-f0-9]{16})\./);
      return env.ACCOUNTS.get(env.ACCOUNTS.idFromName(m ? "member:" + m[1] : "owner")).fetch(request);
    }
    if (url.pathname.startsWith("/t/")) return env.ACCOUNTS.get(env.ACCOUNTS.idFromName("owner")).fetch(request);  // a players' link
    const m = url.pathname.match(/^\/(pc|phone)\/([^/]+)$/);
    if (!m || !ROOM_RE.test(m[2])) return new Response("Not found", { status: 404 });
    if (request.headers.get("Upgrade") !== "websocket") {
      return new Response("Expected a WebSocket", { status: 426 });
    }
    const stub = env.ROOMS.get(env.ROOMS.idFromName(m[2]));
    return stub.fetch(request);
  },
};

export class Room {
  constructor(ctx, env) {
    this.ctx = ctx;
    this.env = env;
    // Keep-alive pings are answered without waking the room.
    this.ctx.setWebSocketAutoResponse(new WebSocketRequestResponsePair("ping", "pong"));
  }

  pcSocket() {
    return this.ctx.getWebSockets("pc")[0] || null;
  }

  phoneSocket(conn) {
    return this.ctx.getWebSockets("c:" + conn)[0] || null;
  }

  send(ws, obj) {
    try {
      ws.send(typeof obj === "string" ? obj : JSON.stringify(obj));
    } catch (_) {
      /* socket already closing */
    }
  }

  async fetch(request) {
    const url = new URL(request.url);
    const role = url.pathname.split("/")[1];
    const secret = bearer(request);
    if (!secret || secret.length > 200) return new Response("Unauthorized", { status: 401 });

    if (role === "pc") return this.acceptPc(request, secret);
    return this.acceptPhone(url, secret);
  }

  async acceptPc(request, secret) {
    const hash = await sha256Hex(secret);
    const stored = await this.ctx.storage.get("pc_hash");
    if (!stored) {
      // First connection claims the room, but only with this relay's registration key.
      const key = this.env.REGISTRATION_KEY || "";
      const given = request.headers.get("X-Odie-Register") || "";
      if (!key || !sameString(await sha256Hex(given), await sha256Hex(key))) {
        return new Response("Registration key required", { status: 403 });
      }
      await this.ctx.storage.put("pc_hash", hash);
    } else if (!sameString(stored, hash)) {
      return new Response("Unauthorized", { status: 401 });
    }

    for (const old of this.ctx.getWebSockets("pc")) old.close(4001, "Replaced by a newer connection");

    const pair = new WebSocketPair();
    this.ctx.acceptWebSocket(pair[1], ["pc"]);
    pair[1].serializeAttachment({ role: "pc" });
    // Tell the PC about phones that are already waiting, and the phones that the PC is back.
    for (const ws of this.ctx.getWebSockets("phone")) {
      const a = ws.deserializeAttachment();
      this.send(pair[1], { t: "open", c: a.conn, dev: a.dev });
      this.send(ws, { t: "status", pc: true });
    }
    return new Response(null, { status: 101, webSocket: pair[0] });
  }

  async acceptPhone(url, token) {
    const dev = url.searchParams.get("dev") || "";
    if (!DEV_RE.test(dev)) return new Response("Bad device id", { status: 400 });
    const devices = (await this.ctx.storage.get("devices")) || {};
    const expected = devices[dev];
    if (!expected || !sameString(expected, await sha256Hex(token))) {
      return new Response("This phone is not paired with this PC", { status: 401 });
    }
    const conn = crypto.randomUUID();
    const pair = new WebSocketPair();
    this.ctx.acceptWebSocket(pair[1], ["phone", "c:" + conn, "d:" + dev]);
    pair[1].serializeAttachment({ role: "phone", conn, dev });
    const pc = this.pcSocket();
    this.send(pair[1], { t: "status", pc: !!pc });
    if (pc) this.send(pc, { t: "open", c: conn, dev });
    return new Response(null, { status: 101, webSocket: pair[0] });
  }

  async webSocketMessage(ws, message) {
    if (typeof message !== "string" || message.length > MAX_FRAME) return;
    const a = ws.deserializeAttachment() || {};

    if (a.role === "phone") {
      const pc = this.pcSocket();
      if (!pc) return this.send(ws, { t: "status", pc: false });
      return this.send(pc, { t: "from", c: a.conn, m: message });
    }

    let msg;
    try {
      msg = JSON.parse(message);
    } catch (_) {
      return;
    }
    if (msg.t === "to" && typeof msg.c === "string" && typeof msg.m === "string") {
      const phone = this.phoneSocket(msg.c);
      if (phone) this.send(phone, msg.m);
    } else if (msg.t === "sync" && msg.devs && typeof msg.devs === "object") {
      const devices = {};
      for (const [dev, h] of Object.entries(msg.devs)) {
        if (DEV_RE.test(dev) && typeof h === "string" && /^[a-f0-9]{64}$/.test(h)) devices[dev] = h;
      }
      await this.ctx.storage.put("devices", devices);
      // Disconnect any phone that is no longer allowed.
      for (const p of this.ctx.getWebSockets("phone")) {
        const pa = p.deserializeAttachment();
        if (!devices[pa.dev]) p.close(4003, "This phone was removed");
      }
      this.send(ws, { t: "synced", n: Object.keys(devices).length });
    } else if (msg.t === "close" && typeof msg.c === "string") {
      const phone = this.phoneSocket(msg.c);
      if (phone) phone.close(4002, "Closed by PC");
    }
  }

  async webSocketClose(ws, code) {
    const a = ws.deserializeAttachment() || {};
    if (a.role === "phone") {
      const pc = this.pcSocket();
      if (pc) this.send(pc, { t: "close", c: a.conn });
    } else if (a.role === "pc" && code !== 4001) {
      for (const p of this.ctx.getWebSockets("phone")) this.send(p, { t: "status", pc: false });
    }
    try {
      ws.close(1000, "bye");
    } catch (_) {
      /* already closed */
    }
  }

  async webSocketError(ws) {
    await this.webSocketClose(ws, 1006);
  }
}
