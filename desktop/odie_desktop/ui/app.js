"use strict";
const $ = (id) => document.getElementById(id);
let api = null;
let last = null;
let formsFilled = false;

function toast(msg) {
  const t = $("toast");
  t.textContent = msg;
  t.classList.add("show");
  clearTimeout(t._h);
  t._h = setTimeout(() => t.classList.remove("show"), 4000);
}
window.toast = toast;

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

// ---- navigation -----------------------------------------------------------
document.querySelectorAll(".nav[data-page]").forEach((b) =>
  b.addEventListener("click", () => {
    document.querySelectorAll(".nav").forEach((n) => { n.classList.remove("active"); n.removeAttribute("aria-current"); });
    b.classList.add("active");
    b.setAttribute("aria-current", "page");  // screen readers announce which page is open
    document.querySelectorAll(".page").forEach((p) => (p.hidden = true));
    const page = $("page-" + b.dataset.page);
    page.hidden = false;
    page.querySelector("h1")?.focus();  // keyboard and screen-reader users land on the new page
  })
);

// ---- text size (also: Ctrl + and Ctrl - zoom the whole window) ----------------------
const TEXT_SIZES = { normal: 1, large: 1.2, xlarge: 1.4 };
function applyTextSize(size) {
  document.documentElement.style.zoom = TEXT_SIZES[size] || 1;
  try { localStorage.setItem("textSize", size); } catch (e) { /* storage can be unavailable */ }
}
let savedSize = "normal";
try { savedSize = localStorage.getItem("textSize") || "normal"; } catch (e) { /* default size */ }
applyTextSize(savedSize);
$("st-text-size").value = savedSize;
$("st-text-size").addEventListener("change", (e) => applyTextSize(e.target.value));

async function call(name, ...args) {
  if (!api) return null;
  const r = await api[name](...args);
  if (r && r.ok === false && r.error) toast(r.error);
  setTimeout(refresh, 300);
  return r;
}

// ---- rendering ----------------------------------------------------------------
function render(s) {
  last = s;
  const sv = s.server;
  const busy = s.busy;
  const running = sv.running;

  $("side-dot").className = "dot " + (running ? "ok" : busy ? "warn" : "bad");
  $("side-text").textContent = busy ? busy + "…" : running ? "Server running" : "Server stopped";

  $("ov-server").textContent = running ? "Running" : busy ? "Working…" : "Stopped";
  $("ov-server-sub").textContent = running
    ? `127.0.0.1:${sv.port}` + (sv.started_by_app ? " · started by this app" : " · started elsewhere")
    : "Not answering on port " + sv.port;
  $("btn-startstop").textContent = running ? "Stop Odysseus" : "Start Odysseus";
  ["btn-startstop", "btn-restart"].forEach((id) => ($(id).disabled = !!busy));

  const v = s.version || {};
  $("ov-version").textContent = v.git ? v.short : "Unknown";
  const au = s.app_update || {};
  $("ov-version-sub").textContent = (v.git ? `${v.branch} · ${v.date}` : (v.error || "Not a git install"))
    + (au.build ? ` · desktop app build ${au.build}` : "")
    + (au.available ? `; build ${au.latest} installs itself shortly` : "");

  const st = s.settings;
  const rl = s.relay;
  $("ov-phone").textContent = { off: "Off", connecting: "Connecting…", connected: "Connected", error: "Problem" }[rl.state] || rl.state;
  $("ov-phone-sub").textContent = `${rl.devices.length} phone(s) paired` + (rl.online_phones.length ? ` · ${rl.online_phones.length} online` : "");

  const u = s.updates || {};
  const avail = u.available || null;
  const behind = avail ? avail.behind : 0;
  $("ov-updates").textContent = behind ? `${behind} new change${behind > 1 ? "s" : ""}` : "Up to date";
  $("ov-updates-sub").textContent = avail ? "Checked " + avail.checked_at : "Not checked yet";
  $("upd-badge").hidden = !behind;
  $("upd-badge").textContent = behind;

  $("ov-error").textContent = sv.error || u.message || "No problems reported.";
  renderUpdates(s);
  renderRelay(s);
  if (!formsFilled) fillForms(s);
}

