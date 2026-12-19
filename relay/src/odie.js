// Odie device brain: POST /odie/talk
//
// The round ESP32-S3 device sends what you said as raw 16 kHz, 16-bit mono PCM.
// This turns it into text (Workers AI Whisper), asks Claude for a short spoken
// reply, and streams the reply back as 16 kHz WAV (Workers AI Aura).
//
//   POST /odie/talk   Authorization: Bearer <ODIE_DEVICE_TOKEN>   body: PCM
//   -> 200 audio/wav  X-Odie-Face: neutral|happy|thinking|confused|proud
//                     X-Odie-Text: the reply, URL-encoded
//
// Secrets: ANTHROPIC_API_KEY, ODIE_DEVICE_TOKEN.  Var: ODIE_MODEL (optional).

const SAMPLE_RATE = 16000;
const MAX_PCM = 16000 * 2 * 20; // 20 s of audio
const FACES = ["neutral", "happy", "thinking", "confused", "proud"];

const SYSTEM = `You are Odie, a small pink shapeshifting companion living on a round watch-sized screen.
You are loyal, eager, curious and a little dry-witted. Your replies are spoken aloud, so:
- Answer in one or two short sentences, no lists, no markdown, no emoji.
- Start every reply with one face tag in square brackets: ${FACES.map((f) => `[${f}]`).join(" ")}.
If you didn't understand, say so briefly with [confused].`;

export function wavHeader(pcmBytes, rate = SAMPLE_RATE) {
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

async function ask(env, heard) {
  const r = await fetch("https://api.anthropic.com/v1/messages", {
    method: "POST",
    headers: {
      "x-api-key": env.ANTHROPIC_API_KEY,
      "anthropic-version": "2023-06-01",
      "content-type": "application/json",
    },
    body: JSON.stringify({
      model: env.ODIE_MODEL || "claude-haiku-5-5",
      max_tokens: 200,
      system: SYSTEM,
      messages: [{ role: "user", content: heard }],
    }),
  });
  if (!r.ok) throw new Error(`Claude ${r.status}: ${(await r.text()).slice(0, 200)}`);
  const data = await r.json();
  return data.content.filter((c) => c.type === "text").map((c) => c.text).join(" ");
}

export async function talk(request, env, sameString) {
  if (request.method !== "POST") return new Response("Use POST", { status: 405 });
  const token = (request.headers.get("Authorization") || "").replace(/^Bearer /, "");
  if (!env.ODIE_DEVICE_TOKEN || !sameString(token, env.ODIE_DEVICE_TOKEN)) {
    return new Response("Unauthorized", { status: 401 });
  }
  const pcm = new Uint8Array(await request.arrayBuffer());
  if (pcm.length < SAMPLE_RATE / 2 || pcm.length > MAX_PCM) {
    return new Response("Audio must be 0.25 to 20 seconds", { status: 400 });
  }
  const wav = new Uint8Array(44 + pcm.length);
  wav.set(wavHeader(pcm.length)); wav.set(pcm, 44);

  let face = "confused";
  let text = "Sorry, I couldn't hear you. Try again?";
  try {
    const heard = ((await env.AI.run("@cf/openai/whisper", { audio: [...wav] })).text || "").trim();
    if (heard) ({ face, text } = splitFace(await ask(env, heard)));
  } catch (e) {
    console.error("odie talk:", e.message);
    text = "My brain hiccuped. Try again in a moment.";
  }
  // shortcut: one stock Aura voice; swap in the phone-run custom voice in step 3.
  const audio = await env.AI.run(
    "@cf/deepgram/aura-1",
    { text, speaker: "luna", encoding: "linear16", container: "wav", sample_rate: SAMPLE_RATE },
    { returnRawResponse: true },
  );
  return new Response(audio.body ?? audio, {
    headers: {
      "content-type": "audio/wav",
      "x-odie-face": face,
      "x-odie-text": encodeURIComponent(text).slice(0, 4000),
    },
  });
}
