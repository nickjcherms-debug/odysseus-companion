"use strict";
// Morpheus pages: account, settings, tools, usage and the round device. Uses $, el, toast and api from app.js.
const VOICES = ["luna", "asteria", "athena", "hera", "stella", "orion", "arcas", "perseus", "angus", "orpheus", "helios", "zeus"];
let odie = { status: null, loaded: false, data: null, toolId: "" };

async function odieCall(name, ...args) {
  const r = await api[name](...args);
  if (r && r.ok === false) toast(r.error || "That didn't work.");
  else if (r && r.message) toast(r.message);
  return r;
}

async function odieRefresh() {
  if (!api) return;
  let s;
  try { s = await api.odie_status(); } catch (e) { return; }
  odie.status = s;
  renderChecklist();
  if (document.activeElement !== $("od-url") && !$("od-url").value) $("od-url").value = s.url;
  $("od-account").textContent = s.signed_in ? `Signed in as ${s.email}.`
    : s.signing_in ? "Finish signing in in your browser…" : "Not signed in.";
  $("od-signin").hidden = s.signed_in;
  $("od-signin").disabled = s.signing_in;
  $("od-signout").hidden = !s.signed_in;
  $("od-signedin").hidden = !s.signed_in;
  $("od-bridge").textContent = {
    connected: "This PC is connected and ready to answer as Odysseus.",
    connecting: "Connecting this PC to Morpheus…", waiting: "Reconnecting this PC to Morpheus…",
    off: "This PC isn't connected to Morpheus.",
  }[s.bridge] || "";
  $("ai-local").textContent = !s.signed_in ? "Sign in on the Morpheus page first, so the phone and round device can reach this PC."
    : s.bridge !== "connected" ? "This PC isn't connected to Morpheus right now, so phones use Claude through Cloudflare."
    : s.has_odysseus_token ? "Odysseus on this PC answers first, free." : "Odysseus isn't linked yet, so Auto skips it and goes straight to the paid AIs.";
  $("ai-link-ody").hidden = !s.signed_in || s.has_odysseus_token;
  $("ai-ody-pick").hidden = !s.has_odysseus_token;
  if (s.odysseus_model) $("ai-local").textContent += ` Right now: ${s.odysseus_model}.`;
  const d = s.device;
  $("dv-status").textContent = d.busy ? d.busy + "… " + d.message : d.message;
  $("dv-flash").disabled = $("dv-setup").disabled = !!d.busy;
  if (s.signed_in && !odie.loaded) odieLoad();
  if (!s.signed_in) odie.loaded = false;
}

async function odieLoad() {
  odie.loaded = true;
  const r = await api.odie_load();
  if (!r || !r.ok) { odie.loaded = false; return; }
  odie.data = r;
  const st = r.settings;
  document.querySelectorAll('input[name="od-brain"]').forEach((i) => (i.checked = i.value === st.brain));
  $("od-model").value = st.model;
  $("od-personality").value = st.personality;
  $("od-voice").replaceChildren(...VOICES.map((v) => { const o = el("option", "", v[0].toUpperCase() + v.slice(1)); o.value = v; return o; }));
  $("od-voice").value = st.voice;
  $("od-volume").value = st.volume;
  $("od-volume-val").textContent = st.volume;
  $("od-color").value = st.face_color;
  $("od-cap").value = st.monthly_cap_usd;
  $("od-tz").value = st.timezone;
  $("od-mem-auto").checked = st.memory_auto;
  $("od-report").checked = st.daily_report;
  $("od-report-status").textContent = !st.report ? "Sent from your Gmail to yourself, around 7 AM." : st.report.ok
    ? `Last sent ${new Date(st.report.at).toLocaleString()}.` : st.report.error;
  $("rt-in").value = st.rates.claude_in_per_mtok;
  $("rt-out").value = st.rates.claude_out_per_mtok;
  $("rt-stt").value = st.rates.stt_per_minute;
  $("rt-tts").value = st.rates.tts_per_1k_chars;
  renderDevices(r.devices);
  renderChecklist();
  renderTools(r.tools);
  renderUsage(r.usage);
  renderSpeed(r.speed);
  loadMemory();
}

