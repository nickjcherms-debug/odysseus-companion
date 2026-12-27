"use strict";
// The chat page. Uses $, el, toast and api from app.js, studioCard from studio.js, and markdown.js and preview.js.
const ct = { id: null, messages: [], live: {}, models: [], chats: [], opening: 0, ends: {}, starting: false, stick: true, drawing: false };
const STARTERS = [["Web page", "Make a web page for "], ["Image or logo", "Design a logo as an SVG for "],
  ["3D model", "Make a 3D scene I can turn around, showing "], ["Game or engine", "Make a small browser game where "]];
const VERBS = { read: ["Read", "file"], write: ["Wrote", "file"], edit: ["Edited", "file"], bash: ["Ran", "command"], python: ["Ran", "script"],
  web_search: ["Searched the web", ""], web_fetch: ["Read", "web page"], studio_run: ["Ran", "Studio command"] };

const keep = {  // small choices that outlive a restart; storage can be unavailable
  get: (k, d) => { try { return JSON.parse(localStorage.getItem(k)) ?? d; } catch (e) { return d; } },
  set: (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) { /* default next time */ } },
};

// ---- chat or settings -------------------------------------------------------------------------
function showSettings(page) {
  $("chat-app").hidden = true;
  $("settings-app").hidden = false;
  document.querySelector(`.nav[data-page="${page}"]`).click();
}
function showChat() {
  $("settings-app").hidden = true;
  $("chat-app").hidden = false;
  $("ct-input").focus();
  loadChats();
  loadModels();
}

// ---- the list of chats ----------------------------------------------------------------------------
async function loadChats() {
  const r = await api.chat_list();
  if (!r.ok) return ct.starting || ctProblem(r.error);
  if (ct.starting || !$("ct-start").hidden || !$("ct-link").hidden) ctProblem("");  // solved; other messages stay
  ct.starting = false;
  ct.chats = r.data;
  drawChats(ct.chats);
}
function drawChats(list) {
  $("ct-chats").replaceChildren(...list.map((c) => {
    const li = el("li"), b = el("button", "ct-chat", c.name);
    b.type = "button";
    if (c.snippet) b.append(el("span", "ct-snippet", c.snippet));
    if (c.id === ct.id) b.setAttribute("aria-current", "page");
    if (ct.live[c.id] && c.id !== ct.id) b.append(el("span", "ct-snippet", "Answering…"));
    b.onclick = () => { openChat(c.id); sideOpen(false); };
    const more = el("button", "ct-icon", "⋯"), menu = el("div", "ct-chat-menu");
    more.type = "button";
    more.setAttribute("aria-label", "Options for " + c.name);
    more.setAttribute("aria-expanded", "false");
    more.onclick = () => { menu.hidden = !menu.hidden; more.setAttribute("aria-expanded", !menu.hidden); };
    menu.hidden = true;
    menu.append(...[["Rename", renameChat], ["Delete", deleteChat]].map(([text, fn]) => {
      const a = el("button", "btn quiet", text);
      a.type = "button";
      a.setAttribute("aria-label", `${text} ${c.name}`);
      a.onclick = () => fn(c.id, c.name);
      return a;
    }));
    li.append(b, more, menu);
    return li;
  }));
  $("ct-none").hidden = !!list.length;
  $("ct-delete-all").hidden = !ct.chats.length;
}
function renameChat(id, name) {
  ct.renaming = id;
  $("rn-name").value = name;
  $("rename").showModal();
  $("rn-name").select();
}
async function deleteChat(id, name) {
  if (!confirm(`Delete "${name}"? This can't be undone.`)) return;
  const r = await api.chat_delete(id);
  if (!r.ok) return ctProblem(r.error);
  if (id === ct.id) newChat();
  else $("ct-new").focus();
  await loadChats();
  search();  // the list may be showing search results
}
async function deleteAllChats() {
  const n = ct.chats.length;
  if (!confirm(`Delete ${n === 1 ? "your 1 chat" : `all ${n} chats`}? They go from Odysseus too, and this can't be undone.`)) return;
  const b = $("ct-delete-all");
  b.disabled = true;
  b.textContent = "Deleting…";
  const r = await api.chat_delete_all();
  b.disabled = false;
  b.textContent = "Delete all";
  $("ct-search").value = "";
  newChat();
  await loadChats();
  if (!r.ok) ctProblem(r.error);
  else if (r.data.left) ctProblem(`${r.data.left} not deleted. ${r.data.why}`);
}
let searching = 0;
async function search() {
  const q = $("ct-search").value.trim(), n = ++searching;
  if (!q) return drawChats(ct.chats);
  const r = await api.chat_search(q);
  if (n === searching && r.ok) drawChats(r.data);
}
function sideOpen(open) {
  document.body.classList.toggle("side-open", open);
  $("ct-menu").setAttribute("aria-expanded", open);
}

