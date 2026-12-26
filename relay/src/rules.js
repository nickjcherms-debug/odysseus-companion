// Quick commands answered without any AI: instant and free. matchRule() only reads the words;
// Account.runRule() carries them out. Anything not matched goes to the brain as before.

const PREFIX = /^(hey |ok |okay )?(morpheus|morph|odie)[,!.]?\s+/i;

const RULES = [
  ["time", /^(what('s| is) the time|what time is it)( now| right now)?$/],
  ["date", /^(what('s| is) (the date|today('s date)?)|what day is (it|today))( today)?$/],
  ["volume", /^(set (the )?)?volume (to )?(\d{1,3})( ?percent| ?%)?$/, (m) => ({ level: Number(m[4]) })],
  ["volume", /^(louder|volume up|turn (it )?up)$/, () => ({ step: 10 })],
  ["volume", /^(quieter|softer|volume down|turn (it )?down)$/, () => ({ step: -10 })],
  ["remember", /^remember (that )?(.{3,300})$/, (m) => ({ fact: m[2] })],
  ["card", /^(look ?up|find|show me) (the )?(magic |mtg )?card (.{2,80})$/, (m) => ({ name: m[4] })],
  ["card", /^card (.{2,80})$/, (m) => ({ name: m[1] })],
  ["usage", /^(how much (have you|did you) (cost|spend)|what('s| is) (my|your|the) (usage|cost|spend(ing)?))( so far)?( this month)?$/],
];

// "Hey Morpheus, what time is it?" -> { rule: "time" }
export function matchRule(text) {
  const t = String(text || "").trim().replace(PREFIX, "").replace(/[\s.!?]+$/, "");
  const lower = t.toLowerCase();
  for (const [rule, re, args] of RULES) {
    const m = re.exec(lower);
    if (!m) continue;
    const got = args ? args(m) : {};
    // Keep the owner's own wording (and capitals) for a fact or card name.
    if (got.fact) got.fact = t.slice(t.length - got.fact.length);
    if (got.name) got.name = t.slice(t.length - got.name.length);
    return { rule, ...got };
  }
  return null;
}

export function sayTime(date, timeZone) {
  return new Intl.DateTimeFormat("en-US", { timeZone, hour: "numeric", minute: "2-digit" }).format(date);
}

export function sayDate(date, timeZone) {
  return new Intl.DateTimeFormat("en-US", { timeZone, weekday: "long", month: "long", day: "numeric" }).format(date);
}

// A Scryfall card, short enough to say aloud.
export function sayCard(c) {
  const face = c.card_faces?.[0] ?? c;
  const text = (face.oracle_text || "").replace(/\s*\n\s*/g, " ");
  const price = c.prices?.usd ? ` It's about $${c.prices.usd}.` : "";
  const short = text.length > 260 ? text.slice(0, 257).replace(/\s+\S*$/, "") + "…" : text;
  return `${c.name}${face.mana_cost ? `, ${face.mana_cost}` : ""}. ${face.type_line || c.type_line}. ${short}${price}`;
}