async function loadMemory() {
  const r = await api.odie_memory();
  if (!r || !r.ok) return;
  const { items, drive } = r.data;
  $("od-mem-drive").textContent = drive.error ? `Google Drive: ${drive.error}`
    : drive.last_sync ? `Mirrored to "Odie Memory" in your Google Drive (last synced ${new Date(drive.last_sync).toLocaleString()}). Edit or delete lines there and Morpheus picks them up.`
    : 'Mirrored to the "Odie Memory" folder in your Google Drive after the first sync.';
  const ul = $("od-memory");
  ul.replaceChildren(...items.slice().reverse().map((m) => listItem(m.text,
    `${m.kind === "fact" ? "Fact" : "Conversation summary"} · ${day(m.created)}`,
    [["Forget", "danger", async () => { if ((await odieCall("odie_forget", m.id)).ok) loadMemory(); }]])));
  if (!items.length) ul.append(el("li", "muted", "Nothing remembered yet."));
  const replaced = r.data.replaced || [];
  $("od-replaced").hidden = !replaced.length;
  $("od-replaced-list").replaceChildren(...replaced.slice().reverse().map((m) => listItem(m.text, `Replaced ${day(m.at)} by: ${m.by}`, [])));
}

function listItem(title, sub, buttons) {
  const li = el("li");
  const left = el("div");
  left.append(el("div", "", title));
  if (sub) left.append(el("div", "muted small", sub));
  const right = el("div", "row");
  buttons.forEach(([label, cls, fn]) => { const b = el("button", "btn " + cls, label); b.onclick = fn; right.append(b); });
  li.append(left, right);
  return li;
}

const day = (ms) => new Date(ms).toLocaleDateString();

function renderDevices(list) {
  const ul = $("od-devices");
  ul.replaceChildren(...list.map((d) => listItem(d.name,
    `${d.kind === "device" ? "Round device" : "App"} · added ${day(d.created)} · last seen ${day(d.seen)}`,
    [["Remove", "danger", async () => {
      if (!confirm(`Sign out ${d.name}? It will need to sign in or link again.`)) return;
      if ((await odieCall("odie_remove_device", d.id)).ok) odieLoad();
    }]])));
  if (!list.length) ul.append(el("li", "muted", "Nothing signed in yet."));
}

function renderTools(list) {
  const ul = $("tl-list");
  ul.replaceChildren(...list.map((t) => listItem(t.name + (t.enabled ? "" : " (off)"), t.prompt, [
    ["Edit", "", () => {
      odie.toolId = t.id;
      $("tl-title").textContent = "Edit tool";
      $("tl-name").value = t.name;
      $("tl-prompt").value = t.prompt;
      $("tl-enabled").checked = t.enabled;
      $("tl-name").focus();
    }],
    ["Delete", "danger", async () => {
      if (!confirm(`Delete ${t.name}?`)) return;
      if ((await odieCall("odie_delete_tool", t.id)).ok) odieLoad();
    }],
  ])));
  if (!list.length) ul.append(el("li", "muted", "No tools yet. Make one above, or ask Morpheus to make one."));
}

function renderUsage(u) {
  const now = u.months[0] || {};
  const thisMonth = now.month === new Date().toISOString().slice(0, 7) ? now : {};
  $("us-cost").textContent = "$" + (thisMonth.cost_usd || 0).toFixed(2);
  $("us-cap").textContent = `of your $${u.cap_usd} monthly budget`;
  $("us-req").textContent = (thisMonth.requests || 0) + (thisMonth.rules || 0);
  $("us-free").textContent = `${thisMonth.rules || 0} answered free, without AI`;
  $("us-tok").textContent = `${(thisMonth.claude_in || 0).toLocaleString()} / ${(thisMonth.claude_out || 0).toLocaleString()}`;
  const saved = thisMonth.cache_saved_usd || 0;
  $("us-cache").textContent = saved >= 0.0001 ? `Caching saved about $${saved.toFixed(saved < 0.01 ? 4 : 2)}` : "in / out";
  $("us-speech").textContent = `${Math.round((thisMonth.stt_seconds || 0) / 60)} min / ${(thisMonth.tts_chars || 0).toLocaleString()} chars`;
  $("us-months").replaceChildren(...u.months.map((m) =>
    listItem(m.month, `$${m.cost_usd.toFixed(2)} · ${m.requests || 0} AI answers · ${m.rules || 0} free quick answers`, [])));
  if (!u.months.length) $("us-months").append(el("li", "muted", "No usage yet."));
}

function renderSpeed(s) {
  const steps = [["heard", "Understands your words"], ["remembered", "Looks up what it remembers"], ["first_words", "Starts writing the answer"],
    ["speaking", "Starts talking"], ["written", "Finishes writing"]];
  $("us-speed").replaceChildren(...(s && s.count ? steps.filter(([k]) => s[k + "_ms"] != null)
    .map(([k, name]) => listItem(name, `${(s[k + "_ms"] / 1000).toFixed(1)} seconds after you stop talking`, [])) : []));
  $("us-speed-note").textContent = s && s.count ? `Typical times from your last ${s.count} spoken question${s.count === 1 ? "" : "s"}.`
    : "Ask Morpheus something out loud on the round device and the timing shows up here.";
}

