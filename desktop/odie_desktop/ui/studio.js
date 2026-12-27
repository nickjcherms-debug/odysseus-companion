"use strict";
// Studio page. Uses $, el, toast and api from app.js, odieCall and AI_NAMES from odie.js.
// Repo text is only ever set as textContent, so nothing in it can act on this page.
const studio = { shown: "", models: false, ticked: {} };  // ticked: card id -> chosen positions, shared by this page and the chat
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
  const install = [];
  if (j.choices && j.choices.length) {
    const picked = (studio.ticked[j.id] ??= new Set());
    const some = el("button", "btn"), all = el("button", "btn primary", `Install all ${j.choices.length}`);
    const count = () => { some.disabled = !picked.size; some.textContent = picked.size ? `Install ${picked.size} selected` : "Install selected"; };
    const list = el("ul", "tool-list");
    list.setAttribute("aria-label", "Tools in this repo");
    j.choices.forEach((c, n) => {
      const li = el("li"), label = el("label", "check"), box = el("input"), text = el("span", "", c.name);
      box.type = "checkbox";
      box.checked = picked.has(n);
      box.onchange = () => { box.checked ? picked.add(n) : picked.delete(n); count(); };
      text.append(el("span", "muted small", c.about));
      label.append(box, text);
      const more = el("details"), sum = el("summary", "small", "Read it first");
      sum.setAttribute("aria-label", `Read ${c.name} first`);
      more.append(sum);
      more.ontoggle = async () => {
        if (!more.open || more.children.length > 1) return;
        const pre = el("pre", "", "Reading…");
        pre.tabIndex = 0;
        more.append(pre);
        const r = await odieCall("studio_choice", j.id, n);
        pre.textContent = r.ok ? r.data : r.error;
      };
      li.append(label, more);
      list.append(li);
    });
    count();
    card.append(list);
    all.onclick = () => decide(true, null);
    some.onclick = () => decide(true, [...picked]);
    install.push(all, some);
  }
  if (j.pc_only) card.append(el("p", "muted small", "This one is too long for the phone, so approve it here."));
  const row = el("div", "row");
  const yes = el("button", "btn primary", "Approve"), no = el("button", "btn", "Decline");
  yes.setAttribute("aria-describedby", title.id);
  no.setAttribute("aria-describedby", title.id);
  const decide = async (ok, picked = null) => {
    row.querySelectorAll("button").forEach((b) => { b.disabled = true; });
    await odieCall("studio_decide", j.id, ok, edit ? edit.value : null, picked);
    studioRefresh();
  };
  yes.onclick = () => decide(true);
  no.onclick = () => decide(false);
  install.forEach((b) => b.setAttribute("aria-describedby", title.id));
  row.append(...(install.length ? install : [yes]), no);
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
  $("studio-clear").hidden = !s.error && s.jobs.every((j) => j.state === "waiting" || j.state === "running");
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
  const left = [], errors = [];
  for (const url of new Set($("studio-url").value.split(/\s+/).filter(Boolean))) {
    const r = await odieCall("studio_add", url);
    if (!r.ok) { left.push(url); errors.push(`${url}\n${r.error}`); }
  }
  b.textContent = "Read";
  b.disabled = false;
  $("studio-url").value = left.join("\n");  // what didn't work stays, to fix or try again
  $("studio-add-error").hidden = !errors.length;
  $("studio-add-error").textContent = errors.join("\n\n");
  studioRefresh();
};
$("studio-clear").onclick = async () => {
  await odieCall("studio_clear");
  $("studio-add-error").hidden = true;
  await studioRefresh();
  $("studio-title").focus();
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
