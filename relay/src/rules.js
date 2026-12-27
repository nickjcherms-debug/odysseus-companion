// Quick commands answered without any AI: instant and free. matchRule() only reads the words;
// Account.runRule() carries them out. Anything not matched goes to the brain as before.

const PREFIX = /^(hey |ok |okay )?(morpheus|morph|odie)[,!.]?\s+/i;

const NUMBERS = { a: 1, an: 1, one: 1, two: 2, three: 3, four: 4, five: 5, six: 6, seven: 7, eight: 8, nine: 9, ten: 10, fifteen: 15,
  twenty: 20, thirty: 30, "forty-five": 45, "forty five": 45, sixty: 60, "half an": 0.5 };
const LENGTH = `(\\d{1,3}|${Object.keys(NUMBERS).sort((a, b) => b.length - a.length).join("|")})[ -](minute|min|hour|hr)s?`;
const CLOCK = "(?:(today|tonight|tomorrow) )?at (?:(\\d{1,2})(?::(\\d{2}))? ?([ap])\\.? ?m\\.?|(noon|midnight))(?: (today|tonight|tomorrow))?";
const minutes = (n, unit) => Math.round((NUMBERS[n] ?? Number(n)) * (unit.startsWith("h") ? 60 : 1));

// "at 5:30 pm tomorrow" -> { at: "17:30", tomorrow: true }. A time without am or pm isn't clear enough.
function clock([before, h, m, half, word, after]) {
  const at = word ? (word === "noon" ? "12:00" : "00:00")
    : Number(h) >= 1 && Number(h) <= 12 && Number(m || 0) < 60
      ? `${String((Number(h) % 12) + (half === "p" ? 12 : 0)).padStart(2, "0")}:${m || "00"}` : null;
  return at && { at, tomorrow: before === "tomorrow" || after === "tomorrow" };
}

// "call Mom on Friday" at 5 pm isn't today's: any other day is for the brain to work out.
const OTHER_DAY = /\b(every|each|next|weekly|daily|weekends?|(mon|tues?|wednes|thurs?|fri|satur|sun)days?|the \d{1,2}(st|nd|rd|th)|(january|february|march|april|may|june|july|august|september|october|november|december) \d)\b/;
const onDay = (task, c) => (c && !OTHER_DAY.test(task) ? { task, ...c } : null);

// For the Table rules: a player is "i"/"my" (the owner) or a name of one or two words.
const WHO = "i|[a-z][a-z]{0,23}(?: [a-z]{1,23})?";
const NUM = `\\d{1,3}|${Object.keys(NUMBERS).filter((k) => !/^(a|an|half an)$/.test(k)).sort((a, b) => b.length - a.length).join("|")}`;
const num = (n) => NUMBERS[n] ?? Number(n);
const who = (w) => (w === "i" || w === "my" ? "me" : w);
const sign = (verb) => (/^(gain|gains|gained)$/.test(verb) ? 1 : -1);

const DEVICE = "(?:the |your )?(?:round )?(?:device|screen|morpheus)";
const pct = (n) => Math.max(5, Math.min(100, Number(n)));