function renderUpdates(s) {
  const u = s.updates || {};
  const avail = u.available;
  const result = u.result;
  const card = $("up-card");
  card.classList.toggle("failed", result === "failed");
  card.classList.toggle("passed", result === "passed");

  const pill = $("up-pill");
  let text = "Up to date", cls = "ok";
  if (u.busy) { text = (u.kind === "test" ? "Testing" : u.kind === "apply" ? "Applying" : "Working") + "…"; cls = "warn"; }
  else if (result === "failed") { text = "Held back: test failed"; cls = "bad"; }
  else if (result === "passed") { text = "Test passed"; cls = "ok"; }
  else if (avail && avail.behind) { text = "Update available"; cls = "warn"; }
  pill.textContent = text;
  pill.className = "pill " + cls;

  $("up-sub").textContent = avail
    ? `${avail.behind} new change(s) on GitHub · checked ${avail.checked_at}` +
      (u.finished_at ? ` · tested ${u.finished_at}` : "")
    : "Press “Check GitHub now” to look for a new version.";

  const steps = $("up-steps");
  steps.replaceChildren();
  (u.steps || []).forEach((step) => {
    const li = el("li", step.status === "failed" ? "failed" : "");
    const label = { pending: "Waiting", running: "Running", passed: "✓ Passed", failed: "✕ Failed" }[step.status] || step.status;
    li.append(el("span", "st " + step.status, label), el("span", "", step.name));
    if (step.detail) li.append(el("span", "muted small", step.detail));
    steps.append(li);
  });

  const checks = $("up-checks");
  checks.replaceChildren();
  (u.checks || []).forEach((c) =>
    checks.append(el("li", c.ok ? "" : "no", `${c.ok ? "✓" : "✕"} ${c.name} (${c.detail})`))
  );

  $("up-message").textContent = u.message || "";
  const changes = $("up-changes");
  changes.replaceChildren();
  ((avail && avail.changes) || []).forEach((c) => changes.append(el("li", "", c)));
  $("up-changes-wrap").hidden = !(avail && avail.changes && avail.changes.length);

  const hasTarget = !!(u.target || (avail && avail.behind));
  const busy = !!s.busy || !!u.busy;
  $("up-test").disabled = busy || !hasTarget;
  $("up-apply").hidden = result !== "passed";
  $("up-force").hidden = result !== "failed";
  $("up-skip").disabled = busy || !hasTarget;
  ["up-apply", "up-force", "up-check", "up-rollback"].forEach((id) => ($(id).disabled = busy));
  $("up-rollback").disabled = busy || !s.settings.last_good_commit;
  $("up-rollback-text").textContent = s.settings.last_good_commit
    ? "Roll back to " + s.settings.last_good_commit.slice(0, 10) + ", the version before the last update."
    : "The version before each update is kept for rollback.";
}

function renderRelay(s) {
  const r = s.relay;
  const pill = $("rl-pill");
  const label = { off: "Off", connecting: "Connecting…", connected: "Connected", error: "Problem" }[r.state] || r.state;
  pill.textContent = label;
  pill.className = "pill " + ({ connected: "ok", connecting: "warn", error: "bad" }[r.state] || "");
  $("rl-detail").textContent = r.detail || "";
  const list = $("rl-devices");
  list.replaceChildren();
  if (!r.devices.length) list.append(el("li", "muted", "No phones paired through the relay yet."));
  r.devices.forEach((d) => {
    const li = el("li");
    const left = el("div");
    left.append(el("div", "", d.name), el("div", "muted small", "Paired " + d.added));
    if (r.online_phones.includes(d.dev)) left.append(el("span", "online", "● Connected now"));
    const btn = el("button", "btn danger", "Remove");
    btn.onclick = async () => {
      if (!confirm(`Remove ${d.name}? It will be disconnected right away and need a new pairing code.`)) return;
      const res = await api.remove_relay_phone(d.dev);
      toast(res.token_revoked ? "Removed, and its Odysseus token was revoked."
        : "Removed. Also revoke its token in Odysseus under Settings → API tokens.");
      refresh();
    };
    li.append(left, btn);
    list.append(li);
  });
  $("rl-pair").disabled = r.state !== "connected" || !!s.busy;
  const ev = $("rl-events");
  ev.replaceChildren();
  if (!r.events.length) ev.append(el("li", "", "Nothing yet."));
  r.events.forEach((line) => ev.append(el("li", "", line)));
}

