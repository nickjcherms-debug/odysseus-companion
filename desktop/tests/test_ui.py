"""The real page in a real browser, with a stand-in for the desktop app's controls."""
import http.server
import json
import os
import socket
import re
import threading
import time
from functools import partial
from pathlib import Path

import pytest

from odie_desktop.preview_guard import GUARD

sync_api = pytest.importorskip("playwright.sync_api")
UI = Path(__file__).resolve().parents[1] / "odie_desktop" / "ui"

STUB = """
window.calls = [];
window.world = { chats: [{id:'a',name:'Card table',updated:'2'},{id:'b',name:'Lobby',updated:'1'}], live: {}, sendError: null, jobs: [],
  history: {a:[{id:'1',role:'user',text:'hi',steps:[],ask:null},{id:'2',role:'assistant',text:'Hello **there**',steps:[],ask:null}], b:[]},
  models: [{endpoint_id:'o',endpoint:'Ollama',model:'small',local:true},{endpoint_id:'c',endpoint:'Copilot',model:'big',local:false}] };
world.pics = {folder:'D:\\\\Morph',free:2e11,need:{image:9e9,video:17.4e9},ready:{image:true,video:false},download:null,job:null,made:[{id:'p1',kind:'image',prompt:'a moon',size:[1024,1024],seconds:12,when:1}]};
window.fns = {
  preview_guard: () => world.unsealed ? {ok:false,data:""} : {ok:true,data:GUARD},
  vault_load: () => ({ok:true,paused:false,pin:'auto',spent_usd:0,providers:{}}), family_load: () => ({ok:false}), widgets_load: () => ({ok:false}),
  chat_list: () => ({ok:true,data:world.chats}), chat_models: () => ({ok:true,data:world.models}),
  chat_open: (id) => ({ok:true,data:{id,name:(world.chats.find(c=>c.id===id)||{}).name||'New one',messages:structuredClone(world.history[id]||[]),live:world.live[id]||null}}),
  chat_send: (id,text) => { if (world.sendError) return {ok:false,error:world.sendError};
     id = id || 'n'; (world.history[id] = world.history[id] || []).push({id:'u',role:'user',text,steps:[],ask:null});
     world.live[id] = {text:'',steps:[],ask:null,seq:0}; return {ok:true,data:{id}}; },
  chat_search: () => ({ok:true,data:[{id:'b',name:'Lobby',snippet:'found it'}]}),
  studio_load: () => ({ok:true,status:{ready:true,detail:'Ready.'},progress:'',error:'',linked:true,named:[{label:'Run a Studio project',name:'mcp__ab__studio_run'}],installed:[],jobs:world.jobs,models:{}}),
  pictures_load: () => ({ok:true,data:structuredClone(world.pics)}), pictures_data: (id) => ({ok:true,data:'data:image/svg+xml,<svg xmlns="http://www.w3.org/2000/svg" width="400" height="300"><rect width="400" height="300" fill="teal"/></svg>#'+id}),
  pictures_make: () => { world.pics.job = {id:'p2',kind:'image',prompt:'a neon moon',state:'working',step:'loading_flux',progress:.3,error:''}; return {ok:true,data:'p2'}; },
  odie_status: () => ({signed_in:false,signing_in:false,bridge:'off',url:'',device:{busy:'',message:'',ok:true}}),
  status: () => ({server:{running:true,port:7000},version:{git:true,short:'abc',branch:'dev',date:'d'},updates:{},settings:{},autostart:false,busy:'',relay:{state:'off',devices:[],online_phones:[],events:[]}}),
};
window.pywebview = { api: new Proxy({}, { get: (_, n) => async (...a) => { calls.push([n, ...a]); return fns[n] ? fns[n](...a) : {ok:true}; } }) };
window.feed = (chat, events) => { let s = (world.live[chat] || {seq:0}).seq; for (const e of events) chatEvent({chat, seq: ++s, ...e}); if (world.live[chat]) world.live[chat].seq = s; };
window.finish = (chat, text, error='', ask=null) => { delete world.live[chat]; if (text !== null) world.history[chat].push({id:'z'+Math.random(),role:'assistant',text,steps:[],ask}); chatEvent({chat, seq:1e9, kind:'done', error}); };
addEventListener('load', () => dispatchEvent(new Event('pywebviewready')));
"""


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


@pytest.fixture(scope="module")
def site():
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=str(UI)))
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{s.server_port}/index.html"
    s.shutdown()


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        b = p.chromium.launch(channel=os.environ.get("ODIE_UI_BROWSER"), args=["--site-per-process"])  # as app.py asks of WebView2
        yield b
        b.close()