// ---- Family ----
async function loadFamily() {
  const r = await api.family_load();
  const list = $("fm-list");
  odie.familyCount = r && r.ok ? (r.data || []).length : 0;
  renderChecklist();
  if (!r || !r.ok) {
    list.replaceChildren(el("p", "card muted", "Sign in on the Morpheus page to manage your family."));
    return;
  }
  if (!(r.data || []).length) {
    list.replaceChildren(el("p", "card muted", "No one invited yet."));
    return;
  }
  list.replaceChildren(...r.data.map((m) => {
    const card = el("div", "card form");
    card.append(el("h2", "", `${m.name} (${m.email})`));
    card.append(el("p", "muted", `${m.paused ? "Paused. " : ""}${m.signed_in ? "Signed in" : "Hasn't signed in yet"}. `
      + `Spent ${money(m.spent_usd)} of ${money(m.cap_usd)} this month.`));
    const capLabel = el("label", "field", "Monthly limit (US$) ");
    const cap = el("input");
    Object.assign(cap, { type: "number", min: "0", max: "100", step: "1", value: m.cap_usd });
    capLabel.append(cap);
    card.append(capLabel);
    const row = el("div", "row");
    const btn = (label, cls, fn) => { const b = el("button", "btn " + cls, label); b.onclick = fn; row.append(b); };
    btn("Save limit", "primary", async () => { await odieCall("family_save", { ...m, cap_usd: cap.value }); loadFamily(); });
    btn(m.paused ? "Resume" : "Pause", "", async () => { await odieCall("family_save", { ...m, paused: !m.paused }); loadFamily(); });
    btn("Remove", "danger", async () => {
      if (confirm(`Remove ${m.name}? Their Morpheus chat and memory on the Worker are deleted and they're signed out. Their Google Drive copy stays theirs.`)) {
        await odieCall("family_remove", m.id);
        loadFamily();
      }
    });
    card.append(row);
    return card;
  }));
}

// ---- Widgets ----
const BLOCK_TEXT = {
  text: (b) => b.text,
  live: (b) => `${b.label}: Morpheus checks "${b.ask}" every ${b.every_min >= 120 ? b.every_min / 60 + " hours" : b.every_min + " minutes"}`,
  counter: (b, w) => `${b.label}: ${w.values[b.label] || 0}${b.goal ? " of " + b.goal : ""}${b.unit ? " " + b.unit : ""}`,
  check: (b, w) => `${w.values[b.label] ? "Done" : "Not done"}: ${b.label}`,
  button: (b) => `Button "${b.label}" asks Morpheus "${b.ask}"`,
};

async function loadWidgets() {
  const r = await api.widgets_load();
  const list = $("wg-list");
  if (!r || !r.ok) {
    list.replaceChildren(el("p", "card muted", "Sign in on the Morpheus page to see your widgets."));
    return;
  }
  if (!(r.data || []).length) {
    list.replaceChildren(el("p", "card muted", "No widgets yet. On your phone, ask Morpheus for one."));
    return;
  }
  list.replaceChildren(...r.data.map((w) => {
    const card = el("div", "card form");
    card.append(el("h2", "", w.title + (w.reset === "daily" ? " (resets daily)" : "")));
    const ul = el("ul", "");
    for (const b of w.blocks) ul.append(el("li", "", (BLOCK_TEXT[b.type] || (() => b.type))(b, w)));
    card.append(ul);
    const remove = el("button", "btn danger", "Remove");
    remove.setAttribute("aria-label", `Remove the ${w.title} widget`);
    remove.onclick = async () => {
      if (confirm(`Remove "${w.title}"? Its saved counts and ticks go with it.`)) {
        await odieCall("widgets_remove", w.id);
        loadWidgets();
      }
    };
    card.append(remove);
    return card;
  }));
}

// ---- AI accounts (the key vault on this PC) ----
const AI_NAMES = { claude: "Claude (Anthropic)", gemini: "Gemini (Google)", openai: "OpenAI" };
const money = (v) => "$" + (v || 0).toFixed(2);

