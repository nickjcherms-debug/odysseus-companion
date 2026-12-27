// Free web lookups for Morpheus: no account, no key, no cost. Wikipedia and DuckDuckGo's instant answers for
// facts; Openverse (openly licensed pictures, mature results left out) for images.
const UA = { "User-Agent": "Morpheus/1.0 (personal assistant; https://github.com/nickjcherms-debug/odysseus-companion)", Accept: "application/json" };
const get = async (url) => {
  const r = await fetch(url, { headers: UA });
  if (!r.ok) throw new Error(`${new URL(url).host} answered ${r.status}`);
  return r.json();
};
const firstSentences = (s, n = 3) => (String(s).match(/[^.!?]+[.!?]+(\s|$)/g) || [String(s)]).slice(0, n).join("").trim();

// { text, links: [{title, url}] } — text is short enough to say aloud.
export async function webSearch(query) {
  const q = String(query).trim().slice(0, 120);
  const [wiki, ddg] = await Promise.allSettled([
    get("https://en.wikipedia.org/w/rest.php/v1/search/page?limit=3&q=" + encodeURIComponent(q)),
    get("https://api.duckduckgo.com/?format=json&no_html=1&skip_disambig=1&q=" + encodeURIComponent(q)),
  ]);
  const links = [];
  let text = "";
  const d = ddg.status === "fulfilled" ? ddg.value : null;
  if (d?.Answer) text = String(d.Answer);
  else if (d?.AbstractText) {
    text = firstSentences(d.AbstractText);
    if (d.AbstractURL) links.push({ title: d.AbstractSource || "Source", url: d.AbstractURL });
  }
  const pages = wiki.status === "fulfilled" ? wiki.value?.pages || [] : [];
  if (!text && pages[0]) {
    const s = await get("https://en.wikipedia.org/api/rest_v1/page/summary/" + encodeURIComponent(pages[0].key)).catch(() => null);
    if (s?.extract) text = firstSentences(s.extract);
  }
  for (const p of pages) links.push({ title: `${p.title} (Wikipedia)`, url: "https://en.wikipedia.org/wiki/" + encodeURIComponent(p.key) });
  if (!text && !links.length) {
    if (wiki.status === "rejected" && ddg.status === "rejected") throw new Error("search isn't reachable right now");
    return { text: "", links: [] };
  }
  return { text, links: links.slice(0, 4) };
}

// [{ thumb, url, title, by }] — url is the picture's own page (credit and license are there).
export async function imageSearch(query, n = 8) {
  const q = String(query).trim().slice(0, 100);
  const r = await get(`https://api.openverse.org/v1/images/?mature=false&page_size=${n}&q=` + encodeURIComponent(q));
  return (r?.results || []).filter((x) => /^https:\/\//.test(x.thumbnail || x.url || "")).map((x) => ({
    thumb: x.thumbnail || x.url, url: /^https:\/\//.test(x.foreign_landing_url || "") ? x.foreign_landing_url : x.url,
    title: String(x.title || q).slice(0, 80), by: String(x.creator || "").slice(0, 60),
  }));
}