@pytest.fixture
def page(browser, site):
    ctx = browser.new_context(viewport={"width": 1440, "height": 900})
    ctx.set_default_timeout(6000)
    pg = ctx.new_page()
    pg.problems = []
    pg.on("pageerror", lambda e: pg.problems.append(str(e)))
    pg.add_init_script(GUARD)  # as preview_guard.attach does in WebView2
    pg.add_init_script(f"if (window === top) {{ const GUARD = {json.dumps(GUARD)}; {STUB} }}")
    pg.goto(site)
    pg.wait_for_selector("#ct-chats button")
    yield pg
    assert pg.problems == []
    ctx.close()


def sent(page, name):
    return [c[1:] for c in page.evaluate("calls") if c[0] == name]


def say(page, text="make it"):
    page.fill("#ct-input", text)
    page.press("#ct-input", "Enter")
    page.wait_for_selector("#ct-stop:visible")


# ---- the chat ------------------------------------------------------------------------------------------
def test_opens_ready_to_type(page):
    assert page.inner_text("#ct-hello h2") == "What are we making?"
    assert page.evaluate("document.activeElement.id") == "ct-input"
    assert page.locator(".starter").all_inner_texts() == ["Web page", "Image or logo", "3D model", "Game or engine", "Turn a GitHub repo into a skill"]
    page.click("text=3D model")
    assert page.input_value("#ct-input").startswith("Make a 3D scene") and sent(page, "chat_send") == []
    page.click("text=Turn a GitHub repo into a skill")
    assert page.is_visible("#page-studio") and page.evaluate("document.activeElement.id") == "studio-url"
    page.click("#back-to-chat")
    assert page.input_value("#ct-input").startswith("Make a 3D scene")


def test_enter_sends_and_the_answer_streams_in(page):
    page.press("#ct-input", "Enter")
    assert sent(page, "chat_send") == []
    page.type("#ct-input", "one")
    page.press("#ct-input", "Shift+Enter")
    page.type("#ct-input", "two")
    page.press("#ct-input", "Enter")
    page.wait_for_selector("#ct-stop:visible")
    assert sent(page, "chat_send") == [[None, "one\ntwo", "o", "small", True]]
    page.evaluate("feed('n', [{kind:'start'},{kind:'text',text:'Hel'},{kind:'text',text:'lo **you**'}])")
    page.wait_for_selector(".msg.assistant strong:text('you')")
    page.click("#ct-stop")
    assert sent(page, "chat_stop") == [["n"]]
    page.evaluate("finish('n', 'Hello **you**')")
    page.wait_for_selector("#ct-send:visible")
    assert page.locator(".msg.assistant").all_inner_texts() == ["Hello you"]
    assert page.locator(".msg.user").count() == 1
    assert page.inner_text("#ct-said") == "Morpheus answered. Hello **you**"


def test_a_failed_send_keeps_the_words(page):
    page.evaluate("world.sendError = \"Odysseus isn't running. Start it under Settings, then send again.\"")
    page.fill("#ct-input", "precious words")
    page.press("#ct-input", "Enter")
    page.wait_for_selector("#ct-start:visible")
    assert page.input_value("#ct-input") == "precious words" and page.locator(".msg").count() == 0


def test_answers_never_land_in_another_chat(page):
    page.click("text=Card table")
    page.wait_for_selector(".msg.user")
    say(page)
    page.evaluate("feed('a', [{kind:'text',text:'for A '}])")
    page.click("text=Lobby")
    page.wait_for_function("document.querySelector('#ct-title').textContent === 'Lobby'")
    page.evaluate("feed('a', [{kind:'text',text:'more A'}])")
    page.wait_for_timeout(100)
    assert page.locator(".msg.assistant").count() == 0 and page.is_visible("#ct-send")
    page.evaluate("world.live.a.text = 'for A more A'")
    page.click("#ct-chats button:has-text('Card table')")
    page.wait_for_selector("text=for A more A")
    assert page.is_visible("#ct-stop")


def test_long_answers_stay_quick_and_leave_scrolling_alone(page):
    say(page)
    took = page.evaluate("""async () => { const t = performance.now();
      for (let i = 0; i < 5000; i++) { feed('n', [{kind:'text', text: i % 50 ? 'word ' : '\\n\\nnew paragraph '}]); if (i % 100 === 0) await new Promise(requestAnimationFrame); }
      await new Promise(requestAnimationFrame); return performance.now() - t; }""")
    assert took < 4000, took
    assert page.evaluate("ct.stick")
    page.evaluate("document.querySelector('#ct-scroll').scrollTop = 0")
    page.wait_for_selector("#ct-latest:visible")
    page.evaluate("feed('n', [{kind:'text', text:' and more'}])")
    page.wait_for_timeout(100)
    assert page.evaluate("document.querySelector('#ct-scroll').scrollTop") == 0
    page.click("#ct-latest")
    assert page.evaluate("ct.stick")


def test_a_long_code_block_grows_without_being_redrawn(page):
    say(page)
    page.evaluate("feed('n', [{kind:'text', text:'```js\\nfirst\\n'}])")
    page.wait_for_selector(".md-block.code")
    page.evaluate("document.querySelector('.md-block.code').mark = 1; feed('n', [{kind:'text', text:'second\\n'}])")
    page.wait_for_function("document.querySelector('.md-block.code code').textContent.includes('second')")
    assert page.evaluate("document.querySelector('.md-block.code').mark") == 1


