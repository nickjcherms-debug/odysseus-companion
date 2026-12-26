"use strict";
// Turns a model's Markdown into page elements. Everything is made with createElement and textContent, so nothing a
// model, a tool or a repo writes can become HTML here.

// Top-level pieces. While an answer is being written only the last one changes, so the rest needn't be drawn again.
function mdBlocks(text) {
  const out = [];
  let run = [], code = null;
  const flush = () => { if (run.length) out.push({ type: "text", src: run.join("\n") }); run = []; };
  for (const line of text.replace(/\r\n?/g, "\n").split("\n")) {
    if (code) {
      const end = line.match(/^ {0,3}(`{3,}|~{3,})\s*$/);
      if (end && end[1][0] === code.mark[0] && end[1].length >= code.mark.length) {
        out.push({ type: "code", lang: code.lang, code: code.lines.join("\n"), closed: true });
        code = null;
      } else code.lines.push(line);
      continue;
    }
    const start = line.match(/^ {0,3}(`{3,}|~{3,})\s*([\w+#.-]*)[^`]*$/);
    if (start) { flush(); code = { mark: start[1], lang: start[2].toLowerCase(), lines: [] }; }
    else if (!line.trim()) flush();
    else run.push(line);
  }
  flush();
  if (code) out.push({ type: "code", lang: code.lang, code: code.lines.join("\n"), closed: false });
  return out;
}

function codeBlocks(text) { return mdBlocks(text).filter((b) => b.type === "code"); }

function mdLink(url, label) {
  if (!/^(https?:\/\/|mailto:)/i.test(url)) return document.createTextNode(label);
  const a = el("a");
  a.href = url;
  a.append(mdInline(label));
  a.onclick = (e) => { e.preventDefault(); api.open_link(a.href); };  // in the owner's browser, never in this window
  a.onauxclick = (e) => e.preventDefault();
  return a;
}

function mdInline(text) {
  const out = document.createDocumentFragment();
  const re = /(`+)([^`]+)\1|\*\*([^*\n]+)\*\*|\*([^*\s][^*\n]*)\*|\[([^\]\n]+)\]\(([^)\s]+)\)|(https?:\/\/[^\s<>()\]]+[^\s<>()\].,;:!?'"])/g;
  let at = 0;
  for (const m of text.matchAll(re)) {
    if (m.index > at) out.append(text.slice(at, m.index));
    if (m[2] !== undefined) out.append(el("code", "", m[2].trim()));
    else if (m[3] !== undefined) { const b = el("strong"); b.append(mdInline(m[3])); out.append(b); }
    else if (m[4] !== undefined) { const i = el("em"); i.append(mdInline(m[4])); out.append(i); }
    else if (m[5] !== undefined) out.append(mdLink(m[6], m[5]));
    else { const a = mdLink(m[7], ""); a.textContent = m[7]; out.append(a); }
    at = m.index + m[0].length;
  }
  out.append(text.slice(at));
  return out;
}

const MD_ITEM = /^(\s*)([-*+]|\d{1,9}[.)])\s+(.*)$/;
function mdList(lines) {
  const root = el("div"), stack = [{ indent: -1, node: root }];
  for (const line of lines) {
    const m = line.match(MD_ITEM);
    if (!m) { const li = stack.at(-1).last; if (li) li.append(" ", mdInline(line.trim())); continue; }
    const indent = m[1].replace(/\t/g, "    ").length, numbered = /\d/.test(m[2]);
    while (stack.length > 1 && indent < stack.at(-1).indent) stack.pop();
    if (indent > stack.at(-1).indent || stack.length === 1) {
      const list = el(numbered ? "ol" : "ul");
      if (numbered) list.start = parseInt(m[2], 10);
      (stack.at(-1).last || stack.at(-1).node).append(list);
      stack.push({ indent, node: list });
    }
    const top = stack.at(-1);
    top.last = el("li");
    const task = m[3].match(/^\[([ xX])\]\s+(.*)$/);
    if (task) top.last.append(task[1] === " " ? "☐ " : "☑ ");
    top.last.append(mdInline(task ? task[2] : m[3]));
    top.node.append(top.last);
  }
  return [...root.childNodes];
}

