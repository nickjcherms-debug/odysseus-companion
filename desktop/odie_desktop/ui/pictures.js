"use strict";
// Pictures and videos: made on this PC's graphics card, shown beside the chat. Uses $, el and api from app.js, and ctProblem and grow from chat.js.
const pc = { s: null, open: false, at: null, shown: null, mode: "chat" };
const PC_NAME = { image: "picture", video: "video" };
const PC_STEP = { waiting: "Waiting for the answer in the chat to finish…", checking: "Checking the request:",
  unloading_ollama: "Making room on the graphics card:", loading_flux: "Loading the picture model:", loading_wan: "Loading the video model:" };

function picMode(mode) {
  pc.mode = mode;
  $("ct-mode").value = mode;
  const chat = mode === "chat";
  for (const id of ["ct-tools-label", "ct-model"]) $(id).hidden = !chat;
  drawNamed();
  if (!chat) picOpen(true);
  $("pc-shape").hidden = chat;
  $("ct-input").placeholder = chat ? "Message Morpheus" : mode === "image" ? "Describe a picture, or a change to one" : "Describe a video of about five seconds";
  drawCost();
  picDraw();
}
function picOpen(open) {
  pc.open = open;
  document.body.classList.toggle("with-pictures", open);
  $("pics").hidden = !open;
  if (open) picLoad();
}

async function picLoad() {
  const r = await api.pictures_load();
  if (!r || !r.ok) return;
  const was = pc.s && pc.s.job;
  pc.s = r.data;
  const j = pc.s.job;
  if (j && j.state === "done" && was && was.id === j.id && was.state !== "done") pc.at = j.id;  // show it as soon as it's made
  if (!pc.s.made.some((m) => m.id === pc.at)) pc.at = pc.s.made[0]?.id || null;
  picDraw();
}

function picDraw() {
  const s = pc.s, item = s && s.made.find((m) => m.id === pc.at), from = item && item.kind === "image" && pc.mode !== "chat";
  $("pc-from-label").hidden = !from;
  if (!s || !pc.open) return;
  const kind = pc.mode === "chat" ? "image" : pc.mode, d = s.download, j = s.job;

  // Getting the files the first time.
  const downloading = d && !d.error;
  $("pc-setup").hidden = s.ready[kind] && !downloading;
  $("pc-setup-text").textContent = downloading
    ? `Downloading what ${PC_NAME[d.kind]}s need: ${(d.done / 1e9).toFixed(1)} of ${(d.total / 1e9).toFixed(0)} GB. You can keep chatting.`
    : `${kind === "image" ? "Pictures" : "Videos"} are made on your own graphics card, free and private. First they need a one-time ${(s.need[kind] / 1e9).toFixed(0)} GB download, into ${s.folder} (${(s.free / 1e9).toFixed(0)} GB free there).`;
  $("pc-setup-problem").textContent = d && d.error || "";
  $("pc-bar").hidden = !downloading;
  if (downloading) $("pc-bar").value = d.done / d.total;
  $("pc-get").hidden = downloading;
  $("pc-get").textContent = d && d.error ? "Download the rest" : "Download";
  $("pc-folder").hidden = !!downloading;
  $("pc-get-stop").hidden = !downloading;

  const busy = j && (j.state === "waiting" || j.state === "working");
  $("pc-job").hidden = !busy;
  if (busy) {
    $("pc-job-text").textContent = `${PC_STEP[j.step] || `Drawing your ${PC_NAME[j.kind]}:`}${j.step === "waiting" ? "" : " " + j.prompt}`;
    $("pc-job-bar").value = j.progress;
  }
  if (j && j.state === "failed" && pc.told !== j.id) { pc.told = j.id; if (j.error !== "Stopped.") ctProblem(j.error); }

  $("pc-none").hidden = !!s.made.length || busy || !s.ready[kind];
  $("pc-actions").hidden = !item;
  if (item) {
    $("pc-move").hidden = item.kind !== "image";
    $("pc-about").textContent = `${item.prompt} (${item.size.join(" × ")}, took ${item.seconds < 90 ? item.seconds + " seconds" : Math.round(item.seconds / 60) + " minutes"})`;
  }
  picShow(item);
  const key = JSON.stringify([s.made.map((m) => m.id), pc.at]);
  if (pc.strip !== key) {
    pc.strip = key;
    $("pc-strip").replaceChildren(...s.made.slice(0, 30).map((m) => {
      const b = el("button", "pc-pick", m.prompt);
      b.type = "button";
      b.setAttribute("aria-pressed", m.id === pc.at);
      b.onclick = () => { pc.at = m.id; picDraw(); };
      return b;
    }));
  }
}

async function picShow(item) {
  const id = item ? item.id : null;
  if (pc.shown === id) return;
  pc.shown = id;
  if (!item) return $("pc-stage").replaceChildren();
  const r = await api.pictures_data(id);
  if (pc.shown !== id) return;  // another was picked meanwhile
  if (!r.ok) return ctProblem(r.error);
  const v = el(item.kind === "video" ? "video" : "img");
  if (item.kind === "video") Object.assign(v, { controls: true, loop: true, autoplay: true, muted: true });
  else v.alt = item.prompt;
  v.setAttribute("aria-label", item.prompt);
  v.src = r.data;
  $("pc-stage").replaceChildren(v);
}

// The message box, when it's set to Picture or Video.
async function picSend() {
  const box = $("ct-input"), text = box.value.trim();
  if (!text) return;
  ctProblem("");
  picOpen(true);
  const from = !$("pc-from-label").hidden && $("pc-from").checked ? pc.at : null;
  const r = await api.pictures_make(pc.mode, text, $("pc-shape").value, from);
  if (!r.ok) return ctProblem(r.error);
  if (box.value.trim() === text) { box.value = ""; grow(); }
  picLoad();
}

function picWire() {
  $("ct-mode").onchange = () => picMode($("ct-mode").value);
  $("ct-pictures").onclick = () => { picMode("image"); sideOpen(false); $("ct-input").focus(); };
  $("pc-close").onclick = () => { picMode("chat"); picOpen(false); $("ct-input").focus(); };
  const act = async (call) => { const r = await call; if (!r.ok) ctProblem(r.error); picLoad(); };
  $("pc-get").onclick = () => act(api.pictures_install(pc.mode === "chat" ? "image" : pc.mode));
  $("pc-get-stop").onclick = $("pc-stop").onclick = () => act(api.pictures_stop());
  $("pc-folder").onclick = () => act(api.pictures_folder());
  $("pc-save").onclick = () => act(api.pictures_save(pc.at));
  $("pc-move").onclick = () => { picMode("video"); $("pc-from").checked = true; $("ct-input").focus(); };
  $("pc-delete").onclick = () => { if (confirm("Delete this? It can't be undone.")) act(api.pictures_delete(pc.at)); };
  setInterval(() => { if (pc.open && !$("chat-app").hidden) picLoad(); }, 1000);
}
window.addEventListener("pywebviewready", picWire);