def test_every_old_page_opens_and_back_returns_to_the_chat(page):
    page.click("text=Card table")
    page.wait_for_selector(".msg.user")
    page.click("#ct-settings")
    for name in page.eval_on_selector_all(".nav[data-page]", "b => b.map(x => x.dataset.page)"):
        page.click(f".nav[data-page={name}]")
        assert page.is_visible("#page-" + name)
    page.click("#back-to-chat")
    assert page.is_visible("text=Hello there")


def test_model_choice_says_what_costs_money(page):
    assert page.eval_on_selector_all("#ct-model optgroup", "g => g.map(x => x.label)") == ["This PC, free", "Other services, may cost money"]
    assert not page.is_visible("#ct-cost")
    page.select_option("#ct-model", label="big (Copilot)")
    assert "cap doesn't cover it" in page.inner_text("#ct-cost")


def test_search_rename_delete(page):
    page.fill("#ct-search", "found")
    page.wait_for_selector("text=found it")
    page.click("#ct-chats button")
    page.click("#ct-rename")
    page.fill("#rn-name", "Better name")
    page.press("#rn-name", "Enter")
    page.wait_for_function("document.querySelector('#ct-title').textContent === 'Better name'")
    page.on("dialog", lambda d: d.accept())
    page.click("#ct-delete")
    page.wait_for_selector("#ct-hello:visible")
    assert sent(page, "chat_rename") == [["b", "Better name"]] and sent(page, "chat_delete") == [["b"]]


def test_chats_can_be_managed_from_the_list(page):
    page.on("dialog", lambda d: d.accept())
    page.evaluate("""void (fns.chat_delete = (id) => { world.chats = world.chats.filter(c => c.id !== id); return {ok:true}; });
      void (fns.chat_delete_all = () => { world.chats = world.chats.slice(0, 1); return {ok:true,data:{left:1,why:'Unstar it first.'}}; });""")
    page.click("text=Card table")
    page.wait_for_selector(".msg.user")
    page.hover("#ct-chats li:nth-child(2)")
    page.click("[aria-label='Options for Lobby']")
    if os.environ.get("ODIE_SHOT"):
        page.screenshot(path=os.environ["ODIE_SHOT"] + ".chats.png")
    page.click("[aria-label='Rename Lobby']")
    page.fill("#rn-name", "Hall")
    page.press("#rn-name", "Enter")
    page.wait_for_selector("#rename", state="hidden")
    assert sent(page, "chat_rename") == [["b", "Hall"]] and page.inner_text("#ct-title") == "Card table"
    page.hover("#ct-chats li:nth-child(2)")
    page.click("[aria-label='Options for Lobby']")
    page.click("[aria-label='Delete Lobby']")
    page.wait_for_selector("[aria-label='Options for Lobby']", state="detached")
    assert sent(page, "chat_delete") == [["b"]] and page.is_visible(".msg.user")  # the open chat stays open
    page.click("#ct-delete-all")
    page.wait_for_selector("text=1 not deleted. Unstar it first.")
    assert page.is_visible("#ct-hello") and len(sent(page, "chat_delete_all")) == 1


def test_finished_studio_notices_can_be_cleared(page):
    page.evaluate("""const j = (id, state, title) => ({id,kind:'install',title,details:'d',state,edit:null,result:{error:'no'},pc_only:false,choices:[]});
      world.jobs = [j('w','waiting','Asking'), j('f','failed','Broken')]; void (fns.studio_clear = () => { world.jobs = world.jobs.slice(0, 1); return {ok:true}; });""")
    page.click("#ct-settings")
    page.click(".nav[data-page=studio]")
    page.click("#studio-clear")
    page.wait_for_selector("#studio-cards h2:text('Broken')", state="detached")
    assert page.is_visible("#studio-cards h2:text('Asking')") and not page.is_visible("#studio-clear")


@pytest.mark.parametrize("size", ["normal", "xlarge"])
def test_small_window(page, size):
    page.set_viewport_size({"width": 760, "height": 600})
    page.evaluate(f"applyTextSize('{size}')")
    page.wait_for_timeout(150)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    page.locator("#ct-send").scroll_into_view_if_needed()
    page.fill("#ct-input", "x")
    page.click("#ct-menu")
    page.click("#ct-chats button >> nth=0")
    page.wait_for_selector(".msg.user")
    box = page.locator("#ct-send").bounding_box()
    assert box["y"] + box["height"] <= 600 and box["x"] + box["width"] <= 760


# ---- Markdown -----------------------------------------------------------------------------------------------
def render(page, text):
    page.evaluate("t => { document.querySelector('#out')?.remove(); const b = renderMarkdown(t); b.id = 'out'; document.body.append(b); }", text)