async function loadVault() {
  const v = await api.vault_load();
  if (!v || !v.ok) return;
  odie.vault = v;
  renderChecklist();
  $("ai-pause").textContent = v.paused ? "Resume Morpheus" : "Emergency stop";
  $("ai-pause").onclick = async () => {
    if (!v.paused && !confirm("Stop all AI answers for everyone until you resume?")) return;
    await odieCall("vault_pause", !v.paused);
    loadVault();
  loadFamily();
  };
  $("ai-paused").hidden = !v.paused;
  $("ai-pin").value = v.pin;
  $("ai-spent").textContent = `This PC's AI accounts spent ${money(v.spent_usd)} this month, an estimate from the rates below. `
    + "It counts toward the one monthly budget on the Morpheus page; each AI can also have its own limit.";
  $("ai-cards").replaceChildren(...Object.entries(v.providers).map(([p, o]) => vaultCard(p, o)));
}

function vaultCard(p, o) {
  const card = el("div", "card form");
  const field = (label, value, attrs = {}, parent = card) => {
    const l = el("label", "field", label + " ");
    const i = el("input");
    Object.assign(i, attrs);
    i.value = value ?? "";
    l.append(i);
    parent.append(l);
    return i;
  };
  card.append(el("h2", "", AI_NAMES[p]));
  card.append(el("p", "muted", (o.key ? `Key saved (ends ${o.key.slice(1)}).` : "No key yet.") + ` Spent this month: ${money(o.spent_usd)}.`));
  const key = field("API key", "", { type: "password", autocomplete: "off", placeholder: o.key ? "Paste a new key to replace it" : "Paste your key" });
  const cap = field("Monthly limit for this AI (US$, blank for none)", o.cap, { type: "number", step: "1", min: "0" });
  // Most people never change these; they stay folded away.
  const adv = el("details", "adv");
  adv.append(el("summary", "", "Advanced: model and prices"));
  card.append(adv);
  const model = field("Model", o.model, {}, adv);
  const rin = field("Input, US$ per million tokens", o.in, { type: "number", step: "0.01", min: "0" }, adv);
  const rout = field("Output, US$ per million tokens", o.out, { type: "number", step: "0.01", min: "0" }, adv);
  const row = el("div", "row");
  const btn = (label, cls, fn) => { const b = el("button", "btn " + cls, label); b.onclick = fn; row.append(b); };
  btn("Save", "primary", async () => {
    if (key.value.trim() && !(await odieCall("vault_save_key", p, key.value)).ok) return;
    key.value = "";
    const r = await odieCall("vault_save", { providers: { [p]: {
      model: model.value.trim(), in: rin.value, out: rout.value, cap: cap.value === "" ? null : cap.value } } });
    if (r && r.ok) loadVault();
  });
  const result = el("p", "muted small", "");
  result.setAttribute("role", "status");
  btn("Test", "", async () => {
    const r = await odieCall("vault_test", p);
    if (r) result.textContent = r.ok ? `Works (checked ${new Date().toLocaleTimeString()})` : r.error;
  });
  if (o.key) btn("Remove key", "danger", async () => {
    if (confirm(`Remove the ${AI_NAMES[p]} key from this PC?`)) { await odieCall("vault_remove_key", p); loadVault(); }
  });
  card.append(row, result);
  return card;
}

// ---- setup checklist on Overview: what's done, and one button to the next step ----
odie.vault = null;
function renderChecklist() {
  const s = odie.status;
  if (!s) return;
  const keys = odie.vault ? Object.values(odie.vault.providers).some((p) => p.key) : false;
  const device = (odie.data?.devices || []).some((d) => d.kind === "device");
  const steps = [
    ["Sign in with Google", s.signed_in, "odie"],
    ["Give Morpheus a brain: link Odysseus or add an AI key", s.has_odysseus_token || keys, "ai"],
    ["Set up the round device (plug it in with USB-C)", device, "device"],
    ["Invite family (optional)", (odie.familyCount || 0) > 0, "family"],
  ];
  $("setup-card").hidden = steps.slice(0, 3).every((x) => x[1]);
  $("setup-list").replaceChildren(...steps.map(([label, done, page]) => {
    const li = el("li");
    li.append(el("span", done ? "done" : "", (done ? "✓ Done: " : "To do: ") + label));
    if (!done) {
      const b = el("button", "btn", "Go");
      b.setAttribute("aria-label", "Go to: " + label);
      b.onclick = () => document.querySelector(`.nav[data-page="${page}"]`).click();
      li.append(b);
    }
    return li;
  }));
}

async function saveOdieSettings(values) {
  const r = await odieCall("odie_save_settings", values);
  if (r && r.ok) odieLoad();
}

