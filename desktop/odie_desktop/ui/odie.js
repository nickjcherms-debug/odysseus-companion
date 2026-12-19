"use strict";
// Odie pages: account, settings, tools, usage and the round device. Uses $, el, toast and api from app.js.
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
  if (document.activeElement !== $("od-url") && !$("od-url").value) $("od-url").value = s.url;
  $("od-account").textContent = s.signed_in ? `Signed in as ${s.email}.`
    : s.signing_in ? "Finish signing in in your browser…" : "Not signed in.";
  $("od-signin").hidden = s.signed_in;
  $("od-signin").disabled = s.signing_in;
  $("od-signout").hidden = !s.signed_in;
  $("od-signedin").hidden = !s.signed_in;
  $("od-bridge").textContent = {
    connected: "This PC is connected and ready to answer as Odysseus.",
    connecting: "Connecting this PC to Odie…", waiting: "Reconnecting this PC to Odie…",
    off: "This PC isn't connected to Odie.",
  }[s.bridge] || "";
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
  $("rt-in").value = st.rates.claude_in_per_mtok;
  $("rt-out").value = st.rates.claude_out_per_mtok;
  $("rt-stt").value = st.rates.stt_per_minute;
  $("rt-tts").value = st.rates.tts_per_1k_chars;
  renderDevices(r.devices);
  renderTools(r.tools);
  renderUsage(r.usage);
  loadMemory();
}

async function loadMemory() {
  const r = await api.odie_memory();
  if (!r || !r.ok) return;
  const { items, drive } = r.data;
  $("od-mem-drive").textContent = drive.error ? `Google Drive: ${drive.error}`
    : drive.last_sync ? `Mirrored to "Odie Memory" in your Google Drive (last synced ${new Date(drive.last_sync).toLocaleString()}). Edit or delete lines there and Odie picks them up.`
    : 'Mirrored to the "Odie Memory" folder in your Google Drive after the first sync.';
  const ul = $("od-memory");
  ul.replaceChildren(...items.slice().reverse().map((m) => listItem(m.text,
    `${m.kind === "fact" ? "Fact" : "Conversation summary"} · ${day(m.created)}`,
    [["Forget", "danger", async () => { if ((await odieCall("odie_forget", m.id)).ok) loadMemory(); }]])));
  if (!items.length) ul.append(el("li", "muted", "Nothing remembered yet."));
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
  if (!list.length) ul.append(el("li", "muted", "No tools yet. Make one above, or ask Odie to make one."));
}

function renderUsage(u) {
  const now = u.months[0] || {};
  const thisMonth = now.month === new Date().toISOString().slice(0, 7) ? now : {};
  $("us-cost").textContent = "$" + (thisMonth.cost_usd || 0).toFixed(2);
  $("us-cap").textContent = `of your $${u.cap_usd} monthly budget`;
  $("us-req").textContent = (thisMonth.requests || 0) + (thisMonth.rules || 0);
  $("us-free").textContent = `${thisMonth.rules || 0} answered free, without AI`;
  $("us-tok").textContent = `${(thisMonth.claude_in || 0).toLocaleString()} / ${(thisMonth.claude_out || 0).toLocaleString()}`;
  $("us-speech").textContent = `${Math.round((thisMonth.stt_seconds || 0) / 60)} min / ${(thisMonth.tts_chars || 0).toLocaleString()} chars`;
  $("us-months").replaceChildren(...u.months.map((m) =>
    listItem(m.month, `$${m.cost_usd.toFixed(2)} · ${m.requests || 0} AI answers · ${m.rules || 0} free quick answers`, [])));
  if (!u.months.length) $("us-months").append(el("li", "muted", "No usage yet."));
}

async function saveOdieSettings(values) {
  const r = await odieCall("odie_save_settings", values);
  if (r && r.ok) odieLoad();
}

function wireOdie() {
  $("od-url-save").onclick = async () => { if ((await odieCall("odie_save_url", $("od-url").value)).ok) toast("Address saved."); };
  $("od-signin").onclick = async () => {
    await odieCall("odie_save_url", $("od-url").value);
    if ((await odieCall("odie_sign_in")).ok) toast("Finish signing in in your browser.");
  };
  $("od-signout").onclick = async () => { if (confirm("Sign this PC out of Odie?")) await odieCall("odie_sign_out"); };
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
  $("dv-flash").onclick = () => {
    if (confirm("Flash the newest Odie firmware? Odie's Wi-Fi and link stay saved.")) odieCall("device_flash");
  };
  $("dv-setup").onclick = async () => {
    const r = await odieCall("device_setup", $("dv-ssid").value, $("dv-pass").value);
    if (r && r.ok) $("dv-pass").value = "";
  };
}

window.addEventListener("pywebviewready", () => {
  wireOdie();
  odieRefresh();
  setInterval(odieRefresh, 2000);
});