// ---- models ---------------------------------------------------------------------------------------------
async function loadModels() {
  const r = await api.chat_models();
  if (!r.ok) return;
  ct.models = r.data;
  const groups = [["This PC, free", true], ["Other services, may cost money", false]].map(([label, local]) => {
    const g = el("optgroup");
    g.label = label;
    ct.models.forEach((m, i) => {
      if (m.local !== local) return;
      const o = el("option", "", local ? m.model : `${m.model} (${m.endpoint})`);
      o.value = i;
      g.append(o);
    });
    return g;
  }).filter((g) => g.children.length);
  $("ct-model").replaceChildren(...groups);
  pickModel(keep.get("chatModel", null));
  if (!ct.models.length) ctProblem("Odysseus has no model yet. Add one in Odysseus, under Settings, then Add Models.");
}
function pickModel(want) {
  const i = want ? ct.models.findIndex((m) => m.model === want.model && m.endpoint_id === want.endpoint_id) : -1;
  $("ct-model").value = i >= 0 ? i : ct.models.length ? 0 : "";
  drawCost();
}
function drawCost() {
  const m = ct.models[$("ct-model").value];
  $("ct-cost").hidden = !m || m.local || pc.mode !== "chat";
}

// ---- opening a chat ----------------------------------------------------------------------------------
function newChat(text = "") {
  ct.opening++;
  Object.assign(ct, { id: null, messages: [], stick: true });
  $("ct-title").textContent = "";
  $("ct-input").value = text;
  drawAll();
  $("ct-input").focus();
}
async function openChat(id) {
  const n = ++ct.opening, ends = ct.ends[id];
  const r = await api.chat_open(id);
  if (n !== ct.opening) return;  // another chat was opened meanwhile
  if (ct.ends[id] !== ends) return openChat(id);  // it finished meanwhile, so this is already old
  if (!r.ok) return ctProblem(r.error);
  ctProblem("");
  if (id !== ct.id) ct.stick = true;
  ct.id = id;
  ct.messages = r.data.messages;
  const live = ct.live[id];
  if (!r.data.live) delete ct.live[id];
  else if (!live || live.seq <= r.data.live.seq) ct.live[id] = { ...r.data.live };
  $("ct-title").textContent = r.data.name;
  if (r.data.model) pickModel(r.data);
  drawAll();
}

// ---- drawing ----------------------------------------------------------------------------------------------
function drawAll() {
  $("ct-hello").hidden = !!(ct.id || ct.messages.length);
  $("chat-app").classList.toggle("fresh", !$("ct-hello").hidden);
  $("ct-actions").hidden = !ct.id;
  const live = ct.live[ct.id];
  $("ct-log").replaceChildren(...ct.messages.map(messageNode));
  if (live) $("ct-log").append((live.node = messageNode({ role: "assistant", text: live.text, steps: live.steps, ask: live.ask, running: true })));
  drawState();
  pvSync(ct.id || "", ct.messages);
  drawChats($("ct-search").value.trim() ? [...ct.chats].filter((c) => c.name.toLowerCase().includes($("ct-search").value.trim().toLowerCase())) : ct.chats);
  follow();
}
function drawState() {
  const busy = !!ct.live[ct.id];
  $("ct-send").hidden = busy && pc.mode === "chat";
  $("ct-stop").hidden = !busy;
  $("ct-log").setAttribute("aria-busy", busy);
}
function messageNode(m) {
  const box = el("article", "msg " + m.role);
  box.setAttribute("aria-label", m.role === "user" ? "You" : "Morpheus");
  if (m.role === "user") { box.append(el("p", "", m.text)); return box; }
  const steps = el("div", "steps-box"), text = el("div", "md"), ask = el("div", "ask-box");
  box.append(steps, text, ask);
  drawMessage(box, m);
  return box;
}
function drawMessage(box, m) {
  const [steps, text, ask] = box.children;
  const key = JSON.stringify(m.steps);
  if (box._steps !== key) { box._steps = key; drawSteps(steps, m.steps); }
  mdUpdate(text, m.text);
  const askKey = JSON.stringify(m.ask);
  if (box._ask !== askKey) { box._ask = askKey; ask.replaceChildren(...(m.ask ? [askCard(m.ask)] : [])); }
  box.classList.toggle("thinking", !!m.running && !m.text && !m.steps.some((s) => s.state === "running"));
}

