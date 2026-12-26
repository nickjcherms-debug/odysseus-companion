// Speaks an answer while it's still being written: each finished sentence goes to the voice at once, and the
// sound leaves in order. The round device gets frames: one letter, four bytes of length (little endian), the content.
//   J  {"face","text","volume","widget"}: what to show; text grows as the answer does
//   A  16 kHz 16-bit mono sound
import { FACES } from "./odie.js";

const END = /[.!?…]["'”’)\]]*(?=\s)|\n/g;
const SHORT = /(?:\b(?:Dr|Mr|Mrs|Ms|St|vs|etc|e\.g|i\.e|a\.m|p\.m|No)|\b[A-Z])\.$/;

export function frame(letter, bytes) {
  const out = new Uint8Array(5 + bytes.length);
  out[0] = letter.charCodeAt(0);
  new DataView(out.buffer).setUint32(1, bytes.length, true);
  out.set(bytes, 5);
  return out;
}

// Splits text that arrives in pieces into sentences worth saying. Notes to memory and face tags aren't spoken.
export class Sentences {
  constructor(onSentence) { this.onSentence = onSentence; this.rest = ""; this.face = "neutral"; }

  push(piece) {
    this.rest += piece;
    let from = 0;
    END.lastIndex = 0;
    for (let m; (m = END.exec(this.rest));) {
      const to = m.index + m[0].length, part = this.rest.slice(from, to);
      if (m[0] !== "\n" && (part.trim().replace(/^\[\w+\]\s*/, "").length < 12 || SHORT.test(part))) continue;  // too short to sound natural alone
      this.#give(part);
      from = to;
    }
    this.rest = this.rest.slice(from);
  }

  end() { this.#give(this.rest); this.rest = ""; }

  #give(part) {
    let text = part.trim();
    if (/^\[remember\]/i.test(text)) return;
    const m = /^\[(\w+)\]\s*/.exec(text);
    if (m) {
      if (FACES.includes(m[1].toLowerCase())) this.face = m[1].toLowerCase();
      text = text.slice(m[0].length);
    }
    if (text) this.onSentence(text, this.face);
  }
}

// tts(text) resolves to a stream of sound. write(bytes) sends to the device.
export class Speaker {
  constructor({ tts, write, volume }) {
    Object.assign(this, { tts, write, volume, said: "", first: 0, last: Promise.resolve(), sentences: new Sentences((t, f) => this.#say(t, f)) });
  }

  get spoke() { return !!this.said; }
  push(piece) { this.sentences.push(piece); }

  #say(text, face) {
    const shown = (this.said = (this.said + " " + text).trim()).slice(0, 1000);
    const sound = this.tts(text).catch((e) => (console.error("odie speak:", e.message), null));  // begun now, while the one before plays
    this.last = this.last.then(async () => {
      const stream = await sound;
      await this.show({ face, text: shown });
      if (!stream) return;  // no voice: the words are still on the screen
      let odd = null;  // a sample is two bytes, and pieces can split one
      for await (let bytes of stream) {
        if (odd) { const joined = new Uint8Array(bytes.length + 1); joined[0] = odd[0]; joined.set(bytes, 1); bytes = joined; odd = null; }
        if (bytes.length % 2) { odd = bytes.slice(-1); bytes = bytes.slice(0, -1); }
        if (!bytes.length) continue;
        this.first ||= Date.now();
        await this.write(frame("A", bytes));
      }
    });
  }

  show(o) { return this.write(frame("J", new TextEncoder().encode(JSON.stringify({ volume: this.volume, ...o })))); }
  async end() { this.sentences.end(); await this.last; }
}

// A streamed reply in the format Groq, Gemini and OpenAI share: its text pieces, and what it used if it says.
export async function readChatStream(body, onText) {
  let rest = "", usage = null, done = false;
  const decoder = new TextDecoder();
  for await (const bytes of body) {
    rest += decoder.decode(bytes, { stream: true });
    const lines = rest.split("\n");
    rest = lines.pop();
    for (const line of lines) {
      if (!line.startsWith("data:")) continue;
      if (line.slice(5).trim() === "[DONE]") { done = true; continue; }
      const e = JSON.parse(line.slice(5));
      if (e.error) throw new Error(e.error.message || "stream error");
      usage = e.usage || e.x_groq?.usage || usage;
      const c = e.choices?.[0];
      if (c?.delta?.content) onText(c.delta.content);
      if (c?.finish_reason) done = true;
    }
  }
  if (!done) throw new Error("the answer broke off");
  return usage;
}

// Claude's streamed reply, put back together into what the ordinary reply would have been.
export async function readClaudeStream(body, onText) {
  const out = { content: [], usage: {}, stop_reason: null };
  const json = {};
  let rest = "";
  const decoder = new TextDecoder();
  for await (const bytes of body) {
    rest += decoder.decode(bytes, { stream: true });
    const lines = rest.split("\n");
    rest = lines.pop();
    for (const line of lines) {
      if (!line.startsWith("data:")) continue;
      const e = JSON.parse(line.slice(5));
      if (e.type === "message_start") Object.assign(out.usage, e.message.usage);
      else if (e.type === "content_block_start") { out.content[e.index] = { ...e.content_block }; json[e.index] = ""; }
      else if (e.type === "content_block_delta" && e.delta.type === "text_delta") { out.content[e.index].text += e.delta.text; onText(e.delta.text); }
      else if (e.type === "content_block_delta" && e.delta.type === "input_json_delta") json[e.index] += e.delta.partial_json;
      else if (e.type === "content_block_stop" && out.content[e.index]?.type === "tool_use") out.content[e.index].input = JSON.parse(json[e.index] || "{}");
      else if (e.type === "message_delta") { out.stop_reason = e.delta.stop_reason; Object.assign(out.usage, e.usage); }
      else if (e.type === "error") throw new Error("Claude: " + (e.error?.message || "stream error"));
    }
  }
  if (!out.stop_reason) throw new Error("Claude's answer broke off");
  return out;
}
