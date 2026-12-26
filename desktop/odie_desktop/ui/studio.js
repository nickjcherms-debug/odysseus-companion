"use strict";
// Studio page. Uses $, el, toast and api from app.js, odieCall and AI_NAMES from odie.js.
// Repo text is only ever set as textContent, so nothing in it can act on this page.
const studio = { shown: "", models: false };
const DONE = { running: "Working…", done: "Done", declined: "Declined", failed: "Didn't work", expired: "Expired" };

function studioCard(j, prefix = "studio-job-") {
  const card = el("div", "card" + (j.state === "failed" ? " failed" : ""));
  const title = el("h2", "", j.title);
  title.id = prefix + j.id;
  card.setAttribute("role", "group");
  card.setAttribute("aria-labelledby", title.id);
  card.append(title);
  if (j.state !== "waiting") {
    card.append(el("p", "muted", j.result.error || j.result.message || DONE[j.state]));
    const out = j.result.answer || j.result.output;
    if (out) card.append(el("pre", "", out));
    return card;
  }
  const details = el("pre", "", j.details);
  details.tabIndex = 0;  // so the keyboard can scroll it
  details.setAttribute("aria-label", "What you're approving");
  card.append(details);
  let edit = null;
  if (j.edit !== null) {
    const label = el("label", "field", "Instructions Odysseus will follow (you can change them)");
    edit = el("textarea");
    edit.rows = 12;
    edit.dataset.job = j.id;
    edit.value = j.edit;
    label.append(edit);
    card.append(label);
  }
  if (j.pc_only) card.append(el("p", "muted small", "This one is too long for the phone, so approve it here."));
  const row = el("div", "row");
  const yes = el("button", "btn primary", "Approve"), no = el("button", "btn", "Decline");
  yes.setAttribute("aria-describedby", title.id);
  no.setAttribute("aria-describedby", title.id);
  const decide = async (ok) => {
    yes.disabled = no.disabled = true;
    await odieCall("studio_decide", j.id, ok, edit ? edit.value : null);
    studioRefresh();
  };
  yes.onclick = () => decide(true);
  no.onclick = () => decide(false);
  row.append(yes, no);
  card.append(row);
  return card;
}

function studioModels(models) {
  $("studio-models").replaceChildren(...Object.entries(models).map(([p, o]) => {
    const row = el("div", "row");
    row.dataset.provider = p;
    for (const [k, text] of [["model", "model"], ["in", "input price"], ["out", "output price"]]) {
      const label = el("label", "field grow", `${AI_NAMES[p]} ${text}`);
      const input = el("input");
      input.dataset.key = k;
      if (k !== "model") { input.type = "number"; input.min = "0"; input.step = "0.01"; }
      input.value = o[k];
      label.append(input);
      row.append(label);
    }
    return row;
  }));
  studio.models = true;
}

async function studioRefresh() {
  if (!api) return;
  let s;
  try { s = await api.studio_load(); } catch (e) { return; }
  const waiting = s.jobs.filter((j) => j.state === "waiting").length;
  $("studio-badge").hidden = !waiting;
  $("studio-badge").textContent = $("ct-badge").textContent = waiting || "";
  $("ct-badge").hidden = !waiting;
  if (waiting) $("studio-badge").setAttribute("aria-label", `${waiting} waiting for you`);
  $("studio-status").textContent = s.progress || s.status.detail + (s.linked ? " Connected to Odysseus." : "");
  $("studio-error").hidden = !s.error;
  $("studio-error").textContent = s.error;
  $("studio-setup").disabled = !!s.progress;
  $("studio-setup").textContent = s.linked && s.status.ready ? "Repair" : "Set up";
  $("studio-add").disabled = !!s.progress;
  if (!studio.models) studioModels(s.models);
  if (window.chatStudio) chatStudio(s.jobs.filter((j) => j.state === "waiting"), s.named);
  // Redraw only when something changed, so typing in a card and scrolling aren't interrupted.
  const now = JSON.stringify([s.jobs, s.installed]);
  if (now === studio.shown) return;
  studio.shown = now;
  const typed = Object.fromEntries([...document.querySelectorAll("#studio-cards textarea")].map((t) => [t.dataset.job, t.value]));
  $("studio-cards").replaceChildren(...s.jobs.map((j) => studioCard({ ...j, edit: typed[j.id] ?? j.edit })));
  $("studio-installed").replaceChildren(...(s.installed.length ? s.installed.map((r) => {
    const li = el("li");
    const text = el("span", "", r.name);
    text.append(el("span", "muted small", ` ${r.kind === "mcp" ? "connector" : "skill"}, version ${r.sha.slice(0, 7)}`));
    const b = el("button", "btn danger", "Remove");
    b.setAttribute("aria-label", "Remove " + r.name);
    b.onclick = async () => {
      if (!confirm(`Remove ${r.name} and its files from Studio?`)) return;
      b.disabled = true;
      await odieCall("studio_remove", r.project);
      studioRefresh();
    };
    li.append(text, b);
    return li;
  }) : [el("li", "", "Nothing yet.")]));
}

$("studio-setup").onclick = async () => { await odieCall("studio_setup"); studioRefresh(); };
$("studio-add").onclick = async () => {
  const b = $("studio-add");
  b.disabled = true;
  b.textContent = "Reading…";
  const r = await odieCall("studio_add", $("studio-url").value);
  b.textContent = "Read this repo";
  if (r && r.ok) $("studio-url").value = "";
  else if (r) { $("studio-error").hidden = false; $("studio-error").textContent = r.error; }
  studioRefresh();
};
$("studio-memory").onclick = async () => { await odieCall("studio_copy_memory"); studioRefresh(); };
$("studio-models-save").onclick = () => {
  const values = {};
  document.querySelectorAll("#studio-models [data-provider]").forEach((row) => {
    values[row.dataset.provider] = Object.fromEntries([...row.querySelectorAll("input")].map((i) => [i.dataset.key, i.value]));
  });
  odieCall("vault_save", { studio: values });
};
setInterval(studioRefresh, 2000);