function stepLine(steps) {
  const groups = new Map();
  for (const s of steps) {
    const name = s.name.replace(/^mcp__[^_]+__/, "").replace(/_file$/, "");
    const key = Object.keys(VERBS).find((v) => name === v) || name;
    groups.set(key, (groups.get(key) || 0) + 1);
  }
  const parts = [...groups].map(([k, n]) => {
    const v = VERBS[k];
    if (!v) return `used ${k.replace(/_/g, " ")}${n > 1 ? ` ${n} times` : ""}`;
    return v[1] ? `${v[0].toLowerCase()} ${n} ${v[1]}${n > 1 ? "s" : ""}` : v[0].toLowerCase();
  });
  const line = parts.join(", ");
  return line.charAt(0).toUpperCase() + line.slice(1);
}
function drawSteps(box, steps) {
  if (!steps.length) return box.replaceChildren();
  const d = box.querySelector("details") || el("details", "steps-fold");
  const now = steps.find((s) => s.state === "running"), bad = steps.filter((s) => s.state === "failed").length;
  const line = now ? `Working: ${now.name.replace(/^mcp__[^_]+__/, "").replace(/_/g, " ")}…` : stepLine(steps) + (bad ? `. ${bad} didn't work` : "");
  d.replaceChildren(el("summary", "", line), ...steps.map((s) => {
    const row = el("div", "step " + s.state);
    const state = { running: "Running", done: "Done", failed: "Didn't work", waiting: "Waiting for you" }[s.state];
    row.append(el("p", "", `${s.name.replace(/^mcp__[^_]+__/, "").replace(/_/g, " ")}: ${state}`));
    if (s.summary) row.append(el("code", "", s.summary));
    if (s.output) { const pre = el("pre", "", s.output); pre.tabIndex = 0; row.append(pre); }
    return row;
  }));
  if (!d.parentNode) box.append(d);
}

// Odysseus's own questions, with its own words and choices.
function askCard(ask) {
  const card = el("section", "ask"), chat = ct.id;
  const h = el("h2", "", ask.question || "Odysseus has a question");
  card.append(h);
  if (ask.description) card.append(el("p", "", ask.description));
  if (ask.action) {
    card.append(el("p", "muted", "Tool: " + String(ask.action.tool || "").replace(/^mcp__[^_]+__/, "").replace(/_/g, " ")));
    if (ask.action.content) { const pre = el("pre", "", ask.action.content); pre.tabIndex = 0; card.append(pre); }
  }
  const row = el("div", "row");
  (ask.options || []).forEach((o, i) => {
    const deny = o.value === "deny";
    const b = el("button", "btn" + (i === 0 && !deny ? " primary" : ""), o.label || o.value || String(o));
    b.type = "button";
    if (o.description) b.title = o.description;
    b.onclick = async () => {
      row.querySelectorAll("button").forEach((x) => (x.disabled = true));
      if (!ask.approval_id) return send(o.label || String(o));
      const r = await api.chat_answer(chat, ask.approval_id, o.value);
      if (r.ok) return chat === ct.id && openChat(chat);
      row.querySelectorAll("button").forEach((x) => (x.disabled = false));
      card.querySelector(".ask-problem")?.remove();
      const p = el("p", "ask-problem", r.error);
      p.setAttribute("role", "alert");
      card.append(p);
    };
    row.append(b);
  });
  card.append(row);
  return card;
}

// Studio's cards that wait for the owner, at the end of whichever chat is open.
window.chatStudio = (jobs, named) => {
  drawNamed(named || []);
  const box = $("ct-studio"), key = JSON.stringify(jobs);
  if (box._key === key) return;
  box._key = key;
  const typed = Object.fromEntries([...box.querySelectorAll("textarea")].map((t) => [t.dataset.job, t.value]));
  box.replaceChildren(...jobs.map((j) => studioCard({ ...j, edit: typed[j.id] ?? j.edit }, "chat-job-")));
  follow();
};