const RULES = [
  ["battery", /^(what('s| is) )?(your |the )?(round device('s)? )?battery( level| life)?$|^how much battery( do you have| is left| have you got)?( left)?$/],
  ["device", /^(set )?(the |your |screen )*brightness (to )?(\d{1,3})( ?percent| ?%)?$/, (m) => ({ cmd: { brightness: pct(m[4]) }, say: `Brightness ${pct(m[4])}.` })],
  ["device", /^(dim (the |your )?screen|dimmer|make (the |your )?screen dimmer)$/, () => ({ cmd: { brightness: 30 }, say: "Dimmed." })],
  ["device", /^(brighter|brighten (the |your )?screen|full brightness|make (the |your )?screen brighter)$/, () => ({ cmd: { brightness: 100 }, say: "Full brightness." })],
  ["device", /^(turn (off )?(the |your )?screen( off)?|screen off|go dark)$/, () => ({ cmd: { screen: "off" }, say: "Screen off. Touch it to wake me." })],
  ["device", new RegExp(`^(restart|reboot)( yourself| ${DEVICE})?$`), () => ({ cmd: { restart: true }, say: "Restarting. Back in a few seconds." })],
  ["device", /^(set up|change|reset|fix)( the| your)? wi-?fi$/, () => ({ cmd: { wifi_setup: true },
    say: "Okay. My screen will show a code. Open Morph on your phone, then Settings, Round device Wi-Fi." })],
  ["pc", /^(what('s| is) )?(my |the )?(pc|computer)('s)? status$|^status$|^is (my|the) (pc|computer) (on|online|connected|awake)$/],
  // Timers and alarms ring on the round device; reminders with a task still go on the calendar.
  ["timer", new RegExp(`^(?:set|start) (?:a |an )?(?:timer (?:for |of )?${LENGTH}|${LENGTH} timer)$`),
    (m) => ({ in_min: minutes(m[1] || m[3], m[2] || m[4]) })],
  ["alarm", new RegExp(`^(?:set (?:an |my )?alarm (?:for |at )?|wake me up at |alarm (?:for |at ))${CLOCK.replace("(?:(today|tonight|tomorrow) )?at ", "(?:(today|tonight|tomorrow) )?(?:at )?")}( every day| daily| on weekdays)?$`),
    (m) => { const c = clock(m.slice(1, 7)); return c && { ...c, daily: !!m[7] && !m[7].includes("weekdays"), weekdays: !!m[7]?.includes("weekdays") }; }],
  ["watch", /^(cancel|delete|stop|clear) (the |my |all )?(timers?)$/, () => ({ cmd: { cancel: "timers" }, say: "Timers cancelled." })],
  ["watch", /^(cancel|delete|turn off|clear) (the |my |all )?(alarms?)$/, () => ({ cmd: { cancel: "alarms" }, say: "Alarms cancelled." })],
  ["watch", /^(stop|stop (it|the alarm|the timer|ringing)|dismiss|i'?m up)$/, () => ({ cmd: { ring: "stop" }, say: "Okay." })],
  ["watch", /^(snooze|snooze (it|the alarm))$/, () => ({ cmd: { ring: "snooze" }, say: "Snoozing for nine minutes." })],
  ["watch", /^(change|switch|next) (the |your )?(clock |watch )?face$/, () => ({ cmd: { face: "next" }, say: "New clock face." })],
  ["watch", /^(use |show |switch to )?(the |an? )?(morpheus|digital|analog|analogue) (clock |watch )?face$/,
    (m) => { const f = m[3].startsWith("analog") ? "analog" : m[3]; return { cmd: { face: f }, say: f === "morpheus" ? "Back to my face." : `${f[0].toUpperCase() + f.slice(1)} clock face.` }; }],
  ["watch", /^(use |show |switch to |give me )?(the )?robot (eyes|face)$/, () => ({ cmd: { face: "robot" }, say: "Robot eyes on." })],
  ["watch", /^(keep the clock on|always-? ?on (clock|display) on|turn on (the )?always-? ?on (clock|display))$/, () => ({ cmd: { aod: "always" }, say: "The clock stays on, dimmed. It uses a little more battery." })],
  ["watch", /^(always-? ?on (clock|display) off|turn off (the )?always-? ?on (clock|display))$/, () => ({ cmd: { aod: "never" }, say: "The screen will go fully dark." })],
  ["watch", /^always-? ?on (clock|display) (only )?when charging$/, () => ({ cmd: { aod: "charging" }, say: "The clock stays on only while I'm charging." })],
  ["steps", /^(how many steps( have i (taken|walked|done))?( today)?|(what('s| is) )?my step count( today)?|steps today)$/],
  ["remind", new RegExp(`^remind me (?:to|about) (.{2,120}?) in ${LENGTH}$`), (m) => ({ task: m[1], in_min: minutes(m[2], m[3]) })],
  ["remind", new RegExp(`^(?:remind me )?in ${LENGTH},? (?:remind me )?(?:to|about) (.{2,120})$`), (m) => ({ task: m[3], in_min: minutes(m[1], m[2]) })],
  ["remind", new RegExp(`^remind me (?:to|about) (.{2,120}?) ${CLOCK}$`), (m) => { return onDay(m[1], clock(m.slice(2))); }],
  ["remind", new RegExp(`^(?:remind me )?${CLOCK},? (?:remind me )?(?:to|about) (.{2,120})$`), (m) => { return onDay(m[7], clock(m.slice(1, 7))); }],
  ["time", /^(what('s| is) the time|what time is it)( now| right now)?$/],
  ["date", /^(what('s| is) (the date|today('s date)?)|what day is (it|today))( today)?$/],
  ["volume", /^(set (the )?)?volume (to )?(\d{1,3})( ?percent| ?%)?$/, (m) => ({ level: Number(m[4]) })],
  ["volume", /^(louder|volume up|turn (it )?up)$/, () => ({ step: 10 })],
  ["volume", /^(quieter|softer|volume down|turn (it )?down)$/, () => ({ step: -10 })],
  ["remember", /^remember (that )?(.{3,300})$/, (m) => ({ fact: m[2] })],
  ["card", /^(look ?up|find|show me) (the )?(magic |mtg )?card (.{2,80})$/, (m) => ({ name: m[4] })],
  // Free lookups (search.js). Pictures first, so "look up pictures of owls" isn't a plain search.
  ["images", /^(?:show me|find|search for|get me|look up|pull up)(?: some| a few)? (?:pictures?|images?|photos?) of (.{2,100})$/, (m) => ({ query: m[1] })],
  ["search", /^(?:search(?: the web| online| the internet)?(?: for)?|look up|google|tell me about|who (?:is|was)|find (?:out )?(?:about|info(?:rmation)? (?:on|about)))\s+(?!(?:my|our|your|me|it|this|that|him|her|them)\b)(.{2,120})$/, (m) => ({ query: m[1] })],
  ["card", /^card (.{2,80})$/, (m) => ({ name: m[1] })],
  ["usage", /^(how much (have you|did you) (cost|spend)|what('s| is) (my|your|the) (usage|cost|spend(ing)?))( so far)?( this month)?$/],  // The Table life counter. Names stay as said (lower case); the round device matches them to its seats.
  ["table", /^(everyone|everybody|all players) (loses?|lost|takes?|took|gains?|gained) (NUM)(?: life| damage| points?)?$/.source,
    (m) => ({ action: { a: "all", n: sign(m[2]) * num(m[3]) } })],
  ["table", /^(WHO) (?:took|takes?) (NUM)(?: damage)? from (my|WHO)(?:'s)? (commander|partner)$/.source,
    (m) => ({ action: { a: "cmd", p: who(m[1]), from: who(m[3]), partner: m[4] === "partner" ? 1 : 0, n: num(m[2]) } })],
  ["table", /^(WHO) (?:gets?|got|takes?|took) (NUM) poison(?: counters?)?$/.source, (m) => ({ action: { a: "poison", p: who(m[1]), n: num(m[2]) } })],
  ["table", /^(WHO) (gains?|gained|loses?|lost|takes?|took) (NUM)(?: life| damage| points?)?$/.source,
    (m) => ({ action: { a: "life", p: who(m[1]), n: sign(m[2]) * num(m[3]) } })],
  ["table", /^(?:(i'?m|i am)|(WHO) is|(WHO) (?:becomes?|became)) the monarch$/.source, (m) => ({ action: { a: "token", t: "monarch", p: m[1] ? "me" : who(m[2] || m[3]) } })],
  ["table", /^(WHO) (?:takes?|took|has|have|gets?|got) the initiative$/.source, (m) => ({ action: { a: "token", t: "initiative", p: who(m[1]) } })],
  ["table", /^(next turn|end (?:my |the )?turn|pass(?: the turn)?)$/, () => ({ action: { a: "turn" } })],
  ["table", /^undo(?: that| it| the last (?:one|change))?$/, () => ({ action: { a: "undo" } })],
  ["table", /^roll (?:a |an |one )?(?:d(4|6|8|10|12|20|100)|die|dice)(?: (plus|minus) (\d{1,2}))?$/,
    (m) => ({ action: { a: "roll", d: Number(m[1] || 6), mod: m[3] ? (m[2] === "minus" ? -1 : 1) * Number(m[3]) : 0 } })],
  ["table", /^(?:flip|toss) a coin$/, () => ({ action: { a: "coin" } })],
  ["table", /^(?:(?:pick|choose) a random player|who goes first)$/, () => ({ action: { a: "pick" } })],
  ["table", /^(?:it'?s |it is |make it |switch to )?(day|night)(?: ?time)?$/, (m) => ({ action: { a: "day", to: m[1] === "day" ? 1 : 2 } })],
  ["table", /^(WHO) (?:wins?|won)(?: the game)?$/.source, (m) => ({ action: { a: "end", winner: who(m[1]) } })],
  ["table", /^(?:end the game|game over)$/, () => ({ action: { a: "end" } })],
  ["table", /^start a (?:new )?(commander|standard|d&d|dnd|d and d) game(?: with (.{2,160}))?$/,
    (m) => ({ newgame: { mode: m[1].startsWith("d") ? "dnd" : m[1], names: m[2] || "" } })],
  ["tablelog", /^who won (?:the )?last game$/, () => ({ ask: "last" })],
  ["tablelog", /^how many games (?:has|have) (WHO) won$/.source, (m) => ({ ask: "wins", who: who(m[1]) })],
  ["tablelog", /^(?:what(?:'s| is)|how much) (my|WHO's) life(?: total)?$/.source, (m) => ({ ask: "life", who: m[1] === "my" ? "me" : m[1].replace(/'s$/, "") })],
];

const COMPILED = {};

// "Hey Morpheus, what time is it?" -> { rule: "time" }
export function matchRule(text) {
  const t = String(text || "").trim().replace(PREFIX, "").replace(/[\s.!?]+$/, "");
  const lower = t.toLowerCase();
  for (const [rule, re, args] of RULES) {
    const m = (typeof re === "string" ? (COMPILED[re] ??= new RegExp(re.replaceAll("WHO", WHO).replaceAll("NUM", NUM))) : re).exec(lower);
    if (!m) continue;
    if (rule === "remind" && !lower.includes("remind me")) continue;
    const got = args ? args(m) : {};
    if (!got) continue;
    // Keep the owner's own wording (and capitals) for a fact or card name.
    if (got.fact) got.fact = t.slice(t.length - got.fact.length);
    if (got.name) got.name = t.slice(t.length - got.name.length);
    if (got.query) got.query = t.slice(t.length - got.query.length);
    if (got.task) got.task = t.substr(lower.indexOf(got.task), got.task.length);
    return { rule, ...got };
  }
  return null;
}

// When a reminder is due: { start } for Google Calendar and { say } for the owner. null if it's too soon or too far off.
export function dueAt({ in_min, at, tomorrow }, timeZone, now = new Date()) {
  if (in_min !== undefined) {
    if (in_min < 1 || in_min > 1440) return null;
    const when = new Date(now.getTime() + in_min * 60_000);
    return { start: { dateTime: when.toISOString() }, end: { dateTime: new Date(when.getTime() + 300_000).toISOString() }, say: `at ${sayTime(when, timeZone)}` };
  }
  // Google works out the time zone, clock changes included, so this only needs the owner's own date and time.
  const [today, time] = new Intl.DateTimeFormat("sv-SE", { timeZone, dateStyle: "short", timeStyle: "short" }).format(now).split(" ");
  const next = tomorrow || at <= time;  // that time has passed today
  const local = Date.parse(`${today}T${at}:00Z`) + (next ? 86400_000 : 0);
  const stamp = (ms) => ({ dateTime: new Date(ms).toISOString().slice(0, 19), timeZone });
  return { start: stamp(local), end: stamp(local + 300_000), say: `${next ? "tomorrow" : "today"} at ${sayTime(new Date(local), "UTC")}` };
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