function wireOdie() {
  $("od-url-save").onclick = async () => { if ((await odieCall("odie_save_url", $("od-url").value)).ok) toast("Address saved."); };
  $("od-signin").onclick = async () => {
    if ((await odieCall("odie_sign_in")).ok) toast("Finish signing in in your browser.");
  };
  $("od-signout").onclick = async () => { if (confirm("Sign this PC out of Morpheus?")) await odieCall("odie_sign_out"); };
  document.querySelectorAll('input[name="od-brain"]').forEach((i) =>
    (i.onchange = () => saveOdieSettings({ brain: i.value })));
  $("od-volume").oninput = () => ($("od-volume-val").textContent = $("od-volume").value);
  $("od-save").onclick = () => saveOdieSettings({
    model: $("od-model").value.trim(),
    personality: $("od-personality").value,
    voice: $("od-voice").value,
    volume: parseInt($("od-volume").value, 10),
    face_color: $("od-color").value,
    monthly_cap_usd: parseFloat($("od-cap").value) || 0,
    timezone: $("od-tz").value.trim() || Intl.DateTimeFormat().resolvedOptions().timeZone,
  });
  $("od-report").onchange = () => saveOdieSettings({ daily_report: $("od-report").checked });
  $("od-mem-auto").onchange = () => saveOdieSettings({ memory_auto: $("od-mem-auto").checked });
  $("od-mem-sync").onclick = async () => {
    $("od-mem-sync").disabled = true;
    const r = await odieCall("odie_sync_memory");
    $("od-mem-sync").disabled = false;
    if (r && r.ok) toast(r.data.error ? "Google Drive: " + r.data.error : "Synced with Google Drive.");
    loadMemory();
  };
  $("od-link").onclick = async () => {
    const code = $("od-code").value.trim().toUpperCase();
    if (!/^[A-Z0-9]{6}$/.test(code)) return toast("The code is 6 letters and numbers.");
    if ((await odieCall("odie_link", code)).ok) { $("od-code").value = ""; odieLoad(); }
  };
  $("tl-new").onclick = () => {
    odie.toolId = "";
    $("tl-title").textContent = "New tool";
    $("tl-name").value = $("tl-prompt").value = "";
    $("tl-enabled").checked = true;
  };
  $("tl-save").onclick = async () => {
    const r = await odieCall("odie_save_tool", {
      id: odie.toolId || undefined, name: $("tl-name").value, prompt: $("tl-prompt").value, enabled: $("tl-enabled").checked,
    });
    if (r && r.ok) { $("tl-new").onclick(); odieLoad(); }
  };
  $("rt-save").onclick = () => saveOdieSettings({ rates: {
    claude_in_per_mtok: parseFloat($("rt-in").value), claude_out_per_mtok: parseFloat($("rt-out").value),
    stt_per_minute: parseFloat($("rt-stt").value), tts_per_1k_chars: parseFloat($("rt-tts").value),
  } });
  $("ai-save").onclick = async () => {
    const r = await odieCall("vault_save", { pin: $("ai-pin").value });
    if (r && r.ok) loadVault();
  };
  $("ai-link-ody").onclick = () => odieCall("odie_link_odysseus");
  // The model list is filled when the AI accounts page opens (Odysseus has to be running).
  document.querySelector('[data-page="ai"]').addEventListener("click", async () => {
    if ($("ai-ody-pick").hidden) return;
    const r = await api.odysseus_models();
    $("ai-ody-model").replaceChildren(...(r && r.ok ? r.models : []).map((m) => {
      const o = el("option", "", `${m[1]} · ${m[2]}`);
      o.value = JSON.stringify(m);
      return o;
    }));
  });
  $("ai-ody-save").onclick = () => $("ai-ody-model").value && odieCall("odysseus_pick", JSON.parse($("ai-ody-model").value));
  document.querySelector('[data-page="family"]').addEventListener("click", loadFamily);
  document.querySelector('[data-page="widgets"]').addEventListener("click", loadWidgets);
  $("fm-add").onclick = async () => {
    const r = await odieCall("family_save", { email: $("fm-email").value, name: $("fm-name").value, cap_usd: $("fm-cap").value });
    if (r && r.ok) { $("fm-email").value = $("fm-name").value = ""; loadFamily(); }
  };
  $("dv-flash").onclick = () => {
    if (confirm("Flash the newest Morpheus firmware? Morpheus's Wi-Fi and link stay saved.")) odieCall("device_flash");
  };
  $("dv-setup").onclick = async () => {
    const r = await odieCall("device_setup", $("dv-ssid").value, $("dv-pass").value);
    if (r && r.ok) $("dv-pass").value = "";
  };
}

window.addEventListener("pywebviewready", () => {
  wireOdie();
  odieRefresh();
  loadVault();
  setInterval(odieRefresh, 2000);
});