// ---- following the answer ----------------------------------------------------------------------------------
function follow() {
  if (ct.stick) $("ct-scroll").scrollTop = $("ct-scroll").scrollHeight;
  $("ct-latest").hidden = ct.stick;
}
window.chatEvent = (e) => {
  let live = ct.live[e.chat];
  if (e.kind === "done") {
    delete ct.live[e.chat];
    ct.ends[e.chat] = (ct.ends[e.chat] || 0) + 1;
    if (e.chat === ct.id) finished(e, live);
    else drawChats(ct.chats);
    return;
  }
  if (!live) live = ct.live[e.chat] = { text: "", steps: [], ask: null, seq: 0 };
  if (e.seq <= live.seq) return;  // already in what chat_open gave
  live.seq = e.seq;
  if (e.kind === "reset") Object.assign(live, { text: "", steps: [], ask: null });
  else if (e.kind === "text") live.text += e.text;
  else if (e.kind === "replace") live.text = e.text;
  else if (e.kind === "ask") live.ask = e.ask;
  else if (e.kind === "step") {
    const i = live.steps.findIndex((s) => s.id === e.step.id && s.state === "running");
    if (i >= 0) live.steps[i] = e.step; else live.steps.push(e.step);
  }
  if (e.chat === ct.id && !ct.drawing) {
    ct.drawing = true;
    requestAnimationFrame(() => {
      ct.drawing = false;
      const now = ct.live[ct.id];
      if (!now) return;
      if (!now.node || !now.node.isConnected) $("ct-log").append((now.node = messageNode({ role: "assistant", ...now, running: true })));
      else drawMessage(now.node, { ...now, running: true });
      drawState();
      const done = codeBlocks(now.text).filter((b) => b.closed).length;
      if (done !== now.previews) { now.previews = done; pvSync(ct.id, [...ct.messages, { role: "assistant", text: now.text }]); }
      follow();
    });
  }
};
async function finished(e, live) {
  const n = ct.opening;
  const r = await api.chat_open(e.chat);  // what Odysseus saved is the truth
  if (n !== ct.opening || e.chat !== ct.id) return;
  if (r.ok) ct.messages = r.data.messages;
  if (live && (!r.ok || (e.error && ct.messages.at(-1)?.role === "user" && (live.text || live.steps.length)))) ct.messages.push({ role: "assistant", text: live.text, steps: live.steps, ask: live.ask });
  drawAll();
  ctProblem(e.error);
  const last = ct.messages.at(-1);
  $("ct-said").textContent = last && last.role === "assistant" ? (last.ask ? "Morpheus needs your answer. " : "Morpheus answered. ") + last.text.slice(0, 1500) : "";
  loadChats();
}

function ctProblem(text) {
  $("ct-problem").hidden = !text;
  $("ct-problem-text").textContent = text || "";
  $("ct-link").hidden = !/^Link Odysseus/.test(text || "");
  $("ct-start").hidden = !/isn't (running|answering)/.test(text || "");
  $("ct-signin").hidden = !/^Sign in to Odysseus/.test(text || "");
}

// ---- sending ---------------------------------------------------------------------------------------------------
async function send(said) {
  const box = $("ct-input"), text = (said ?? box.value).trim(), m = ct.models[$("ct-model").value];
  if (pc.mode !== "chat" && said === undefined) return picSend();
  if (!text || ct.live[ct.id] || ct.sending) return;
  if (!m) return ctProblem("Pick a model first. If there are none, add one in Odysseus.");
  ct.sending = true;
  const from = ct.opening, id = ct.id, mine = { role: "user", text, steps: [] };
  ct.messages.push(mine);
  if (said === undefined) { box.value = ""; grow(); }
  ct.stick = true;
  ctProblem("");
  drawAll();
  $("ct-hello").hidden = true;
  $("chat-app").classList.remove("fresh");
  $("ct-waiting").hidden = false;
  const r = await api.chat_send(id, text, m.endpoint_id, m.model, $("ct-tools").checked);
  $("ct-waiting").hidden = true;
  ct.sending = false;
  const here = from === ct.opening;
  const made = r.ok ? r.data.id : r.chat;
  if (here && made && !id) { ct.id = made; $("ct-title").textContent = text.split(/\s+/).join(" ").slice(0, 60); $("ct-actions").hidden = false; pv.chat = made; }
  if (!r.ok) {
    if (here) {
      ct.messages = ct.messages.filter((x) => x !== mine);
      drawAll();
    }
    if (said === undefined) { box.value = text + (box.value ? "\n" + box.value : ""); grow(); }  // never lose what was typed
    return ctProblem(r.error);
  }
  if (!id) loadChats();
  // The answer may have started, or even finished, before chat_send returned.
  if (here && !ct.live[made]) openChat(made);
  else if (here) drawAll();
}
function drawNamed(tools) {
  const s = $("ct-named");
  if (tools) {
    const key = JSON.stringify(tools);
    if (s.dataset.key !== key) {
      s.dataset.key = key;
      s.replaceChildren(new Option("Do something in Studio…", ""), ...tools.map((t) => new Option(t.label, t.name)));
    }
  }
  s.hidden = pc.mode !== "chat" || !$("ct-tools").checked || s.options.length < 2;
}
function grow() {
  const t = $("ct-input");
  t.style.height = "auto";
  t.style.height = Math.min(t.scrollHeight, 260) + "px";
}