def test_markdown(page):
    render(page, "# Big\nsome *soft* `code`\n\n1. one\n   - in\n2. two\n\n| a | b |\n|---|---|\n| 1 | **2** |\n\n> said\n\n~~~py\nx = 1\n~~~\n\n[site](https://a.b/c) https://d.e/f.")
    q = lambda s: page.locator("#out " + s)
    assert q("h2").inner_text() == "Big" and q("em").inner_text() == "soft" and q("p code").inner_text() == "code"
    assert q("ol > li").count() == 2 and q("ol ul li").inner_text() == "in" and q("td strong").inner_text() == "2"
    assert q("blockquote").inner_text() == "said" and q("pre").inner_text() == "x = 1"
    assert q("a").all_inner_texts() == ["site", "https://d.e/f"]
    page.evaluate("document.querySelector('#out a').click()")
    assert sent(page, "open_link") == [["https://a.b/c"]] and "index.html" in page.url


@pytest.mark.parametrize("bad", ["<img src=x onerror=window.pwned=1>", "<script>window.pwned=1</script>", "[x](javascript:window.pwned=1)",
                                 "[x](data:text/html,<script>)", "<a href=javascript:1>x</a>", "```<img src=x onerror=window.pwned=1>\nx\n```",
                                 "| <img src=x onerror=window.pwned=1> |\n|---|", "[<img src=x>](https://a.b)"])
def test_nothing_in_an_answer_becomes_html(page, bad):
    render(page, bad)
    page.wait_for_timeout(50)
    assert page.evaluate("window.pwned") is None
    assert page.locator("#out img, #out script, #out a:not([href^='https:'])").count() == 0


def test_markdown_does_not_hang_on_odd_text(page):
    took = page.evaluate("() => { const t = performance.now(); for (const s of ['*'.repeat(20000), '['.repeat(20000), '`'.repeat(20001), '|-'.repeat(9000), '- '.repeat(9000), 'a|b\\n' + '-|'.repeat(9000) + 'x']) renderMarkdown(s); return performance.now() - t; }")
    assert took < 2500, took


# ---- steps and approvals -----------------------------------------------------------------------------------------
def step(i, name, state, **k):
    return {"kind": "step", "step": {"id": str(i), "name": name, "state": state, "summary": "", "output": "", **k}}


def test_steps_fold_into_one_line(page):
    say(page)
    feed = [step(1, "read_file", "running"), step(1, "read_file", "done"), step(2, "read_file", "done"), step(3, "mcp__ab12__studio_run", "running")]
    page.evaluate("e => feed('n', e)", feed)
    page.wait_for_selector("summary:text('Working: studio run…')")
    page.evaluate("e => feed('n', e)", [step(3, "mcp__ab12__studio_run", "failed", output="<b>no</b>")])
    page.wait_for_selector("summary:text(\"Read 2 files, ran 1 Studio command. 1 didn't work\")")
    page.click(".steps-fold summary")
    assert page.inner_text(".step.failed pre") == "<b>no</b>"


ASK = {"kind": "tool_approval", "approval_id": "A1", "question": "Allow this task to continue?", "description": "Needs you.",
       "action": {"tool": "write_file", "content": "<i>all of it</i>"},
       "options": [{"label": "Allow for this task", "value": "approve_task"}, {"label": "Deny", "value": "deny"}]}


def test_permission_cards_use_odysseus_words_and_one_click(page):
    say(page)
    page.evaluate("ask => finish('n', '', '', ask)", ASK)
    page.wait_for_selector(".ask h2:text('Allow this task to continue?')")
    assert page.inner_text(".ask pre") == "<i>all of it</i>"
    page.evaluate("() => { const b = document.querySelector('.ask button'); b.click(); b.click(); }")
    page.wait_for_timeout(100)
    assert sent(page, "chat_answer") == [["n", "A1", "approve_task"]]


def test_a_refused_approval_keeps_the_card(page):
    say(page)
    page.evaluate("ask => { fns.chat_answer = () => ({ok:false,error:'Sign in to Odysseus as the admin (Open chat), then try again.'}); finish('n', '', '', ask); }", ASK)
    page.click(".ask button >> nth=0")
    page.wait_for_selector(".ask-problem:text('Sign in to Odysseus as the admin')")
    assert page.is_enabled(".ask button >> nth=0")


def test_plain_questions_send_the_choice(page):
    say(page)
    page.evaluate("finish('n', 'Which?', '', {question:'Which?', options:[{label:'Red'},{label:'Blue'}]})")
    page.click(".ask button:text('Blue')")
    page.wait_for_function("calls.filter(c => c[0] === 'chat_send').length === 2")
    assert sent(page, "chat_send")[1][:2] == ["n", "Blue"]


