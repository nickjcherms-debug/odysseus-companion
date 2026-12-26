// What can change without rebuilding an app or the device's firmware. The values are in wrangler.toml under [vars];
// the keys are Worker secrets. Everything here that costs money is off until its key is added.
const FAST = {
  groq: { url: "https://api.groq.com/openai/v1/chat/completions", key: "GROQ_API_KEY" },
  gemini: { url: "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions", key: "GEMINI_API_KEY" },
};

// The quick AI for short spoken questions, or null when it isn't set up.
export function fastLane(env) {
  const p = FAST[env.FAST_LLM_PROVIDER];
  if (!p || !env.FAST_LLM_MODEL || !env[p.key]) return null;
  return { url: p.url, key: env[p.key], model: env.FAST_LLM_MODEL,
    in_per_mtok: price(env.FAST_LLM_IN_PER_MTOK), out_per_mtok: price(env.FAST_LLM_OUT_PER_MTOK) };
}

const AURA2 = ["asteria", "athena", "hera", "luna", "orion", "arcas", "orpheus", "zeus"];  // of the voices the apps offer

// The better voice, or null when it isn't set up. run(text, voice) resolves to a stream of 16 kHz 16-bit mono sound.
export function paidVoice(env) {
  const usd_per_1k = price(env.PAID_TTS_USD_PER_1K);
  if (env.PAID_TTS_PROVIDER === "aura-2") {
    return { usd_per_1k, run: async (text, voice) => {
      const r = await env.AI.run(env.AURA2_MODEL, { text, speaker: AURA2.includes(voice) ? voice : "luna",
        encoding: "linear16", container: "none", sample_rate: 16000 }, { returnRawResponse: true });
      if (r.ok === false) throw new Error("Aura-2 " + r.status);
      return r.body ?? r;
    } };
  }
  if (env.PAID_TTS_PROVIDER === "elevenlabs" && env.ELEVENLABS_API_KEY && env.ELEVENLABS_VOICE_ID) {
    return { usd_per_1k, run: async (text) => {
      const r = await fetch(`https://api.elevenlabs.io/v1/text-to-speech/${encodeURIComponent(env.ELEVENLABS_VOICE_ID)}/stream?output_format=pcm_16000`, {
        method: "POST", headers: { "xi-api-key": env.ELEVENLABS_API_KEY, "content-type": "application/json" },
        body: JSON.stringify({ text, model_id: env.ELEVENLABS_MODEL }),
      });
      if (!r.ok) throw new Error("ElevenLabs " + r.status);
      return r.body;
    } };
  }
  return null;
}

// A missing or mistyped price counts as a high one, so the monthly budget errs on stopping early.
function price(v) {
  const n = Number(v);
  return v !== "" && v != null && n >= 0 ? n : 100;
}