// ---- wiring ---------------------------------------------------------------------------------------------------------
function chatWire() {
  $("ct-new").onclick = () => { newChat(); sideOpen(false); };
  $("ct-search").oninput = () => { clearTimeout(search.t); search.t = setTimeout(search, 250); };
  $("ct-skills").onclick = () => showSettings("studio");
  $("ct-more").onclick = () => call("open_chat");
  $("ct-settings").onclick = () => showSettings("overview");
  $("back-to-chat").onclick = showChat;
  $("ct-menu").onclick = () => sideOpen(!document.body.classList.contains("side-open"));
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") sideOpen(false); });
  $("ct-starters").replaceChildren(...STARTERS.map(([label, text]) => {
    const b = el("button", "starter", label);
    b.type = "button";
    b.onclick = () => { const t = $("ct-input"); t.value = text; grow(); t.focus(); t.setSelectionRange(text.length, text.length); };
    return b;
  }));
  const repo = el("button", "starter", "Turn a GitHub repo into a skill");
  repo.type = "button";
  repo.onclick = () => { showSettings("studio"); $("studio-url").focus(); };
  $("ct-starters").append(repo);

  $("ct-form").onsubmit = (e) => { e.preventDefault(); send(); };
  $("ct-input").oninput = grow;
  $("ct-input").onkeydown = (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); } };
  $("ct-stop").onclick = async () => { const r = await api.chat_stop(ct.id); if (!r.ok) ctProblem(r.error); };
  $("ct-model").onchange = () => { keep.set("chatModel", ct.models[$("ct-model").value]); drawCost(); };
  $("ct-tools").checked = keep.get("chatTools", true);
  $("ct-tools").onchange = () => { keep.set("chatTools", $("ct-tools").checked); drawNamed(); };
  $("ct-named").onchange = () => {  // written where the owner can see and change it; nothing is added on sending
    const t = $("ct-input"), name = $("ct-named").value;
    $("ct-named").value = "";
    if (!t.value.includes(name)) t.value = `${t.value.trimEnd()}${t.value.trim() ? "\n" : ""}Use ${name} to `;
    grow(); t.focus(); t.setSelectionRange(t.value.length, t.value.length);
  };
  $("ct-link").onclick = async () => { const r = await odieCall("odie_link_odysseus"); if (r && r.ok) showChat(); };
  $("ct-signin").onclick = () => call("open_chat");
  $("ct-start").onclick = async () => { ct.starting = true; ctProblem("Starting Odysseus. This can take a minute…"); await call("start"); };

  $("ct-scroll").onscroll = () => {
    const s = $("ct-scroll");
    ct.stick = s.scrollHeight - s.scrollTop - s.clientHeight < 60;
    $("ct-latest").hidden = ct.stick;
  };
  $("ct-latest").onclick = () => { ct.stick = true; follow(); };
  $("ct-rename").onclick = () => renameChat(ct.id, $("ct-title").textContent);
  $("ct-delete-all").onclick = deleteAllChats;
  $("rn-cancel").onclick = () => $("rename").close();
  $("rn-form").onsubmit = async (e) => {
    e.preventDefault();
    const name = $("rn-name").value.trim(), r = name ? await api.chat_rename(ct.renaming, name) : { ok: true };
    $("rename").close();
    if (!r.ok) return ctProblem(r.error);
    if (name && ct.renaming === ct.id) $("ct-title").textContent = name;
    await loadChats();
    search();
  };
  $("ct-delete").onclick = () => deleteChat(ct.id, $("ct-title").textContent);
  $("st-start-on").value = keep.get("startOn", "chat");
  $("st-start-on").onchange = () => keep.set("startOn", $("st-start-on").value);
  pvWire();
  if (keep.get("startOn", "chat") === "overview") showSettings("overview");
  else { newChat(); showChat(); }
  // Odysseus may still be starting: try again until the list loads.
  setInterval(() => { if (!$("chat-app").hidden && (ct.starting || !$("ct-start").hidden) && last && last.server.running) { loadChats(); loadModels(); } }, 2000);
}
window.addEventListener("pywebviewready", chatWire);