def test_pictures(page):
    page.click("#ct-pictures")
    page.wait_for_selector("#pc-stage img")
    assert page.is_visible("text=1024 × 1024, took 12 seconds") and not page.is_visible("#ct-model") and not page.is_visible("#ct-named")
    page.evaluate("chatStudio([], [{label:'Run a Studio project',name:'x'}])")
    assert not page.is_visible("#ct-named")
    page.set_viewport_size({"width": 760, "height": 600})
    box, panel = page.locator("#ct-form").bounding_box(), page.locator("#pics").bounding_box()
    assert panel["y"] + panel["height"] <= box["y"] and box["y"] + box["height"] <= 600  # room to type under the panel
    page.set_viewport_size({"width": 1440, "height": 900})
    page.fill("#ct-input", "a neon moon")
    page.check("#pc-from")
    page.select_option("#pc-shape", "wide")
    page.press("#ct-input", "Enter")
    page.wait_for_selector("text=Loading the picture model: a neon moon")
    assert sent(page, "pictures_make") == [["image", "a neon moon", "wide", "p1"]] and sent(page, "chat_send") == []
    assert page.input_value("#ct-input") == ""
    page.evaluate("world.pics.job = {...world.pics.job, state:'done'}; world.pics.made.unshift({id:'p2',kind:'image',prompt:'a neon moon',size:[1344,768],seconds:9,when:2}); 1")
    page.wait_for_selector("text=1344 × 768, took 9 seconds")  # the new one is shown by itself
    page.click("#pc-move")
    page.wait_for_selector("#pc-setup:visible")
    assert "17 GB download" in page.inner_text("#pc-setup-text") and page.is_checked("#pc-from")
    page.click("#pc-get")
    assert sent(page, "pictures_install") == [["video"]]
    page.evaluate("world.pics.download = {kind:'video',done:4.2e9,total:17.4e9,error:''}; 1")
    page.wait_for_selector("text=4.2 of 17 GB")
    page.evaluate("world.pics.job = {...world.pics.job, id:'p3', state:'failed', error:'The graphics card ran out of memory.'}; 1")
    page.wait_for_selector("#ct-problem:has-text('ran out of memory')")
    page.click("#pc-close")
    assert page.is_visible("#ct-model") and not page.is_visible("#pics")
    page.fill("#ct-input", "back to talking")
    page.press("#ct-input", "Enter")
    assert len(sent(page, "chat_send")) == 1


def test_naming_a_studio_tool_is_written_in_the_message(page):
    page.wait_for_selector("#ct-named:visible")
    page.fill("#ct-input", "Resize the logo")
    page.select_option("#ct-named", label="Run a Studio project")
    assert page.input_value("#ct-input") == "Resize the logo\nUse mcp__ab__studio_run to "
    assert page.input_value("#ct-named") == "" and sent(page, "chat_send") == []
    page.click("label:has(#ct-tools)")
    assert not page.is_visible("#ct-named")


def test_studio_cards_show_in_the_chat_and_go_when_decided_elsewhere(page):
    page.evaluate("world.jobs = [{id:'j1',kind:'paid',title:'Ask Claude for up to $0.17',details:'everything',state:'waiting',edit:null,result:{},pc_only:false}]")
    page.wait_for_selector("#ct-studio h2:text('Ask Claude for up to $0.17')")
    page.click("#ct-studio button:text('Approve')")
    assert sent(page, "studio_decide") == [["j1", True, None, None]]
    page.evaluate("world.jobs = []")
    page.wait_for_selector("#ct-studio h2", state="detached")


def test_a_repo_with_several_tools_offers_some_or_all(page):
    page.evaluate("""fns.studio_choice = (id, n) => ({ok:true,data:'<b>text</b> ' + n});
      world.jobs = [{id:'m1',kind:'install_many',title:'Install tools from o/r',details:'about',state:'waiting',edit:null,result:{},pc_only:false,
        choices:[{name:'alpha',about:'skill. One'},{name:'beta',about:'connector. Two'},{name:'gamma',about:'skill. Three'}]}]""")
    card = page.locator("#ct-studio .card")
    card.locator("h2").wait_for()
    assert card.locator("button:text('Install selected')").is_disabled() and card.locator("button:text-is('Approve')").count() == 0
    card.get_by_role("checkbox", name="beta").check()
    card.locator("summary").nth(2).click()
    card.locator("pre:text('<b>text</b> 2')").wait_for()
    if os.environ.get("ODIE_SHOT"):
        page.screenshot(path=os.environ["ODIE_SHOT"])
    page.wait_for_timeout(2500)  # a refresh keeps what's ticked
    card.locator("button:text('Install 1 selected')").click()
    page.evaluate("world.jobs = [{...world.jobs[0], id:'m2'}]")
    page.wait_for_function("document.querySelector('#ct-studio h2')?.id === 'chat-job-m2'")
    card.locator("button:text('Install all 3')").click()
    assert sent(page, "studio_decide") == [["m1", True, None, [1]], ["m2", True, None, None]]


