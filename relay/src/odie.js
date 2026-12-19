// Small pure helpers for the Odie account (account.js). Kept separate so they can be unit-tested.

export const FACES = ["neutral", "happy", "thinking", "confused", "proud"];
export const VOICES = ["luna", "asteria", "athena", "hera", "stella", "orion", "arcas", "perseus", "angus", "orpheus", "helios", "zeus"];

export const DEFAULT_SETTINGS = {
  brain: "cloud",               // "cloud" = Claude through Cloudflare, "odysseus" = the PC's local AI
  model: "claude-haiku-5-5",
  personality: "",              // extra notes added to Odie's character
  voice: "luna",
  volume: 75,
  face_color: "#FF4FA3",
  monthly_cap_usd: 10,
  // Estimates only, in US dollars. Edit them if prices change.
  rates: { claude_in_per_mtok: 1, claude_out_per_mtok: 5, stt_per_minute: 0.0005, tts_per_1k_chars: 0.015 },
};

export function systemPrompt(settings, tools) {
  const custom = (tools || []).filter((t) => t.enabled !== false && t.prompt);
  return [
    "You are Odie, a small pink shapeshifting companion living on a round watch-sized screen and in a phone app.",
    "You are loyal, eager, curious and a little dry-witted. Your replies are spoken aloud, so:",
    "- Answer in one or two short sentences, no lists, no markdown, no emoji.",
    `- Start every reply with one face tag in square brackets: ${FACES.map((f) => `[${f}]`).join(" ")}.`,
    "If you didn't understand, say so briefly with [confused].",
    settings.personality ? `Notes from your owner about your personality: ${settings.personality}` : "",
    custom.length ? "Custom commands your owner set up (follow them when they apply):" : "",
    ...custom.map((t) => `- ${t.name}: ${t.prompt}`),
  ].filter(Boolean).join("\n");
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
    + (u.claude_out || 0) / 1e6 * rates.claude_out_per_mtok
    + (u.stt_seconds || 0) / 60 * rates.stt_per_minute
    + (u.tts_chars || 0) / 1000 * rates.tts_per_1k_chars;
}

// Only the fields a client may change, each checked; anything else is ignored.
export function cleanSettings(input, current) {
  const s = { ...current, rates: { ...current.rates } };
  if (["cloud", "odysseus"].includes(input.brain)) s.brain = input.brain;
  if (typeof input.model === "string" && /^claude-[a-z0-9.-]{3,60}$/.test(input.model)) s.model = input.model;
  if (typeof input.personality === "string") s.personality = input.personality.slice(0, 2000);
  if (VOICES.includes(input.voice)) s.voice = input.voice;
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
