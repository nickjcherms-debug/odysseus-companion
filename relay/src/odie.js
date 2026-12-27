// Small pure helpers for the Morpheus account (account.js). Kept separate so they can be unit-tested.

export const FACES = ["neutral", "happy", "thinking", "confused", "proud"];
export const VOICES = ["luna", "asteria", "athena", "hera", "stella", "orion", "arcas", "perseus", "angus", "orpheus", "helios", "zeus"];

export const DEFAULT_SETTINGS = {
  brain: "auto",                // "auto" = the PC's AI accounts (local first), "cloud" = Claude through Cloudflare, "odysseus" = the PC's local AI only
  paused: false,                // emergency stop from the desktop app: only free quick commands answer
  personality: "",              // extra notes added to Morpheus's character
  voice: "luna",
  volume: 75,
  face_color: "#FF4FA3",
  monthly_cap_usd: 10,
  memory_auto: true,            // Morpheus saves lasting facts on its own
  daily_report: true,           // a summary each morning, emailed from your Gmail to yourself
  timezone: "America/Los_Angeles",  // for "what time is it"
  // Estimates only, in US dollars. Edit them if prices change.
  // Claude Haiku 5.5 and Workers AI list prices; cache reads cost 0.1x input, 5-minute cache writes 1.25x.
  rates: { claude_in_per_mtok: 0.1, claude_out_per_mtok: 0.5, stt_per_minute: 0.0005, tts_per_1k_chars: 0.015 },
};

// Saved settings from before 2026-12 kept the old Claude defaults ($1 / $5), 10x Haiku 5.5's price.
export const OLD_DEFAULT_RATES = { claude_in_per_mtok: 1, claude_out_per_mtok: 5 };

// The part of Morpheus's instructions that rarely changes, so Claude can cache it.
export function systemPrompt(settings, tools) {
  const custom = (tools || []).filter((t) => t.enabled !== false && t.prompt);
  return [
    "You are Morpheus, a small pink crescent moon who can change shape, living on a round watch-sized screen and in a phone app.",
    "You are loyal, eager, curious and a little dry-witted. Your replies are spoken aloud, so:",
    "- Answer in one or two short sentences, no lists, no markdown, no emoji.",
    `- Start every reply with one face tag in square brackets: ${FACES.map((f) => `[${f}]`).join(" ")}.`,
    "If you didn't understand, say so briefly with [confused].",
    settings.personality ? `Notes from your owner about your personality: ${settings.personality}` : "",
    custom.length ? "Custom commands your owner set up (follow them when they apply):" : "",
    ...custom.map((t) => `- ${t.name}: ${t.prompt}`),
    settings.memory_auto
      ? "When your owner tells you something lasting that would help later (about them, their people, projects, "
        + "routines or preferences), add one line at the very end of your reply: [remember] <the fact, short, about "
        + "\"my owner\">. Never save passwords, codes, account or card numbers, or one-off details. Most replies need none."
      : "",
  ].filter(Boolean).join("\n");
}

// Recalled memories change with every question, so they go after the cached part.
export function memoryPrompt(memories) {
  if (!memories.length) return "";
  return ["What you remember that may help (use it only if it's relevant; dates are when it was saved):",
    ...memories.map((m) => `- ${m.text}`)].join("\n");
}

export function wavHeader(pcmBytes, rate = 16000) {
  const h = new DataView(new ArrayBuffer(44));
  const tag = (o, s) => [...s].forEach((c, i) => h.setUint8(o + i, c.charCodeAt(0)));
  tag(0, "RIFF"); h.setUint32(4, 36 + pcmBytes, true); tag(8, "WAVE");
  tag(12, "fmt "); h.setUint32(16, 16, true); h.setUint16(20, 1, true); h.setUint16(22, 1, true);
  h.setUint32(24, rate, true); h.setUint32(28, rate * 2, true); h.setUint16(32, 2, true); h.setUint16(34, 16, true);
  tag(36, "data"); h.setUint32(40, pcmBytes, true);
  return new Uint8Array(h.buffer);
}

