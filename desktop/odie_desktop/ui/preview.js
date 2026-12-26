"use strict";
// The panel beside the chat. Pages a model wrote run in a sandboxed frame with no origin: they can't reach this page,
// its controls, Odysseus or the network, apart from script libraries on two CDNs. index.html's own policy stops the
// frame from sending itself to another address.
const CDN = "https://cdnjs.cloudflare.com https://cdn.jsdelivr.net";
const PV_POLICY = `default-src 'none'; script-src 'unsafe-inline' 'unsafe-eval' blob: ${CDN}; style-src 'unsafe-inline' ${CDN} https://fonts.googleapis.com; `
  + `font-src data: ${CDN} https://fonts.gstatic.com; img-src data: blob: ${CDN}; media-src data: blob:; connect-src data: blob: ${CDN}; `
  + "worker-src blob:; form-action 'none'; base-uri 'none'; webrtc 'block'";
const pv = { list: [], at: -1, closed: false, tab: "preview", drawn: null, chat: "" };

function previews(messages) {
  const found = [];
  for (const m of messages) if (m.role === "assistant") for (const b of codeBlocks(m.text)) {
    const full = /^\s*(<!doctype html|<html[\s>]|<svg[\s>])/i.test(b.code);
    if (!b.closed || !(full || (["html", "svg"].includes(b.lang) && b.code.split("\n").length >= 10))) continue;
    const title = b.code.match(/<title>([^<]{1,80})<\/title>/i);
    found.push({ version: found.length + 1, title: title ? title[1].trim() : "Preview", html: b.code });
  }
  return found;
}

function pvFrameHtml(html) {
  return `<!doctype html><meta http-equiv="Content-Security-Policy" content="${PV_POLICY}"><meta charset="utf-8">`
    + html.replace(/^\s*<!doctype[^>]*>/i, "");
}

function pvSync(chat, messages) {
  const list = previews(messages);
  if (chat !== pv.chat) Object.assign(pv, { chat, at: -1, closed: false, list: [], drawn: null, tab: "preview" });
  const grew = list.length > pv.list.length;
  pv.list = list;
  if (grew || pv.at >= list.length) pv.at = list.length - 1;
  pvDraw();
}

function pvDraw() {
  const p = pv.list[pv.at], show = !!p && !pv.closed;
  $("pv").hidden = !show;
  document.body.classList.toggle("with-preview", show);
  $("ct-show-preview").hidden = !p || show;
  if (!show) { $("pv-stage").replaceChildren(); pv.drawn = null; return; }
  $("pv-title").textContent = p.title;
  $("pv-version").textContent = `Version ${p.version} of ${pv.list.length}`;
  $("pv-older").disabled = pv.at === 0;
  $("pv-newer").disabled = pv.at === pv.list.length - 1;
  $("pv-tab-preview").setAttribute("aria-pressed", pv.tab === "preview");
  $("pv-tab-code").setAttribute("aria-pressed", pv.tab === "code");
  $("pv-stop").hidden = pv.tab !== "preview";
  $("pv-note").hidden = pv.tab !== "preview" || !/(src|href)\s*=\s*["']?https?:|url\(\s*["']?https?:/i.test(p.html.replace(new RegExp(CDN.replace(/[./]/g, "\\$&").replace(" ", "|"), "g"), ""));
  const key = pv.tab + p.html;
  if (pv.drawn === key) return;
  pv.drawn = key;
  if (pv.tab === "code") {
    const pre = el("pre", "pv-code", p.html);
    pre.tabIndex = 0;
    $("pv-stage").replaceChildren(pre);
    return;
  }
  const frame = el("iframe");
  frame.title = "Preview: " + p.title;
  frame.setAttribute("sandbox", "allow-scripts");
  frame.setAttribute("allow", "");
  frame.referrerPolicy = "no-referrer";
  frame.srcdoc = pvFrameHtml(p.html);
  $("pv-stage").replaceChildren(frame);
}

function pvWire() {
  const step = (n) => { pv.at += n; pvDraw(); };
  $("pv-older").onclick = () => step(-1);
  $("pv-newer").onclick = () => step(1);
  $("pv-tab-preview").onclick = () => { pv.tab = "preview"; pvDraw(); };
  $("pv-tab-code").onclick = () => { pv.tab = "code"; pvDraw(); };
  $("pv-stop").onclick = () => $("pv-stage").replaceChildren(el("p", "pv-stopped", "Stopped. Press Preview to run it again.")) || (pv.drawn = null);
  $("pv-close").onclick = () => { pv.closed = true; pvDraw(); $("ct-show-preview").focus(); };
  $("ct-show-preview").onclick = () => { pv.closed = false; pvDraw(); $("pv-close").focus(); };
  $("pv-open").onclick = () => api.preview_open(pv.list[pv.at].html);
}