const mdCells = (line) => line.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
function mdTable(lines) {
  const wrap = el("div", "md-table"), table = el("table"), head = el("tr"), body = el("tbody"), thead = el("thead");
  wrap.tabIndex = 0;
  mdCells(lines[0]).forEach((c) => { const th = el("th"); th.scope = "col"; th.append(mdInline(c)); head.append(th); });
  lines.slice(2).forEach((l) => { const tr = el("tr"); mdCells(l).forEach((c) => { const td = el("td"); td.append(mdInline(c)); tr.append(td); }); body.append(tr); });
  thead.append(head);
  table.append(thead, body);
  wrap.append(table);
  return wrap;
}

function mdText(src, deep = 0) {
  const out = document.createDocumentFragment(), lines = src.split("\n");
  for (let i = 0; i < lines.length;) {
    const line = lines[i];
    const h = line.match(/^(#{1,6})\s+(.*?)\s*#*$/);
    const upTo = (stop) => { let j = i + 1; while (j < lines.length && !stop(lines[j])) j++; const got = lines.slice(i, j); i = j; return got; };
    if (h) { const e = el("h" + Math.min(6, h[1].length + 1)); e.append(mdInline(h[2])); out.append(e); i++; }
    else if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(line)) { out.append(el("hr")); i++; }
    else if (deep < 20 && /^\s*>/.test(line)) { const q = el("blockquote"); q.append(mdText(upTo((l) => !/^\s*>/.test(l)).map((l) => l.replace(/^\s*> ?/, "")).join("\n"), deep + 1)); out.append(q); }
    else if (MD_ITEM.test(line)) out.append(...mdList(upTo((l) => /^#{1,6}\s/.test(l))));
    else if (line.includes("|") && /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/.test(lines[i + 1] || "")) out.append(mdTable(upTo((l) => !l.includes("|"))));
    else {
      const p = el("p");
      upTo((l) => /^#{1,6}\s/.test(l) || MD_ITEM.test(l) || /^\s*>/.test(l)).forEach((l, n) => { if (n) p.append(el("br")); p.append(mdInline(l)); });
      out.append(p);
    }
  }
  return out;
}

function mdNode(b) {
  const box = el("div", "md-block");
  if (b.type === "text") { box.append(mdText(b.src)); return box; }
  const bar = el("div", "code-bar"), copy = el("button", "code-copy", "Copy"), pre = el("pre"), code = el("code", "", b.code);
  copy.type = "button";
  copy.onclick = async () => { await navigator.clipboard.writeText(code.textContent); copy.textContent = "Copied"; setTimeout(() => (copy.textContent = "Copy"), 1500); };
  bar.append(el("span", "", b.lang || "text"), copy);
  pre.tabIndex = 0;
  pre.append(code);
  box.classList.add("code");
  box.append(bar, pre);
  return box;
}

// Draws text into a box, redrawing only the pieces that changed since the last call.
function mdUpdate(box, text) {
  const blocks = mdBlocks(text), old = box._md || [];
  blocks.forEach((b, i) => {
    const was = old[i], now = box.childNodes[i];
    if (was && was.type === b.type && was.src === b.src && was.code === b.code && was.lang === b.lang) return;
    if (was && was.type === "code" && b.type === "code" && was.lang === b.lang && b.code.startsWith(was.code)) {
      now.querySelector("code").append(b.code.slice(was.code.length));  // a long block grows without being redrawn
      return;
    }
    const node = mdNode(b);
    if (now) now.replaceWith(node); else box.append(node);
  });
  while (box.childNodes.length > blocks.length) box.lastChild.remove();
  box._md = blocks;
}

function renderMarkdown(text) {
  const box = el("div", "md");
  mdUpdate(box, text);
  return box;
}