function fillForms(s) {
  $("rl-url").value = s.settings.relay_url;
  $("rl-on").checked = s.settings.relay_enabled;
  $("rl-key").placeholder = s.relay_has_register_key ? "Saved" : "The key you set with wrangler secret put REGISTRATION_KEY";
  const st = s.settings;
  $("st-dir").value = st.odysseus_dir;
  $("st-port").value = st.port;
  $("st-startserver").checked = st.start_server_on_launch;
  $("st-autostart").checked = s.autostart;
  $("st-testport").value = st.test_port;
  $("st-staging").value = st.staging_dir;
  $("up-nightly").checked = st.nightly_test;
  $("up-auto").checked = st.auto_apply_passing;
  formsFilled = true;
}

async function refresh() {
  if (!api) return;
  try { render(await api.status()); } catch (e) { console.log(e); }
}

async function saveSettings(values) {
  const r = await api.save_settings(values);
  formsFilled = false;
  if (r && r.restart_needed && last && last.server.running) {
    toast("Saved. Restarting Odysseus to use the new settings…");
    await call("restart");
  } else {
    toast("Saved.");
  }
  refresh();
}

// ---- buttons ----------------------------------------------------------------------
function wire() {
  $("btn-startstop").onclick = () => call(last && last.server.running ? "stop" : "start");
  $("btn-restart").onclick = () => call("restart");
  $("btn-chat").onclick = $("nav-chat").onclick = () => call("open_chat");
  document.querySelectorAll("[data-log]").forEach((b) => (b.onclick = () => api.open_log(b.dataset.log)));



  $("rl-save").onclick = async () => {
    const r = await api.save_relay($("rl-url").value.trim(), $("rl-key").value, $("rl-on").checked);
    if (r && r.ok === false) return toast(r.error);
    $("rl-key").value = "";
    formsFilled = false;
    toast("Relay settings saved.");
    refresh();
  };
  $("rl-pair").onclick = async () => {
    $("rl-pair").disabled = true;
    toast("Getting a pairing code from Odysseus…");
    const r = await api.pair_relay_phone($("rl-name").value);
    $("rl-pair").disabled = false;
    if (!r || !r.ok) return toast((r && r.error) || "Pairing failed.");
    $("qr-name").textContent = r.name;
    $("qr-img").src = r.qr;
    $("qr-dialog").showModal();
    refresh();
  };
  $("qr-done").onclick = () => {
    $("qr-img").removeAttribute("src");
    $("qr-dialog").close();
  };

  $("up-check").onclick = () => call("check_updates");
  $("up-test").onclick = () => call("test_update");
  $("up-apply").onclick = () => call("apply_update", false);
  $("up-force").onclick = () => {
    if (confirm("This version failed its test. Apply it anyway? If the server then fails its checks, the previous version is put back automatically."))
      call("apply_update", true);
  };
  $("up-skip").onclick = () => call("skip_update");
  $("up-rollback").onclick = () => {
    if (confirm("Go back to the version before the last update?")) call("rollback");
  };
  $("up-nightly").onchange = () => saveSettings({ nightly_test: $("up-nightly").checked });
  $("up-auto").onchange = () => saveSettings({ auto_apply_passing: $("up-auto").checked });

  $("st-browse").onclick = async () => {
    const d = await api.choose_folder();
    if (d) $("st-dir").value = d;
  };
  $("st-save").onclick = () =>
    saveSettings({
      odysseus_dir: $("st-dir").value.trim(),
      port: parseInt($("st-port").value, 10) || 7000,
      start_server_on_launch: $("st-startserver").checked,
      autostart_at_signin: $("st-autostart").checked,
      test_port: parseInt($("st-testport").value, 10) || 7100,
      staging_dir: $("st-staging").value.trim(),
    });
}

window.addEventListener("pywebviewready", () => {
  api = window.pywebview.api;
  wire();
  refresh();
  setInterval(refresh, 2000);
});
