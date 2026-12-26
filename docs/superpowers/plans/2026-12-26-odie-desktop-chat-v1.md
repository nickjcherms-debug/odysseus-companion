# Odie Desktop Chat, Version 1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the desktop app open on a chat laid out like the approved mockup, with streaming answers, steps, approvals and a live preview, while Odysseus runs behind it.

**Architecture:** The chat is a new page of the existing desktop window. Python (`chat.py`) talks to Odysseus with the companion token the app already holds, reads the answer stream, and pushes events into the page; the page never sees the token. Odysseus is not modified. AI-written pages run only inside a sandboxed frame.

**Tech Stack:** Python 3 (pywebview, `urllib`), plain JavaScript and CSS as in the current `ui/`, pytest, Playwright for page tests.

**Spec:** the approved mockup "Odie Studio chat interface" (https://claude.ai/artifact/9hk9XVk9XFFpQbdMyepcij), screens "Chat with live preview" and "New chat". Builds on PR #21.

## Checked against real Odysseus (`082ce7e`) on 2026-12-26

- With the companion token: create, list, rename and search chats, read history, stream, check status and stop all work.
- `POST /api/chat_stream` (form: `message`, `session`, `mode`) sends `data:` lines: `{"delta"}`, then typed events `model_info`, `tool_start`, `tool_progress`, `tool_output`, `ask_user`, `message_saved`, `metrics`, and finally `[DONE]`.
- A tool approval sent with a token is refused with 403, on purpose: a person must answer. It has to come from the owner's signed-in session.
- Closing the stream doesn't stop the run. `GET /api/chat/resume/{session}` joins a running one.

## Global Constraints

- Odysseus source is not changed.
- The companion token stays in Python. It never reaches the page, the preview or a log.
- A tool approval is sent only from the owner's click, through `DesktopApp.odysseus_js`. Nothing else may call it.
- Text from models, tools and repos reaches the page only as text nodes or through `markdown.js`, never as HTML.
- Preview code can't reach the app, its controls, the token, Odysseus or the home network.
- Colors from the mockup: ground `#0C0A10`, sidebar `#100D15`, panel `#15121A`, field `#1B1621`, line `#241F2A`, text `#F4EEF6`, muted `#ABA3B5`, pink `#FF4FA3`, text on pink `#1A0B14`. Fonts Outfit (headings) and Figtree (text), bundled in the app.
- Keep today's text sizes, high contrast, reduced motion and screen-reader support. Buttons are at least 44 px.
- Every current page keeps working, under **Settings**.
- No button for something that doesn't work yet: Projects, file attachments, voice and Send to GitHub are version 2, so they don't appear.

## Review Focus

1. **Odysseus is starting, stopped or signed out when a message is sent:** the text stays in the box and one line says what to do. → Task 1
2. **The connection drops, or the app closes, mid-answer:** reopening the chat shows the finished or still-running answer, once, never doubled. → Task 1
3. **Switching chats while one is answering:** words never land in the wrong chat, and coming back shows the progress. → Task 3
4. **A long answer or a 2,000-line code block:** the page stays smooth, and scrolling up isn't yanked back down. → Task 3
5. **A preview with an endless loop or a script that tries to escape:** the chat stays usable and nothing leaks. → Task 5

## File Structure

| File (under `desktop/odie_desktop/`) | Responsibility |
| --- | --- |
| `chat.py` | Chats, history, models, streaming and stop, over Odysseus's API |
| `ui/chat.js` | Sidebar, messages, composer, steps, approval cards |
| `ui/markdown.js` | Turns Markdown text into page elements, safely |
| `ui/preview.js` | Finds previews in answers and runs them sandboxed |
| `ui/chat.css`, `ui/fonts/` | The mockup's look and fonts |
| `ui/index.html`, `ui/app.js`, `ui/style.css`, `app.py` | New first page, Settings, colors, API methods |

---

### Task 1: Talk to Odysseus

**Files:** Create `chat.py`; Modify `app.py`; Test `desktop/tests/test_chat.py`, `desktop/tests/test_chat_odysseus.py`

**Interfaces:** Produces `class ChatError(Exception)` (message shown to the owner) and `class Chat(account, push: Callable[[dict], None])`:
- `chats() -> list[{id, name, updated}]`, newest first; `search(q) -> list[{id, name, snippet}]`
- `open(chat_id) -> {id, name, running, messages: [{id, role, text, steps, ask}]}`; when `running`, it also joins the stream
- `models() -> list[{endpoint_id, endpoint, model, local}]`, local first, using `OdieAccount.LOCAL_HINTS`
- `send(chat_id | None, text, endpoint_id, model, tools: bool) -> {id}`; `None` makes a chat named from the first 60 characters
- `stop(chat_id)`, `rename(chat_id, name)`, `delete(chat_id)`
- `push` receives `{chat, seq, kind, …}` with `kind` one of `text`, `step`, `ask`, `saved`, `done`, `error`

`Api` gets `chat_*` methods for each, all starting with `self._guard()`.

- [ ] **Step 1: Failing tests** against a stand-in Odysseus:

```python
def test_text_is_batched_and_in_order(chat, events):
    chat.send("c1", "hi", "e1", "m", False); wait_done(events)
    assert "".join(e["text"] for e in events if e["kind"] == "text") == "Here is a page"
    assert [e["seq"] for e in events] == sorted(e["seq"] for e in events)

def test_unknown_event_types_are_ignored(): ...
def test_tool_start_and_output_become_one_step(): ...           # {id, name, summary, state: running|done|failed}
def test_dropped_stream_rejoins_once_and_does_not_repeat_text(): ...
def test_not_running_and_signed_out_say_what_to_do(): ...       # "Start Odysseus first…" / "Link Odysseus on the AI accounts page"
def test_token_is_in_no_event_error_or_log(): ...
def test_second_send_in_the_same_chat_is_refused_while_it_answers(): ...
```

- [ ] **Step 2:** Run `cd desktop && python -m pytest -q tests/test_chat.py`. Expected: import error.
- [ ] **Step 3: Implement** with one reader thread per running chat. Text is pushed at most every 50 ms. After a drop, use `resume`, then reload history if the run has ended; the reloaded message replaces the partial one by id. `delete` first calls `stop`.
- [ ] **Step 4: Real Odysseus test,** reusing `Server` from `test_studio_odysseus.py` and a small stand-in model server: send, stream, switch, stop, reopen, search, rename, delete.
- [ ] **Step 5:** Run both. Expected: pass. **Step 6: Commit** `stream Odysseus chats to the desktop app`.

### Task 2: Safe Markdown

**Files:** Create `ui/markdown.js`; Test `desktop/tests/test_ui.py` (Playwright, skipped when it isn't installed; installed in CI)

**Interfaces:** Produces `renderMarkdown(text: string): DocumentFragment` and `codeBlocks(text): [{lang, code, closed}]`.

- [ ] **Step 1: Failing tests:** headings, nested lists, tables, bold, inline code, fenced code with a Copy button, links; an unfinished fence renders as code while streaming; `<img src=x onerror=…>`, `<script>`, `[x](javascript:…)` and `[x](data:…)` leave no element, attribute or link that can run; links open in the owner's browser, not in the app window.
- [ ] **Step 2:** Run. Expected: fail. **Step 3: Implement** with `createElement` and `textContent` only. Links allow `https:`, `http:` and `mailto:`.
- [ ] **Step 4:** Run. Expected: pass. **Step 5: Commit** `render answers safely`.

### Task 3: The chat page

**Files:** Create `ui/chat.js`, `ui/chat.css`, `ui/fonts/`; Modify `ui/index.html`, `ui/app.js`, `ui/style.css`, `app.py`; Test `desktop/tests/test_ui.py`

- [ ] **Step 1: Failing tests** with a stand-in `pywebview.api`:
  - the app opens on **New chat**: "What are we making, <first name>?" ("What are we making?" when no name is known), a focused message box and the starters Web page, Image or logo, 3D model, Game or engine, Turn a GitHub repo into a skill
  - the first four starters put text in the box for the owner to finish; the last opens Studio's Add from GitHub
  - Enter sends, Shift+Enter adds a line, and an empty message doesn't send; Send becomes Stop while answering
  - a failed send keeps the typed text
  - events for chat A never change chat B's messages; returning to A shows all its text
  - scrolling up stops following; a "Jump to latest" button returns
  - 5,000 text events finish in under 2 s, and a closed block isn't rendered again
  - a new answer is announced once when finished, not word by word
  - every old page opens from **Settings**, and Back returns to the same chat
  - at the 760 px minimum width the sidebar folds behind a button, and nothing is cut off at "Extra large" text
- [ ] **Step 2:** Run. Expected: fail.
- [ ] **Step 3: Implement** the mockup's sidebar (New chat, Search chats, Skills and tools, Recent, name and Settings), message column (760 px) and composer. The model menu groups **This PC, free** and **Other services**, with "These may cost money, and Odie's monthly cap doesn't cover them", plus a **Use tools** switch that starts on. Odysseus's own tools (email, calendar, notes) open from **More in Odysseus**. The old pages take the new colors through the variables in `style.css`.
- [ ] **Step 4:** Run, then compare screenshots at 1440×900 and 760×600 with the mockup. **Step 5: Commit** `open the app on the new chat`.

### Task 4: Steps and approvals in the chat

**Files:** Modify `chat.py`, `app.py`, `ui/chat.js`, `ui/studio.js`; Test `desktop/tests/test_chat.py`, `test_ui.py`, `test_chat_odysseus.py`

**Interfaces:** Produces `Chat.answer(chat_id, approval_id, decision: Literal["approve","approve_task","deny"], ody: OdyApi)`; `Api.chat_answer(chat_id, approval_id, decision)`.

- [ ] **Step 1: Failing tests:** finished steps fold into one line, such as "Read 3 files, ran 1 command", that opens to the list; a failed step says so; an `ask_user` tool approval shows Odysseus's own question, action and choices; the decision goes out through `odysseus_js`, never with the token; a second click sends nothing; signed out keeps the card and says "Sign in to Odysseus as the admin"; ordinary questions send the chosen answer as a message; waiting Studio cards appear at the end of the open chat, and one decided on the phone disappears within 3 s.
- [ ] **Step 2:** Run. Expected: fail.
- [ ] **Step 3: Implement.** The signed-in window starts the `chat_stream` request with `tool_approval_id` and `tool_approval_decision` and doesn't wait for its body; Python then joins through `resume`. If nothing is running, reload history. Reuse `studioCard` for Studio's cards.
- [ ] **Step 4: Real Odysseus test:** the stand-in model asks for a gated tool; approving runs it once, denying runs nothing.
- [ ] **Step 5:** Run all. Expected: pass. **Step 6: Commit** `show steps and approvals in the chat`.

### Task 5: Live preview

**Files:** Create `ui/preview.js`; Modify `ui/chat.js`, `ui/chat.css`; Test `desktop/tests/test_ui.py`

**Interfaces:** Produces `previews(messages): [{version, title, html}]`, one per finished `html` or `svg` block of a page's size (a full document, or 10 lines or more).

- [ ] **Step 1: Failing tests:** the panel opens by itself for the first preview and stays closed once the owner closes it; Preview and Code switch; versions can be stepped through; it updates when a block finishes, not on every word; **Open in browser** saves the page to the app's preview folder and opens it; a Three.js page from `cdnjs.cloudflare.com` or `cdn.jsdelivr.net` draws.
- [ ] **Step 2: Escape tests.** A preview that tries each of these gets nothing: `parent.api`, `parent.document`, `window.pywebview`, `window.chrome.webview.hostObjects`, `fetch` to Odysseus, the connector, `192.168.0.1` and `https://example.com`, `top.location = …`, opening windows, and reading storage. A preview with `while(true){}` leaves the message box usable, or the panel offers **Stop preview** and recovers.
- [ ] **Step 3:** Run. Expected: fail.
- [ ] **Step 4: Implement** with `<iframe sandbox="allow-scripts" srcdoc>` and this policy placed first in the document: `default-src 'none'; script-src 'unsafe-inline' https://cdnjs.cloudflare.com https://cdn.jsdelivr.net; style-src 'unsafe-inline' https://fonts.googleapis.com https://cdnjs.cloudflare.com https://cdn.jsdelivr.net; font-src https://fonts.gstatic.com data:; img-src data: blob: https:; media-src data: blob:; connect-src https://cdnjs.cloudflare.com https://cdn.jsdelivr.net; form-action 'none'`. `Api._guard` already allows only the app's own page, but a frame lives inside that page, so on Windows the escape tests must also pass in WebView2. If host objects are reachable from the frame there, serve previews from a separate window instead.
- [ ] **Step 5:** Run. Expected: pass. **Step 6: Commit** `preview pages and 3D beside the chat`.

### Task 6: Ship it

**Files:** Modify `.github/workflows/build.yml`, `README.md`; Test: everything

- [ ] **Step 1:** CI installs Playwright and runs `test_ui.py`. The built `.exe` check also confirms `chat.css` and the fonts are inside.
- [ ] **Step 2:** On `windows-latest`, open the real window in CI and run Task 5's escape tests in WebView2. If the runner has no WebView2, this moves to the owner's PC and the pull request says so.
- [ ] **Step 3:** Run all suites, then one independent review of the branch. Fix what it finds, each with a test that fails first.
- [ ] **Step 4:** Add a README section with a screenshot, and open the pull request. **Settings → Start on** offers *Chat* or *Overview*, so the old start page is one click away.
- [ ] **Step 5 (owner's PC):** a real chat on the local model, one tool approval, one 3D preview.

## Version 2

Projects, file attachments, voice and Send to GitHub from the preview. Then the phone app.