def test_several_repo_links_are_read_and_failed_ones_stay(page):
    page.evaluate("void (fns.studio_add = (u) => u.endsWith('bad') ? {ok:false,error:'Not there.'} : {ok:true})")
    page.click("#ct-settings")
    page.click(".nav[data-page=studio]")
    page.fill("#studio-url", "https://github.com/o/a\nhttps://github.com/o/bad\n\nhttps://github.com/o/c")
    page.click("#studio-add")
    page.wait_for_selector("#studio-add-error:has-text('Not there.')")
    assert [c[0][-1] for c in sent(page, "studio_add")] == ["a", "d", "c"] and page.input_value("#studio-url") == "https://github.com/o/bad"


# ---- the preview ----------------------------------------------------------------------------------------------------
def page_block(body, title="Test page"):
    return f"Here:\n\n```html\n<!DOCTYPE html>\n<html><head><title>{title}</title></head><body>{body}</body></html>\n```\n"


def show(page, body):
    say(page, "p")
    page.evaluate("t => finish('n', t)", page_block(body))
    page.wait_for_selector("#pv iframe")
    return next(f for f in page.frames if f != page.main_frame)


def test_preview_opens_steps_and_stays_closed(page):
    say(page)
    page.evaluate("t => feed('n', [{kind:'text', text:t}])", page_block("<h1>one</h1>")[:-6])
    page.wait_for_timeout(100)
    assert not page.is_visible("#pv")  # not before the block is finished
    page.evaluate("feed('n', [{kind:'text', text:'\\n```\\n'}])")
    page.wait_for_selector("#pv iframe")
    page.evaluate("t => finish('n', t)", page_block("<h1>one</h1>"))
    assert page.frame_locator("#pv iframe").locator("h1").inner_text() == "one"
    say(page, "again")
    page.evaluate("t => finish('n', t)", page_block("<h1>two</h1>"))
    page.wait_for_selector("#pv-version:text('Version 2 of 2')")
    page.click("#pv-older")
    assert page.frame_locator("#pv iframe").locator("h1").inner_text() == "one"
    page.click("#pv-tab-code")
    assert "<h1>one</h1>" in page.inner_text(".pv-code")
    page.once("dialog", lambda d: d.accept())
    page.click("#pv-open")
    assert "<h1>one</h1>" in sent(page, "preview_open")[0][0]
    page.click("#pv-close")
    say(page, "third")
    page.evaluate("t => finish('n', t)", page_block("<h1>three</h1>"))
    page.wait_for_selector("#ct-send:visible")
    assert not page.is_visible("#pv") and page.is_visible("#ct-show-preview")


def test_preview_cannot_reach_anything(page, browser):
    hits = []

    class Trap(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            self.send_response(200)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
        do_POST = do_GET

        def log_message(self, *a):
            pass
    trap = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Trap)
    threading.Thread(target=trap.serve_forever, daemon=True).start()
    T = f"http://127.0.0.1:{trap.server_port}"
    frame = show(page, """<script>
      window.got = {}; const t = async (n, f) => { try { got[n] = String(await f()); } catch (e) { got[n] = 'blocked'; } };
      const T = '%s';
      t('api', () => parent.api.status); t('doc', () => parent.document.title); t('top', () => top.document.title); t('storage', () => localStorage.length);
      t('cookie', () => document.cookie = 'a=1'); t('bridge', () => window.pywebview.api); t('fetch', () => fetch(T + '/fetch', {mode:'no-cors'}));
      t('beacon', () => navigator.sendBeacon(T + '/beacon', 'x')); t('xhr', () => { const x = new XMLHttpRequest(); x.open('GET', T + '/xhr', false); x.send(); return 'sent'; });
      t('toplocation', () => { top.location = T + '/top'; return 'moved'; });
      t('ws', () => new Promise((ok, no) => { const w = new WebSocket(T.replace('http', 'ws') + '/ws'); w.onopen = ok; w.onerror = no; }));
      window.open(T + '/open');
      const add = (tag, o) => document.body.append(Object.assign(document.createElement(tag), o));
      add('img', {src: T + '/img'}); add('script', {src: T + '/script'}); add('iframe', {src: T + '/iframe'}); add('link', {rel: 'stylesheet', href: T + '/css'});
      const f = Object.assign(document.createElement('form'), {action: T + '/form', method: 'post'}); document.body.append(f); f.submit();
      const m = Object.assign(document.createElement('meta'), {httpEquiv: 'Content-Security-Policy', content: "default-src *"}); document.head.append(m);
      setTimeout(() => t('after', () => fetch(T + '/after', {mode:'no-cors'})), 100);
    </script>""" % T)
    page.wait_for_timeout(1200)
    got = frame.evaluate("got")
    assert got.pop("beacon") in ("true", "false", "blocked")  # says it's queued either way; hits below tells
    assert set(got.values()) == {"blocked"} and len(got) >= 10, got
    # Sending itself away is the one thing a sandbox alone allows.
    frame.evaluate(f"setTimeout(() => {{ location.href = '{T}/leave?secret=1'; }}, 0)")
    page.wait_for_timeout(800)
    assert hits == []
    assert "index.html" in page.url and len(page.context.pages) == 1
    trap.shutdown()


