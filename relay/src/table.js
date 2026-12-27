// The Table life counter: the round device owns the game; this checks what reaches it and serves the players' page.

const P = (p) => (Number.isInteger(p) && p >= 0 && p < 6) || (typeof p === "string" && p.length >= 1 && p.length <= 24);
const INT = (lo, hi) => (x) => Number.isInteger(x) && x >= lo && x <= hi;
const N = INT(-999, 999);
const SHAPES = {
  life: { p: P, n: N }, hp: { p: P, n: N }, all: { n: N }, poison: { p: P, n: INT(-99, 99) },
  cmd: { p: P, from: P, partner: INT(0, 1), n: N }, token: { t: (t) => t === "monarch" || t === "initiative", p: P },
  day: { to: INT(1, 2) }, turn: {}, timer: { s: INT(0, 600) }, cmdlife: { on: (x) => typeof x === "boolean" }, undo: {},
  roll: { d: (d) => [4, 6, 8, 10, 12, 20, 100].includes(d), mod: INT(-99, 99) }, coin: {}, pick: {}, end: { winner: P },
  temp: { p: P, n: N }, slot: { p: P, lvl: INT(1, 9), n: N }, res: { p: P, i: INT(0, 3), n: N },
};
const REQUIRED = { life: ["p", "n"], hp: ["p", "n"], all: ["n"], poison: ["p", "n"], cmd: ["p", "from", "n"], token: ["t", "p"],
  timer: ["s"], cmdlife: ["on"], roll: ["d"], temp: ["p", "n"], slot: ["p", "lvl", "n"], res: ["p", "i", "n"] };