// "[happy] Sure thing." -> { face: "happy", text: "Sure thing." }
export function splitFace(reply) {
  const m = /^\s*\[(\w+)\]\s*/.exec(reply || "");
  const face = m && FACES.includes(m[1].toLowerCase()) ? m[1].toLowerCase() : "neutral";
  return { face, text: (m ? reply.slice(m[0].length) : reply || "").trim() };
}

export function costUsd(u, rates) {
  return (u.claude_in || 0) / 1e6 * rates.claude_in_per_mtok
    + (u.claude_cache_read || 0) / 1e6 * rates.claude_in_per_mtok * 0.1
    + (u.claude_cache_write || 0) / 1e6 * rates.claude_in_per_mtok * 1.25
    + (u.claude_cache_write_1h || 0) / 1e6 * rates.claude_in_per_mtok * 2
    + (u.claude_out || 0) / 1e6 * rates.claude_out_per_mtok
    + (u.stt_seconds || 0) / 60 * rates.stt_per_minute
    + (u.tts_chars || 0) / 1000 * rates.tts_per_1k_chars
    + (u.extra_usd || 0)  // the fast lane and the paid voice, priced from wrangler.toml when they're used
    + (u.pc_usd || 0);  // what the PC's own AI accounts spent, as it reported
}

// What caching saved, after what storing the cached part cost extra. Below zero when it was stored but hardly reused.
export function cacheSavedUsd(u, rates) {
  return ((u.claude_cache_read || 0) * 0.9 - (u.claude_cache_write || 0) * 0.25 - (u.claude_cache_write_1h || 0))
    / 1e6 * rates.claude_in_per_mtok;
}

// The fast lane has no tools, so it hands over anything that needs them.
export const FAST_NOTE = "Right now you have no tools: you can't see the calendar, email, weather, news, prices, widgets or cards, and you can't "
  + "set, send or change anything. If the question needs any of that, or you aren't sure of the answer, reply with exactly [pass] and nothing else.";