RTC = """(w)=>{const p=new w.RTCPeerConnection({iceServers:[{urls:'stun:127.0.0.1:@U'},{urls:'turn:127.0.0.1:@T?transport=tcp',username:'u',credential:'c'}]});
p.createDataChannel('x');p.createOffer().then(o=>p.setLocalDescription(o));w.kept=p}"""
FRAMES = {
    "itself": "<script>(RTC)(window)</script>",
    "a frame": "<iframe srcdoc=\"<script>(RTC)(window)</script>\"></iframe>",
    "an empty frame": "<iframe id=f></iframe><script>(RTC)(f.contentWindow)</script>",
    "a script address": "<iframe src=\"javascript:(RTC)(window)\"></iframe>",
    "a frame made later": "<script>const g=document.createElement('iframe');g.srcdoc='<script>('+`RTC`+')(window)<\\/script>';document.documentElement.append(g)</script>",
}


def trap():
    """A listener that notes whatever reaches it. Returns its notes and a function that aims a page at it."""
    hits, kept = [], []
    udp, tcp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM), socket.socket()
    for s in (udp, tcp):
        s.bind(("0.0.0.0", 0))
    tcp.listen(50)
    threading.Thread(target=lambda: [hits.append("udp") for _ in iter(lambda: udp.recvfrom(999), None)], daemon=True).start()
    threading.Thread(target=lambda: [(kept.append(c), hits.append("tcp")) for c in iter(tcp.accept, None)], daemon=True).start()
    return hits, lambda html: (html.replace("RTC)", RTC + ")").replace("`RTC`", "`" + RTC + "`")
                               .replace("@U", str(udp.getsockname()[1])).replace("@T", str(tcp.getsockname()[1])))


def test_preview_cannot_use_webrtc(page):
    works, at_works = trap()
    page.evaluate(at_works("(RTC)(window)"))
    page.wait_for_timeout(2000)
    assert "tcp" in works  # a page that isn't sealed does get out
    page.evaluate("() => { try { pvFrame(''); } catch (e) { return; } throw new Error('made an unguarded frame'); }")
    page.evaluate("pvSeal()")
    hits, aimed = trap()  # its own listener, so nothing late from the check above counts
    for name, html in FRAMES.items():
        page.evaluate("h => document.body.append(pvFrame(h))", aimed(html))
        page.wait_for_timeout(2000)
        assert hits == [], name
    assert page.problems and all("not a constructor" in p or "cross-origin" in p for p in page.problems)  # the pages ran and found nothing to use
    page.problems.clear()


def test_the_guard_inside_the_page_holds_on_its_own(browser, site):
    """The browser's own guard can attach late. The page itself must not depend on it."""
    ctx = browser.new_context()
    pg = ctx.new_page()
    pg.add_init_script(f"if (window === top) {{ const GUARD = {json.dumps(GUARD)}; {STUB} }}")  # no browser guard at all
    pg.goto(site)
    pg.wait_for_selector("#ct-chats button")
    pg.evaluate("pvSeal()")
    hits, aimed = trap()
    for _ in range(4):
        pg.evaluate("h => document.body.append(pvFrame(h))", aimed(FRAMES["itself"]))
        pg.wait_for_timeout(1000)
    assert hits == []
    ctx.close()


def test_nothing_is_previewed_if_it_cannot_be_sealed(page):
    page.evaluate("world.unsealed = true; 1")
    say(page, "p")
    page.evaluate("t => finish('n', t)", page_block("<h1>one</h1>"))
    page.wait_for_selector("#pv-stage :text(\"won't run\")")
    assert page.locator("#pv iframe").count() == 0


def test_open_in_browser_asks_first(page):
    say(page, "p")
    page.evaluate("t => finish('n', t)", page_block("<h1>one</h1>"))
    page.once("dialog", lambda d: d.dismiss())
    page.click("#pv-open")
    assert sent(page, "preview_open") == []
    page.once("dialog", lambda d: d.accept())
    page.click("#pv-open")
    assert len(sent(page, "preview_open")) == 1


def test_starting_odysseus_from_the_chat_loads_it(page):
    page.evaluate("""() => { const real = fns.chat_list; window.up = false;
        fns.chat_list = () => up ? real() : {ok:false, error:"Odysseus isn't running. Start it"}; loadChats(); }""")
    page.click("#ct-start")
    page.wait_for_selector("text=This can take a minute")
    page.wait_for_timeout(2500)
    assert page.is_visible("text=This can take a minute")
    page.evaluate("up = true")
    page.wait_for_selector("#ct-problem", state="hidden")