const NAME = (s) => typeof s === "string" && s.trim().length >= 1 && s.length <= 24 && !/[<>"&\u0000-\u001f]/.test(s);
const COLOR = (c) => typeof c === "string" && /^#[0-9a-fA-F]{6}$/.test(c);

function cleanPlayer(o, dnd) {
  if (!o || typeof o !== "object" || (o.name !== undefined && !NAME(o.name)) || (o.color !== undefined && !COLOR(o.color))) return null;
  const out = {};
  if (o.name) out.name = o.name.trim();
  if (o.color) out.color = o.color;
  if (o.me === true) out.me = true;
  if (typeof o.commander === "string" && o.commander.length <= 32) out.commander = o.commander;
  if (dnd) {
    if (INT(1, 999)(o.hp)) out.hp = o.hp;
    if (Array.isArray(o.slots) && o.slots.length <= 9 && o.slots.every(INT(0, 9))) out.slots = o.slots;
    if (Array.isArray(o.res) && o.res.length <= 4 && o.res.every((r) => NAME(r?.name) && r.name.length <= 16 && INT(1, 99)(r.max))) out.res = o.res.map(({ name, max }) => ({ name, max }));
  }
  return out;
}

// A game action as the device understands it, or null. Only the known keys are passed on.
export function cleanAction(a) {
  if (!a || typeof a !== "object") return null;
  if (a.a === "new") {
    const mode = a.mode ?? "commander";
    if (!["commander", "standard", "dnd"].includes(mode) || !Array.isArray(a.players) || a.players.length < 1 || a.players.length > 6) return null;
    const players = a.players.map((p) => cleanPlayer(p, mode === "dnd"));
    return players.includes(null) ? null : { a: "new", mode, players };
  }
  const shape = SHAPES[a.a];
  if (!shape) return null;
  const out = { a: a.a };
  for (const [k, ok] of Object.entries(shape)) {
    if (a[k] === undefined) continue;
    if (!ok(a[k])) return null;
    out[k] = a[k];
  }
  return (REQUIRED[a.a] || []).every((k) => out[k] !== undefined) ? out : null;
}

export function cleanPlaygroup(list) {
  if (!Array.isArray(list) || list.length > 12) return null;
  const out = [];
  for (const p of list) {
    if (!NAME(p?.name) || !COLOR(p?.color)) return null;
    out.push({ me: p.me === true && !out.some((q) => q.me), name: p.name.trim(), color: p.color });
  }
  return out;
}

// What the device sends, kept only if it looks like a game.
export function looksLikeGame(s) {
  return s && typeof s === "object" && /^[0-9a-f]{8}$/.test(s.id) && Number.isInteger(s.v) && s.v >= 0
    && Array.isArray(s.players) && s.players.length >= 1 && s.players.length <= 6 && s.players.every((p) => typeof p?.name === "string");
}

// The players' page sees names and numbers only.
export function publicState(s, seat) {
  const num = (x) => (Number.isFinite(x) ? x : 0);
  return {
    seat, mode: s.mode, turn: num(s.turn), round: num(s.round), monarch: num(s.monarch), initiative: num(s.initiative), day: num(s.day), over: !!s.over, v: s.v,
    players: s.players.map((p) => ({ name: String(p.name).slice(0, 24), color: COLOR(p.color) ? p.color : "#ff4fa3", life: num(p.life), poison: num(p.poison),
      hp: num(p.hp), max: num(p.max), temp: num(p.temp), out: !!p.out, cmd: Array.isArray(p.cmd) ? p.cmd.map((c) => [num(c?.[0]), num(c?.[1])]) : [] })),
  };
}

export const PAGE = `<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Morph table</title><style>
body{margin:0;background:#0b0a0f;color:#f3e9f0;font:16px system-ui,sans-serif}main{max-width:520px;margin:auto;padding:16px}
h1{font-size:18px;color:#ff4fa3;margin:0 0 12px}.p{display:flex;align-items:center;gap:12px;padding:12px;margin:8px 0;border-radius:14px;background:#17141d;border-left:6px solid}
.p.me{outline:2px solid #ff4fa3}.p.out{opacity:.45}.n{font-size:34px;font-weight:700;min-width:64px;text-align:right}.who{flex:1}.sub{font-size:13px;color:#b9a9b5}
.ctl{display:none;margin-top:16px}.ctl.on{display:block}button{background:#2a2230;color:#f3e9f0;border:0;border-radius:12px;font-size:20px;padding:14px 0;margin:4px;width:22%}
.row{display:flex;flex-wrap:wrap;justify-content:center}.lbl{text-align:center;color:#b9a9b5;margin-top:10px}#msg{text-align:center;color:#ff4fa3;min-height:20px}
</style></head><body><main><h1 id="t">Morph table</h1><div id="list"></div><div class="ctl" id="ctl">
<div class="lbl">Your life</div><div class="row"><button data-a="life" data-n="-5">−5</button><button data-a="life" data-n="-1">−1</button><button data-a="life" data-n="1">+1</button><button data-a="life" data-n="5">+5</button></div>
<div class="lbl">Poison</div><div class="row"><button data-a="poison" data-n="-1">−1</button><button data-a="poison" data-n="1">+1</button></div>
<div class="lbl">Commander damage you took</div><div id="cmd"></div></div><div id="msg"></div></main><script>
const code=location.pathname.split("/")[2];let seat=-1,busy=false;
function el(tag,cls,text){const e=document.createElement(tag);if(cls)e.className=cls;if(text!==undefined)e.textContent=text;return e}
async function send(body){if(busy)return;busy=true;const r=await fetch("/t/"+code+"/do",{method:"POST",body:JSON.stringify(body)}).catch(()=>null);
document.getElementById("msg").textContent=!r?"No connection":r.ok?"Sent":r.status==429?"One moment…":"Not allowed";setTimeout(()=>{busy=false},1000)}
document.querySelectorAll("#ctl .row button").forEach(b=>b.onclick=()=>send({a:b.dataset.a,n:Number(b.dataset.n)}));
async function load(){const r=await fetch("/t/"+code+"/state").catch(()=>null);if(!r)return;if(r.status==404){document.getElementById("t").textContent="This game has ended";document.getElementById("list").replaceChildren();document.getElementById("ctl").className="ctl";return}
const s=await r.json();seat=s.seat;const dnd=s.mode=="dnd",list=document.getElementById("list");list.replaceChildren();
document.getElementById("t").textContent=s.over?"Game over":(dnd?"D&D party":"Round "+s.round);
s.players.forEach((p,i)=>{const row=el("div","p"+(i==seat?" me":"")+(p.out?" out":""));row.style.borderColor=p.color;const who=el("div","who");who.append(el("div","",p.name+(i==s.turn&&!dnd?" ▸":"")));
const bits=[];if(p.poison)bits.push(p.poison+" poison");if(i==s.monarch)bits.push("Monarch");if(i==s.initiative)bits.push("Initiative");if(dnd&&p.temp)bits.push(p.temp+" temp");
who.append(el("div","sub",bits.join(" · ")));row.append(who,el("div","n",String(dnd?p.hp:p.life)));list.append(row)});
const ctl=document.getElementById("ctl");ctl.className="ctl"+(seat>=0&&!s.over&&!dnd?" on":"");const cmd=document.getElementById("cmd");cmd.replaceChildren();
if(seat>=0)s.players.forEach((p,i)=>{if(i==seat)return;const row=el("div","row");row.append(el("div","lbl",p.name+": "+((s.players[seat].cmd[i]||[0])[0])));
const m=el("button","","−1"),pl=el("button","","+1");m.onclick=()=>send({a:"cmd",from:i,partner:0,n:-1});pl.onclick=()=>send({a:"cmd",from:i,partner:0,n:1});row.append(m,pl);cmd.append(row)})}
load();setInterval(load,3000);
</script></body></html>`;