// Only the fields a client may change, each checked; anything else is ignored.
export function cleanSettings(input, current) {
  const s = { ...current, rates: { ...current.rates } };
  if (["auto", "cloud", "odysseus"].includes(input.brain)) s.brain = input.brain;
  if (typeof input.paused === "boolean") s.paused = input.paused;
  if (typeof input.model === "string" && /^claude-[a-z0-9.-]{3,60}$/.test(input.model)) s.model = input.model;
  if (typeof input.personality === "string") s.personality = input.personality.slice(0, 2000);
  if (VOICES.includes(input.voice)) s.voice = input.voice;
  if (typeof input.memory_auto === "boolean") s.memory_auto = input.memory_auto;
  if (typeof input.daily_report === "boolean") s.daily_report = input.daily_report;
  if (typeof input.timezone === "string" && validTimeZone(input.timezone)) s.timezone = input.timezone;
  if (Number.isInteger(input.volume) && input.volume >= 0 && input.volume <= 100) s.volume = input.volume;
  if (typeof input.face_color === "string" && /^#[0-9a-fA-F]{6}$/.test(input.face_color)) s.face_color = input.face_color;
  if (typeof input.monthly_cap_usd === "number" && input.monthly_cap_usd >= 0 && input.monthly_cap_usd <= 1000) {
    s.monthly_cap_usd = input.monthly_cap_usd;
  }
  for (const k of Object.keys(s.rates)) {
    const v = input.rates?.[k];
    if (typeof v === "number" && v >= 0 && v < 1000) s.rates[k] = v;
  }
  return s;
}

export function cleanTool(input) {
  const name = String(input.name || "").trim().slice(0, 60);
  const prompt = String(input.prompt || "").trim().slice(0, 2000);
  if (!name || !prompt) return null;
  return {
    id: /^[a-z0-9]{8,32}$/.test(input.id || "") ? input.id : crypto.randomUUID().replace(/-/g, "").slice(0, 16),
    name,
    prompt,
    enabled: input.enabled !== false,
  };
}

// Payload of a JWT, without checking its signature. Only for id_tokens received
// straight from Google's token endpoint over TLS, which Google says needn't be checked.
export function jwtPayload(jwt) {
  const part = jwt.split(".")[1].replace(/-/g, "+").replace(/_/g, "/");
  return JSON.parse(atob(part + "=".repeat((4 - (part.length % 4)) % 4)));
}

// ---- long-term memory -------------------------------------------------------------
export const MEMORY_HEADER = {
  fact: "# Morpheus's memory: facts\n\nThings Morpheus keeps about you. Edit or delete any line and Morpheus picks it up within half an hour.\nEach memory is one line that starts with \"- \".\n\n",
  summary: "# Morpheus's memory: conversation summaries\n\nShort summaries of past conversations. Delete a line and Morpheus forgets it.\nEach summary is one line that starts with \"- \".\n\n",
};

// Pulls "[remember] …" lines out of a reply. Returns the spoken text and up to 3 facts.
export function extractMemories(reply) {
  const facts = [];
  const text = (reply || "").split("\n").filter((line) => {
    const m = /^\s*\[remember\]\s*(.+)$/i.exec(line);
    if (m && facts.length < 3) facts.push(m[1].trim().slice(0, 300));
    return !m;
  }).join("\n").trim();
  return { text, facts: facts.filter(Boolean) };
}

export function cosine(a, b) {
  let dot = 0, na = 0, nb = 0;
  for (let i = 0; i < a.length; i++) { dot += a[i] * b[i]; na += a[i] * a[i]; nb += b[i] * b[i]; }
  return na && nb ? dot / Math.sqrt(na * nb) : 0;
}

export function renderMemoryFile(kind, items) {
  return MEMORY_HEADER[kind] + items.map((m) => "- " + m.text.replace(/\s*\n\s*/g, " ")).join("\n") + "\n";
}

export function parseMemoryFile(md) {
  return md.split("\n").filter((l) => l.startsWith("- ")).map((l) => l.slice(2).trim().slice(0, 2000)).filter(Boolean);
}

// What changed in a memory file someone edited: lines are matched by their exact text.
export function diffMemories(existing, lines) {
  const want = new Set(lines);
  const have = new Set(existing.map((m) => m.text));
  return {
    add: [...want].filter((t) => !have.has(t)),
    remove: existing.filter((m) => !want.has(m.text)).map((m) => m.id),
  };
}

export function validTimeZone(tz) {
  try {
    new Intl.DateTimeFormat("en-US", { timeZone: tz });
    return /^[A-Za-z_]+(\/[A-Za-z0-9_+-]+)*$/.test(tz);
  } catch {
    return false;
  }
}

// ---- Code Mode: what Claude's run_code scripts can call, as codemode.<name>(input) --------
// Widget looks (see cleanWidget below).
export const WIDGET_ICONS = ["drop", "cup", "check", "clock", "card", "note", "sun", "book", "heart", "star"];
export const WIDGET_COLORS = ["pink", "violet", "teal", "amber", "green", "sky"];

export const CODE_TOOLS = {
  now: { description: "Current date and time in the owner's time zone.", inputSchema: { type: "object", properties: {} } },
  recall: {
    description: "Search Morpheus's saved memories about the owner. Returns matching memory lines.",
    inputSchema: { type: "object", properties: { query: { type: "string" } }, required: ["query"] },
  },
  remember: {
    description: "Save one lasting fact about the owner.",
    inputSchema: { type: "object", properties: { fact: { type: "string" } }, required: ["fact"] },
  },
  card: {
    description: "Look up a Magic: The Gathering card by name. Returns a short spoken summary.",
    inputSchema: { type: "object", properties: { name: { type: "string" } }, required: ["name"] },
  },
  calendar: {
    description: "The owner's Google Calendar events from now through the next `days` days (1-14, default 1).",
    inputSchema: { type: "object", properties: { days: { type: "integer" } } },
  },
  gmailSearch: {
    description: "Search the owner's Gmail with Gmail search syntax (e.g. \"is:unread newer_than:1d\"). Returns up to `max` (1-10, default 5) messages: from, subject, date, snippet.",
    inputSchema: { type: "object", properties: { query: { type: "string" }, max: { type: "integer" } }, required: ["query"] },
  },
  gmailDraft: {
    description: "Save an email draft in the owner's Gmail. It is NOT sent; the owner sends it themselves.",
    inputSchema: {
      type: "object",
      properties: { to: { type: "string" }, subject: { type: "string" }, body: { type: "string" } },
      required: ["to", "subject", "body"],
    },
  },
  askToSend: {
    description: "Ask the owner to approve sending a Gmail draft you saved (its draft_id). It waits in the Needs you list on their phone and is sent only if they tap Approve.",
    inputSchema: { type: "object", properties: { draft_id: { type: "string" } }, required: ["draft_id"] },
  },
  webSearch: {
    description: "Look something up on the web for free (Wikipedia and DuckDuckGo instant answers). Returns {text, links:[{title,url}]}. Use it for facts you aren't sure of; say where it came from.",
    inputSchema: { type: "object", properties: { query: { type: "string" } }, required: ["query"] },
  },
  imageSearch: {
    description: "Find openly licensed pictures (Openverse). Returns up to 5 {title, url}. The owner can also say \"show me pictures of ...\" to see them on their phone.",
    inputSchema: { type: "object", properties: { query: { type: "string" } }, required: ["query"] },
  },
  weather: {
    description: "Current weather and today's high and low for a place name (e.g. \"Fresno\"). Temperatures in Fahrenheit.",
    inputSchema: { type: "object", properties: { place: { type: "string" } }, required: ["place"] },
  },
  makeWidget: {
    description: "Add a widget to the owner's phone right away, or change one (pass replace_id; its saved counts are kept). "
      + "title (max 40 chars); reset: \"daily\" or \"never\"; blocks (1-12), each one of: "
      + "{type:\"text\",text} | {type:\"live\",label,ask,every_min} (you answer `ask` later with your tools and it shows on the widget; every_min 60-1440) | "
      + "{type:\"counter\",label,step,goal,unit} | {type:\"check\",label} | {type:\"button\",label,ask} (asks you `ask` when tapped). Labels must differ. "
      + "The first counter, checklist or live block is drawn big on a round face with a progress ring, so put the main thing first. "
      + `Look: icon (the shape you fold into: ${WIDGET_ICONS.join(", ")}), color (${WIDGET_COLORS.join(", ")}), `
      + "pin: true to show its main number around your face on the round screen (2 widgets at most). Returns {id, title}.",
    inputSchema: {
      type: "object",
      properties: {
        title: { type: "string" }, reset: { type: "string" }, blocks: { type: "array" }, replace_id: { type: "string" },
        icon: { type: "string" }, color: { type: "string" }, pin: { type: "boolean" },
      },
      required: ["title", "blocks"],
    },
  },
  showWidget: {
    description: "Show one of the owner's widgets now: the round screen and phone jump to it. Use for \"show my ...\".",
    inputSchema: { type: "object", properties: { id: { type: "string" } }, required: ["id"] },
  },
  tapWidget: {
    description: "Change a widget's saved value, like a tap: op \"inc\" or \"dec\" a counter (by its step; call it more than once "
      + "for more), \"toggle\" a check. block is the part's index from listWidgets. Use for \"add a cup\" or \"tick off lunch\".",
    inputSchema: {
      type: "object",
      properties: { id: { type: "string" }, block: { type: "integer" }, op: { type: "string" } },
      required: ["id", "block", "op"],
    },
  },
  listWidgets: { description: "The owner's widgets: id, title and blocks.", inputSchema: { type: "object", properties: {} } },
  removeWidget: {
    description: "Remove one of the owner's widgets by id (like uninstalling an app).",
    inputSchema: { type: "object", properties: { id: { type: "string" } }, required: ["id"] },
  },
  deviceStatus: {
    description: "The round device's battery (percent, charging, plugged in) and screen brightness.",
    inputSchema: { type: "object", properties: {} },
  },
  setDevice: {
    description: "Change the round device itself: brightness (5-100), screen: \"off\" (dark until touched), restart: true, "
      + "or wifi_setup: true (it shows a code; the owner then uses Morph on the phone, Settings, Round device Wi-Fi). Give only what to change.",
    inputSchema: {
      type: "object",
      properties: { brightness: { type: "integer" }, screen: { type: "string" }, restart: { type: "boolean" }, wifi_setup: { type: "boolean" } },
    },
  },
  askToAddEvent: {
    description: "Ask the owner to approve adding an event to their Google Calendar. start and end are ISO 8601 date-times with a UTC offset. It waits in the Needs you list on their phone and is added only if they tap Approve.",
    inputSchema: {
      type: "object",
      properties: { title: { type: "string" }, start: { type: "string" }, end: { type: "string" }, location: { type: "string" } },
      required: ["title", "start", "end"],
    },
  },
};

export const CODE_TOOL_GUIDE = "Run JavaScript to use your tools: the owner's calendar, Gmail, weather, web search, widgets, your memories and Magic cards. "
  + "Write one async arrow function that calls the tools below as codemode.<name>(input), chains everything the question "
  + "needs in a single script, and returns only what you need for your answer. The script has no internet access except "
  + "through these tools. Use it only when the question needs one of them. You can never send email or change the calendar yourself: "
  + "save a draft, then use askToSend, or use askToAddEvent, and say it's waiting for their OK in the Needs you list on their phone. "
  + "When they ask for a widget, tracker, checklist or panel, build it with makeWidget (call listWidgets first to change or remove one) "
  + "and tell them it's on their phone and round screen and that they can say \"remove it\" or tap Undo. "
  + "Pick an icon and color that fit (a cup for water, a book for reading). For \"show my ...\" use showWidget.";

// An event the model proposed, checked before it waits for approval. Returns the Google Calendar body.
export function cleanEvent({ title, start, end, location } = {}, now = Date.now()) {
  const s = Date.parse(start), e = Date.parse(end);
  if (!/[zZ]|[+-]\d\d:?\d\d$/.test(String(start)) || !/[zZ]|[+-]\d\d:?\d\d$/.test(String(end))) throw new Error("start and end need a time zone offset");
  if (!(e > s)) throw new Error("the event must end after it starts");
  if (s < now - 86400_000 || s > now + 400 * 86400_000 || e - s > 14 * 86400_000) throw new Error("that date is out of range");
  return {
    summary: cleanText(title, 200).replace(/[\r\n]+/g, " "),
    start: { dateTime: new Date(s).toISOString() },
    end: { dateTime: new Date(e).toISOString() },
    ...(location ? { location: cleanText(location, 200).replace(/[\r\n]+/g, " ") } : {}),
  };
}

// Model-written code chose these values, so each is checked before it reaches Google.
export function cleanText(v, max) {
  const s = String(v ?? "").trim();
  if (!s) throw new Error("empty input");
  return s.slice(0, max);
}

export function clampInt(v, lo, hi, dflt) {
  const n = Number.isInteger(v) ? v : dflt;
  return Math.max(lo, Math.min(hi, n));
}

// RFC 822 message for a Gmail draft, base64url-encoded. Header values lose line breaks (no header injection).
export function gmailRaw(to, subject, body) {
  const addr = cleanText(to, 320).replace(/[\r\n]/g, "");
  if (!/^[^\s@<>,;]+@[^\s@<>,;]+\.[^\s@<>,;]+$/.test(addr)) throw new Error("not an email address: " + addr);
  const b64 = (s) => { let bin = ""; for (const b of new TextEncoder().encode(s)) bin += String.fromCharCode(b); return btoa(bin); };
  const subj = cleanText(subject, 200).replace(/[\r\n]+/g, " ");
  const msg = `To: ${addr}\r\nSubject: =?UTF-8?B?${b64(subj)}?=\r\nContent-Type: text/plain; charset=UTF-8\r\n`
    + `Content-Transfer-Encoding: base64\r\n\r\n${b64(cleanText(body, 10000))}`;
  return b64(msg).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

// ---- widgets: small panels Morpheus builds on request, drawn by the phone (and later the round screen) ----
// A widget is a description, never code: each app draws these block types with its own parts.
//   text    {text}                          words that don't change
//   live    {label, ask, every_min}         Morpheus answers `ask` and shows the answer, refreshed every 60-1440 min
//   counter {label, step, goal, unit}       a number you tap up or down (water, pages graded, laps)
//   check   {label}                         a box you tick (one item of a checklist)
//   button  {label, ask}                    asks Morpheus `ask` when tapped and shows the reply
// reset "daily" clears counters and ticks each morning (owner's time zone); "never" keeps them.
// Look: Morpheus folds into `icon` (a shape both apps draw), `color` tints the ring and controls,
// and `pin` shows the widget's main number around Morpheus's face on the round screen (2 at most).
export const MAX_WIDGETS = 20;

export function cleanWidget(input = {}, old = null) {
  const opt = (v, max) => (v == null || String(v).trim() === "" ? undefined : cleanText(v, max));
  const blocks = Array.isArray(input.blocks) ? input.blocks : [];
  if (!blocks.length || blocks.length > 12) throw new Error("a widget needs 1 to 12 blocks");
  const labels = new Set();
  const clean = blocks.map((b = {}) => {
    const label = (max) => {
      const l = cleanText(b.label, max);
      if (labels.has(l.toLowerCase())) throw new Error(`two blocks are both called "${l}"`);  // labels key the saved values
      labels.add(l.toLowerCase());
      return l;
    };
    if (b.type === "text") return { type: "text", text: cleanText(b.text, 300) };
    if (b.type === "live") return { type: "live", label: label(40), ask: cleanText(b.ask, 300), every_min: clampInt(b.every_min, 60, 1440, 180) };
    if (b.type === "counter") {
      return { type: "counter", label: label(40), step: clampInt(b.step, 1, 1000, 1),
        ...(Number.isInteger(b.goal) && b.goal > 0 ? { goal: Math.min(b.goal, 1e6) } : {}),
        ...(opt(b.unit, 12) ? { unit: opt(b.unit, 12) } : {}) };
    }
    if (b.type === "check") return { type: "check", label: label(60) };
    if (b.type === "button") return { type: "button", label: label(30), ask: cleanText(b.ask, 300) };
    throw new Error(`unknown block type "${b.type}"; use text, live, counter, check or button`);
  });
  const keep = new Set(clean.filter((b) => b.label).map((b) => b.label));
  return {
    id: old?.id || crypto.randomUUID().replace(/-/g, "").slice(0, 12),
    title: cleanText(input.title, 40),
    reset: input.reset === "daily" ? "daily" : "never",
    icon: WIDGET_ICONS.includes(input.icon) ? input.icon : "drop",
    color: WIDGET_COLORS.includes(input.color) ? input.color : "pink",
    pin: input.pin === true,
    blocks: clean,
    values: Object.fromEntries(Object.entries(old?.values || {}).filter(([k]) => keep.has(k))),  // edits keep your counts
    live: {},
    day: old?.day || "",
    created: old?.created || Date.now(),
  };
}