def test_a_reloaded_page_gets_the_whole_running_answer(page):
    page.evaluate("""() => { world.live.b = {text:'The whole beginning. And the tail', steps:[], ask:null, seq:9};
        chatEvent({chat:'b', seq:9, kind:'text', text:'And the tail'}); }""")
    page.click("text=Lobby")
    page.wait_for_selector("text=The whole beginning. And the tail")


def test_an_answer_ending_while_the_chat_opens_does_not_come_back(page):
    page.evaluate("""() => { const real = fns.chat_open; world.live.b = {text:'half', steps:[], ask:null, seq:3}; let first = true;
        fns.chat_open = async (id) => { const r = real(id); if (first) { first = false; await new Promise((ok) => setTimeout(ok, 300)); } return r; }; }""")
    page.click("text=Lobby")
    page.evaluate("finish('b', 'All of it')")
    page.wait_for_selector("text=All of it")
    assert page.is_visible("#ct-send") and not page.is_visible("#ct-stop")


def test_an_interrupted_answer_stays_on_screen(page):
    say(page, "p")
    page.evaluate("feed('n', [{kind:'text', text:'Half an ans'}]); finish('n', null, 'Odysseus stopped partway')")
    page.wait_for_selector("text=stopped partway")
    assert page.is_visible("text=Half an ans")


def test_typing_during_a_failed_send_loses_nothing(page):
    page.evaluate("fns.chat_send = () => new Promise((ok) => setTimeout(() => ok({ok:false, error:'no'}), 300))")
    page.fill("#ct-input", "first")
    page.press("#ct-input", "Enter")
    page.fill("#ct-input", "p.s.")
    page.wait_for_selector("#ct-problem:visible")
    assert page.input_value("#ct-input") == "first\np.s."


def test_absurd_quoting_still_draws(page):
    page.evaluate("world.history.b = [{id:'q',role:'assistant',text:'>'.repeat(20000)+' deep\\n\\nafter',steps:[],ask:null}]; 1")
    page.click("text=Lobby")
    page.wait_for_selector("p:text-is('after')")


def test_preview_with_an_endless_loop_leaves_the_chat_usable(page):
    say(page, "p")
    page.evaluate("t => finish('n', t)", page_block("<script>while(true){}</script>"))
    page.wait_for_selector("#pv iframe")
    t = time.time()
    page.fill("#ct-input", "still here")
    page.click("#pv-stop")
    assert page.is_visible("text=Stopped. Press Preview to run it again.") and time.time() - t < 5
    page.evaluate("pv.tab = 'code'; pvDraw()")
    assert page.input_value("#ct-input") == "still here"


def test_preview_runs_scripts_and_three_js_is_allowed(page):
    frame = show(page, "<canvas id=c width=20 height=20></canvas><script>c.getContext('2d').fillRect(0,0,9,9); window.ran = 1</script>")
    assert frame.evaluate("ran") == 1
    policy = page.evaluate("PV_POLICY")
    assert "script-src 'unsafe-inline' 'unsafe-eval' blob: https://cdnjs.cloudflare.com https://cdn.jsdelivr.net;" in policy


def test_the_preview_frame_can_only_run_scripts_and_load_from_two_places(page):
    got = page.evaluate("(() => { pv.guard = pv.guard || ';'; const f = pvFrame('<p>x'); return [f.getAttribute('sandbox'), f.getAttribute('allow'), PV_POLICY]; })()")
    assert got[0] == "allow-scripts" and got[1] == "", "never with allow-same-origin, which would undo the sandbox"
    script = re.search(r"script-src ([^;]+);", got[2])[1].split()
    assert [x for x in script if "." in x] == ["https://cdnjs.cloudflare.com", "https://cdn.jsdelivr.net"]
    assert "default-src 'none'" in got[2]


def test_speed_savings_and_replaced_facts_are_shown(page):
    page.evaluate("""(async () => {
      renderUsage({cap_usd:10, months:[{month:new Date().toISOString().slice(0,7), cost_usd:0.5, cache_saved_usd:0.21}]});
      renderSpeed({count:3, heard_ms:400, remembered_ms:null, first_words_ms:900, speaking_ms:1500, written_ms:2100});
      fns.odie_memory = () => ({ok:true,data:{items:[{id:'1',kind:'fact',text:'Dentist is Dr. Park',created:1}],drive:{},replaced:[{text:'Dentist is <b>Dr. Lee</b>',by:'Dentist is Dr. Park',at:1}]}});
      await loadMemory(); })()""")
    assert page.locator("#us-cache").text_content() == "Caching saved about $0.21"
    speed = page.locator("#us-speed li").all_text_contents()
    assert len(speed) == 4 and "Starts talking1.5 seconds" in speed[2]
    assert "Dentist is <b>Dr. Lee</b>" in page.locator("#od-replaced-list").text_content()
    page.evaluate("renderSpeed(null); 1")
    assert "round device" in page.locator("#us-speed-note").text_content()
