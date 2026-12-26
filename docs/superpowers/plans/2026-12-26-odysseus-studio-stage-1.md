# Odysseus Studio, Stage 1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn a GitHub link into a sealed, approved Odysseus skill or connector, give Odysseus and Odie one memory, and make Studio ask before using paid AI.

**Architecture:** A `studio` package inside the existing Windows desktop app owns approvals, repo reading and one local MCP connector that Odysseus calls. Repo code runs only in a dedicated WSL2 distro named `OdieStudio`, inside bubblewrap. The Odie Worker gains routes for adding and searching memory, mirroring approvals to the phone, and counting Studio's spend. Odysseus is configured through its own HTTP API and is never modified.

**Tech Stack:** Python 3 (desktop app, pywebview, `mcp>=1.20,<2`), WSL2 + Ubuntu 24.04 + bubblewrap + systemd, JavaScript (Cloudflare Worker, `node --test`), Dart/Flutter (phone), pytest.

**Spec:** "Odysseus Studio design" (https://claude.ai/artifact/KK7QAt6mwFdDmMAJLxAS5v). Checked against odysseus-companion `e33d190` and odysseus `082ce7e`.

## Global Constraints

- No change to Odysseus source. Use only its HTTP routes, through `DesktopApp.odysseus_js`, and environment variables set in `ServerManager.extra_env`.
- AI keys, the Google sign-in, the Odie token and GitHub tokens never enter the workspace: not in argv, environment, stdin or files.
- If the seal can't be established, the code does not run. There is no unsealed fallback.
- Internet is off for every run unless that run was approved with it. Cards that ask for internet say: "This also lets it reach other devices on your home network."
- Text from a repo is data. It is never executed, and never placed in a system prompt.
- Stage 1 accepts **public** GitHub repos only, and refuses a server that needs its own key, with that reason.
- Every action behind a card runs at most once, however many times or places it is approved.
- Studio works for the owner only. Family members get 403 from every `/api/studio/*` route.
- Follow the current UI: `ui/index.html` pages, `odieCall(...)` in `ui/odie.js`, plain wording, keyboard and screen-reader support.
- Existing tests keep passing: `python -m pytest -q desktop/tests`, `cd relay && node --test test/*.mjs`, `cd phone && flutter test`.

## Review Focus

1. **GitHub link shapes** (`.git`, trailing slash, `/tree/<branch>/sub/dir`, a branch name with a slash, a private or missing repo): resolves to one commit, or gives a plain reason. → Task 3
2. **Approving twice, or on the PC and phone together:** the action runs once and the second device sees "already handled". → Tasks 4 and 5
3. **Hostile archive** (path traversal, symlinks out of the project, a 10 GB expansion): refused before anything reaches the workspace. → Task 3
4. **Odysseus is stopped or signed out during an install:** nothing is half-installed, the card says what to do, and retrying works. → Task 7
5. **Worker unreachable:** memory tools say memory is unavailable, desktop approvals still work, and no paid call is made. → Tasks 4, 8 and 9

## File Structure

| File | Responsibility |
| --- | --- |
| `desktop/tools/model_trial.py` | Compare local coding models on fixed jobs |
| `desktop/odie_desktop/studio/workspace.py` | Create the WSL distro; run commands sealed |
| `desktop/odie_desktop/studio/guest/studio-seal` | Shell script inside the distro that builds the seal |
| `desktop/odie_desktop/studio/repos.py` | Resolve a link, download one commit, classify it. Runs no repo code |
| `desktop/odie_desktop/studio/jobs.py` | Approval cards: propose, decide once, result |
| `desktop/odie_desktop/studio/ody_api.py` | Calls to Odysseus's routes with the owner's sign-in |
| `desktop/odie_desktop/studio/installer.py` | Install, list and remove approved repos |
| `desktop/odie_desktop/studio/memory.py` | Shared memory client and one-time copy |
| `desktop/odie_desktop/studio/paid.py` | Cost ceiling and one approved paid call |
| `desktop/odie_desktop/studio/connector.py` | The local MCP server |
| `relay/src/account.js` | New routes (`index.js` already forwards every `/api/` path) |
| `phone/lib/screens/odie_screen.dart` (`NeedsYouSheet`) | The Studio card |

---

### Task 1: Pick the local model

**Files:** Create `desktop/tools/model_trial.py`; Test `desktop/tests/test_model_trial.py`

**Interfaces:** Produces `score(job: str, answer: str) -> bool` and a printed table: model, jobs passed, seconds, tokens/second, `% GPU` from Ollama's `/api/ps`.

- [ ] **Step 1: Failing test.** Three jobs with automatic checks:

```python
def test_scores_answers_by_running_the_check():
    assert score("bugfix", "```python\ndef mean(xs):\n    return sum(xs) / len(xs) if xs else 0\n```")
    assert not score("bugfix", "```python\ndef mean(xs):\n    return sum(xs) / len(xs)\n```")
    assert score("page", "<!doctype html><html lang='en'><title>x</title><main><h1>Hi</h1></main></html>")
    assert not score("page", "Here is your page!")
    assert score("tool", '{"tool":"studio_run","args":{"project":"p1","command":"ls"}}')
    assert not score("tool", "I would run ls")
```

- [ ] **Step 2:** Run `python -m pytest -q desktop/tests/test_model_trial.py`. Expected: import error.
- [ ] **Step 3: Implement.** `bugfix` runs the extracted function in a subprocess with a 5 s limit, against `[]` → 0 and `[1, 2]` → 1.5. `page` uses `html.parser` and needs `html`, `title`, `h1`. `tool` needs exact JSON. The CLI takes model names and defaults to `gpt-oss:20b devstral-small-2 qwen3.5:9b`, with `num_ctx` 32768 and each job run 3 times.
- [ ] **Step 4:** Run the test. Expected: pass.
- [ ] **Step 5 (on the PC):** `ollama pull` each model after telling the owner the download sizes, then run the tool. Keep the model with the most passes; ties go to the faster one. Record the table in the PR.
- [ ] **Step 6: Commit** `add local model trial`.

### Task 2: The sealed workspace

**Files:** Create `studio/__init__.py`, `studio/workspace.py`, `studio/guest/studio-seal`; Modify `desktop/build.ps1` (add `--add-data "odie_desktop\studio\guest;studio\guest"`) and `.github/workflows/build.yml`; Test `desktop/tests/test_studio_workspace.py`

**Interfaces:** Produces
- `@dataclass RunResult(code: int, out: str, timed_out: bool)`; `out` is stdout+stderr, cut to the last 20,000 characters
- `class SealUnavailable(Exception)`
- `seal_args(project: str, command: list[str], net: bool = False, seconds: int = 120) -> list[str]`
- `class Workspace` with `status() -> dict` (`{"ready": bool, "detail": str}`), `setup(log) -> None`, `run(project, command, net=False, seconds=120, stdin=b"") -> RunResult`, `delete(project) -> None`

- [ ] **Step 1: Failing tests** for the parts that need no WSL:

```python
def test_seal_args_name_our_distro_and_default_to_no_net():
    a = seal_args("p1", ["ls"])
    assert a[:4] == ["wsl.exe", "-d", "OdieStudio", "-u"]
    assert "--net" not in a and "--net" in seal_args("p1", ["ls"], net=True)

@pytest.mark.parametrize("bad", ["../x", "a/b", "", "-u", "A b"])
def test_project_ids_cannot_escape(bad):
    with pytest.raises(ValueError): seal_args(bad, ["ls"])

def test_run_refuses_when_the_probe_fails(monkeypatch):
    w = Workspace(); monkeypatch.setattr(w, "_probe", lambda: False)
    with pytest.raises(SealUnavailable): w.run("p1", ["ls"])
```

- [ ] **Step 2: Seal tests**, run on Linux CI by calling `studio-seal` directly (install `bubblewrap`; run as root; skip only when `ODIE_SEAL_TESTS` is unset, and set it in CI):

```python
def test_seal(seal, tmp_path):
    secret = tmp_path / "secret"; secret.write_text("KEY")
    assert seal(["cat", str(secret)]).returncode != 0
    assert seal(["sh", "-c", "ls /mnt /run /root /home 2>&1; env"], env={"API_KEY": "KEY"}).stdout.count(b"KEY") == 0
    assert seal(["python3", "-c", "import socket;socket.create_connection(('1.1.1.1',53),3)"]).returncode != 0
    assert seal(["sleep", "30"], seconds=1).returncode == 124
    assert seal(["sh", "-c", "echo ok > /work/a && cat /work/a"]).stdout == b"ok\n"
```

- [ ] **Step 3:** Run both. Expected: failures.
- [ ] **Step 4: Implement `studio-seal`** (`--project ID [--net] --seconds N -- CMD...`). Order: `systemd-run --scope --quiet --uid=studio -p MemoryMax=4G -p TasksMax=256` → `timeout --kill-after=5 N` → `bwrap --die-with-parent --new-session --unshare-all [--share-net] --clearenv --setenv PATH /usr/bin --setenv HOME /work/.home --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 --ro-bind /etc/ssl /etc/ssl --proc /proc --dev /dev --tmpfs /tmp --bind /srv/studio/ID /work --chdir /work`. Bind `/etc/resolv.conf` read-only only with `--net`. Where systemd is absent (CI), `ODIE_SEAL_NO_SCOPE=1` drops the first wrapper; the desktop never sets it.
- [ ] **Step 5: Implement `Workspace.setup`.** Download the Ubuntu 24.04 WSL root filesystem from Canonical, check it against a SHA-256 pinned in the code (take the published value when building), then `wsl.exe --import OdieStudio %LOCALAPPDATA%\OdysseusCompanion\studio <file> --version 2`. Install `bubblewrap git nodejs npm python3-venv build-essential`. Write `/etc/wsl.conf`:

```ini
[boot]
systemd=true
[automount]
enabled=false
mountFsTab=false
[interop]
enabled=false
appendWindowsPath=false
[user]
default=studio
```

  Then `wsl.exe --terminate OdieStudio`. If `wsl.exe --status` fails, stop with: "Windows' Linux support isn't installed. Open Terminal as administrator, run `wsl --install --no-distribution`, restart, then try again." Create `%UserProfile%\.wslconfig` with `[wsl2]` `memory=12GB` only if that file does not exist. Never touch another distro.
- [ ] **Step 6: Implement `_probe`**: a sealed `true` that must exit 0, plus checks that `/mnt/c` is absent and `cmd.exe` can't start. Cache success for the life of the process.
- [ ] **Step 7:** Run all tests. Expected: pass.
- [ ] **Step 8: Commit** `add sealed Studio workspace`.

### Task 3: Read a repo without running it

**Files:** Create `studio/repos.py`; Test `desktop/tests/test_studio_repos.py`

**Interfaces:** Produces
- `@dataclass Source(owner: str, repo: str, sha: str, path: str)`
- `@dataclass Proposal(source: Source, kind: Literal["skill","mcp","wrap","none"], name: str, summary: str, license: str, needs_net: bool, setup: list[str], command: list[str], skill_md: str, reason: str)`
- `resolve(url: str) -> Source`, `download(src: Source) -> bytes`, `inspect(src: Source, tar: bytes) -> Proposal`
- `class RepoError(Exception)`; its message is shown to the owner

- [ ] **Step 1: Failing tests**, using a stand-in GitHub API server and tarballs built in memory:

```python
@pytest.mark.parametrize("url,path", [
    ("https://github.com/o/r", ""), ("https://github.com/o/r.git", ""), ("https://github.com/o/r/", ""),
    ("https://github.com/o/r/tree/main/skills/a", "skills/a"),
    ("https://github.com/o/r/tree/feat/x/skills/a", "skills/a"),   # branch "feat/x"
])
def test_links_resolve_to_one_commit(github, url, path):
    s = resolve(url); assert (s.owner, s.repo, s.path, len(s.sha)) == ("o", "r", path, 40)

def test_private_or_missing_repo_says_so(github):
    with pytest.raises(RepoError, match="private or doesn't exist"): resolve("https://github.com/o/gone")

@pytest.mark.parametrize("name", ["../evil", "/abs", "r/../../evil"])
def test_traversal_refused(name): ...            # RepoError "unsafe file path"
def test_symlink_leaving_project_refused(): ...  # RepoError "unsafe link"
def test_expansion_over_500_mb_refused(): ...    # RepoError "too large", with no more than 500 MB read

def test_kinds():
    assert kind({"SKILL.md": SKILL}) == "skill"
    assert kind({"package.json": '{"bin":{"x":"x.js"},"dependencies":{"@modelcontextprotocol/sdk":"1"}}'}) == "mcp"
    assert kind({"pyproject.toml": '[project]\nname="x"\ndependencies=["mcp"]\n[project.scripts]\nx="x:main"'}) == "mcp"
    assert kind({"package.json": '{"bin":{"x":"x.js"}}'}) == "wrap"
    p = propose({"README.md": "hello"}); assert p.kind == "none" and "no command" in p.reason

def test_server_needing_a_key_is_refused():
    p = propose(mcp_repo(readme="Set EXAMPLE_API_KEY before starting")); assert p.kind == "none" and "needs its own key" in p.reason
```

- [ ] **Step 2:** Run. Expected: import error.
- [ ] **Step 3: Implement.** Accept only `https://github.com/`. Resolve branches with the API's `git/matching-refs/heads/`, longest match first. Download `https://codeload.github.com/{o}/{r}/tar.gz/{sha}`, at most 200 MB. Check member names, links and running total with `tarfile` before returning. Order of kinds: a `SKILL.md` at `path`, then an MCP dependency plus a start command, then any start command, else `none`. More than one `SKILL.md` below `path` → `RepoError` listing their links, so the owner picks one. A key is needed when README or `.env.example` names a variable ending in `_KEY`, `_TOKEN` or `_SECRET`. `license` comes from the API's SPDX id, or "No license found: you may not have permission to use this".
- [ ] **Step 4: Draft for `wrap`.** Build `skill_md` from a fixed template: name, the API's description, the detected commands, and "Run commands with `studio_run`". The owner can edit it on the card. No model is involved.
- [ ] **Step 5:** Run. Expected: pass. **Step 6: Commit** `read and classify GitHub repos`.

### Task 4: Approval cards on the desktop

**Files:** Create `studio/jobs.py`; Modify `app.py`, `ui/index.html`, `ui/odie.js`, `ui/style.css`; Test `desktop/tests/test_studio_jobs.py`

**Interfaces:** Produces
- `@dataclass Job(id: str, kind: str, title: str, details: str, state: Literal["waiting","running","done","declined","failed","expired"], result: dict)`; `kind` is `trial`, `install`, `net_run`, `copy_memory` or `paid`
- `class Jobs`: `propose(kind, title, details, action: Callable[[], dict]) -> Job`, `decide(job_id, approve: bool) -> Job`, `get(job_id) -> Job | None`, `waiting() -> list[Job]`
- Api methods, each starting with `self._guard()`: `studio_load()`, `studio_setup()`, `studio_add(url)`, `studio_edit(job_id, skill_md)`, `studio_decide(job_id, approve)`, `studio_remove(project)`

- [ ] **Step 1: Failing tests:**

```python
def test_runs_once_even_when_two_threads_approve():
    runs = []; j = jobs.propose("trial", "t", "d", lambda: runs.append(1) or {"ok": True})
    ts = [threading.Thread(target=jobs.decide, args=(j.id, True)) for _ in range(8)]
    [t.start() for t in ts]; [t.join() for t in ts]; wait_done(j); assert runs == [1]

def test_declined_never_runs(): ...              # state "declined", action not called
def test_waiting_job_expires_after_24_hours(): ...
def test_failure_keeps_a_plain_message(): ...    # state "failed", result["error"] set, no traceback
def test_studio_api_refused_outside_our_own_page(): ...   # same pattern as test_window_switching.py
```

- [ ] **Step 2:** Run. Expected: fail. **Step 3: Implement** with one lock; the state moves out of `waiting` inside it before the action starts on its own thread. Jobs live in memory only, so closing the app cancels cards that are still waiting.
- [ ] **Step 4: Studio page.** A nav button after Tools. Contents: workspace status with **Set up**, a link box with **Read this repo**, waiting cards, installed items with **Remove**. A card shows title, license, needs, full `details` in a scrollable `<pre>` inserted with `textContent`, then **Approve** and **Decline**. New cards are announced through the page's live region.
- [ ] **Step 5:** Run the desktop tests. Expected: pass. **Step 6: Commit** `add Studio page and approval cards`.

### Task 5: Worker routes and the phone card

**Files:** Modify `relay/src/account.js`, `phone/lib/odie_cloud.dart`, `phone/lib/screens/odie_screen.dart`, `studio/jobs.py`; Test `relay/test/studio.test.mjs`, `phone/test/`, `desktop/tests/test_studio_jobs.py`

**Interfaces:** Produces, for the owner's app sessions only:

| Route | Body → reply |
| --- | --- |
| `POST /api/memory` | `{texts: string[]}` (1–100, each 1–2,000 chars) → `{added: n}` |
| `POST /api/memory/search` | `{query}` → `{items: [{id, kind, text}]}` from `recall` |
| `POST /api/studio/approvals` | `{id, title, details}` (`details` ≤ 20,000 chars) → `{ok: true}` |
| `GET /api/studio/decisions` | → `[{id, approve}]`, cleared once read |
| `DELETE /api/studio/approvals/<id>` | → `{ok: true}` |
| `POST /api/studio/spend` | `{cost_usd}` (0 to 20) → usage report |

The two memory routes also work for family members, on their own private memory. Python side: `Jobs.mirror(account)` posts new cards and polls decisions every 3 s while any card is waiting.

- [ ] **Step 1: Failing Worker tests:** add then search returns the text; adding in one batch keeps near-duplicates and schedules one Drive sync; a member token gets 403 on every `/api/studio/*` route; the round device gets 403; a Studio card is decided **without Google linked**; the second decision is 404; spend raises `usageReport().months[0].cost_usd`; negative or over-limit spend is 400.
- [ ] **Step 2:** Run `cd relay && node --test test/*.mjs`. Expected: the new tests fail.
- [ ] **Step 3: Implement.** In `decide`, handle `kind === "studio"` before the `googleToken()` check and store the decision. Give stored studio items the PC's job id. Batch memory adds use `remember("fact", t, { sync: false })`, then one `memoryChanged()`. Spend uses `addUsage({ pc_usd })`.
- [ ] **Step 4: Failing phone test:** a `studio` item shows its title and full details; Approve sends `approve: true` once and is disabled while sending. Then implement.
- [ ] **Step 5: Failing desktop tests:** a phone approval runs the job once; approving on both runs it once and removes the phone card; with the Worker down, desktop approval still works; `details` over 20,000 characters is not mirrored and its card says "Approve this one on the PC". Then implement `mirror`.
- [ ] **Step 6:** Run all three suites. Expected: pass. **Step 7: Commit** `mirror Studio approvals to the phone`.

### Task 6: The connector Odysseus calls

**Files:** Create `studio/connector.py`, `studio/ody_api.py`; Modify `app.py`, `server.py`, `updater.py`, `requirements.txt`, `build.ps1`; Test `desktop/tests/test_studio_connector.py`, `desktop/tests/test_updater.py`

**Interfaces:** Produces
- `class Connector`: `start() -> str` (the URL), `stop()`
- `class OdyApi(js)`: `call(method, path, body=None, form=None) -> tuple[int, Any]`, built on `DesktopApp.odysseus_js`; `ensure_connector(url) -> str` (the server id)
- MCP tools in this task: `studio_add_repo(url)`, `studio_run(project, command, internet=False)`, `get_studio_job(job_id)`, `list_studio_projects()`

- [ ] **Step 1: Failing tests** with an in-process MCP client: the four tools are listed; a wrong secret gives 404; a non-loopback `Host` header is refused; `studio_run` on an unknown project returns an error; with `internet=True` it returns `{"waiting_for_approval": true, "job_id": ...}` and runs nothing; without internet it runs sealed at once.
- [ ] **Step 2:** Run. Expected: fail. **Step 3: Implement** with the `mcp` package's streamable HTTP app on `127.0.0.1`, port `cfg.extra["studio_port"]` or 7010, path `/mcp/<32-byte secret>`. Keep the secret in `SecretStore("studio.bin")`. Waiting jobs return at once, because a tool call must not hang on a person.
- [ ] **Step 4: Register.** `ensure_connector` reads `GET /api/mcp/servers`, and adds or replaces the entry named `Odie Studio` with `transport=http`. It stores the server id. Signed out → show Odysseus's login, as `odysseus_token_for_odie` does.
- [ ] **Step 5: Update check.** Every unknown `/api/` path answers 401 when signed out, so an HTTP check can't notice a missing route. Instead `Updater._run_test` runs the staged Python with the staged data folder: import `app`, then require these in `app.app.routes`: `/api/mcp/servers`, `/api/skills/import-from-url`, `/api/skills/add`, `/api/skills/{skill_id}`, `/api/skills/{skill_id}/markdown`, `/api/memory`, `/api/prefs/{key}`. Failing test first: extend `GOOD_APP` with them and add a `BAD_APP` without `/api/mcp/servers`; the update must be refused with "Studio connector routes" named.
- [ ] **Step 6: Packaging.** Add `mcp>=1.20,<2` and the PyInstaller flags `--hidden-import anyio._backends._asyncio --collect-submodules mcp`. The Windows build job starts the exe's connector and lists its tools, following `check_built_program.py`.
- [ ] **Step 7:** Run the desktop tests. Expected: pass. **Step 8: Commit** `add the Studio connector`.

### Task 7: Install and remove

**Files:** Create `studio/installer.py`; Modify `app.py`, `connector.py`; Test `desktop/tests/test_studio_installer.py`

**Interfaces:** Consumes `Workspace`, `Proposal`, `Jobs`, `OdyApi`. Produces `class Installer`: `start(url) -> Job`, `installed() -> list[dict]`, `remove(project) -> dict`; records in `%APPDATA%\OdysseusCompanion\studio.json` as `{project, kind, name, source_url, sha, net, ody_id}`.

- [ ] **Step 1: Failing tests** with a fake workspace and fake Odysseus:
  - trial approval extracts through a **sealed** `tar`, runs `setup` (with internet only if the card said so) and `command --help`; then the install card appears with that output
  - declining either card leaves no project, no record and no Odysseus entry
  - `skill`: `POST /api/skills/import-from-url` with a `/tree/<sha>/` link, then `/markdown` to add "Run this skill's scripts with `studio_run`, project `<id>`", then published
  - `mcp`: `POST /api/mcp/servers` with `transport=stdio`, `command=wsl.exe`, and args from `seal_args` with no time limit; the card says the internet permission lasts until removal
  - `wrap`: `POST /api/skills/add`, status `published`, using the owner's edited text
  - Odysseus stopped or signed out: job is `failed` with what to do, no record is written, the project is deleted, and a retry succeeds
  - the same repo at a newer commit goes through both cards; the old version keeps working until the new install succeeds
  - `remove` deletes the Odysseus entry, then the project, then the record; an entry already missing counts as removed
- [ ] **Step 2:** Run. Expected: fail. **Step 3: Implement**; write the record last. Extend `studio-seal` with `--seconds 0` meaning no limit, used only for `mcp`.
- [ ] **Step 4:** Run. Expected: pass. **Step 5: Commit** `install approved repos into Odysseus`.

### Task 8: One memory

**Files:** Create `studio/memory.py`, `odysseus-kit/skills/shared-memory/SKILL.md`; Modify `connector.py`, `server.py`, `ui/`, `odysseus-kit/persona/claude-style.md`; Test `desktop/tests/test_studio_memory.py`

**Interfaces:** Produces `class SharedMemory(account)`: `search(query) -> list[dict]`, `add(text) -> None`, `forget(mem_id) -> None`, `copy_from_odysseus(ody: OdyApi, jobs: Jobs) -> Job`; MCP tools `search_shared_memory`, `add_shared_memory`, `forget_shared_memory`.

- [ ] **Step 1: Failing tests:** search and add reach the Worker with the PC's sign-in; status 0 gives "Shared memory is unavailable right now" and no exception; the copy card lists every memory first; approval sends batches of 100, and only after **all** succeed sets `memory_enabled` and `auto_memory` to false through `PUT /api/prefs/{key}`; a failed batch leaves both on; a retry skips texts already in Odie's memory; Odysseus's own memories are never deleted.
- [ ] **Step 2:** Run. Expected: fail. **Step 3: Implement.** Mark search read-only. Add the tools to `ODYSSEUS_LOCAL_MCP_READ_TOOLS` and `ODYSSEUS_LOCAL_MCP_WRITE_TOOLS` in `ServerManager.extra_env`, using the stored server id, and restart Odysseus once.
- [ ] **Step 4:** The skill and persona say: search shared memory at the start of a task about the owner or their projects; add only lasting facts the owner states; never store passwords, keys or card numbers.
- [ ] **Step 5:** Run. Expected: pass. **Step 6: Commit** `share Odie's memory with Odysseus`.

### Task 9: Ask before paid AI

**Files:** Create `studio/paid.py`; Modify `vault.py`, `connector.py`, `ui/`; Test `desktop/tests/test_studio_paid.py`

**Interfaces:** Produces `ceiling(price_in: float, price_out: float, text: str, max_tokens: int) -> float`; `Vault.ask_once(provider, system, messages, max_tokens, limit_usd) -> tuple[str, float]`; MCP tool `ask_paid_ai(task, context, provider="claude")`.

- [ ] **Step 1: Failing tests:**

```python
def test_ceiling_counts_every_byte_as_a_token():
    assert ceiling(5, 25, "é" * 500_000, 8000) == pytest.approx(5.2)   # 1,000,000 bytes in, 8,000 tokens out

def test_card_shows_exactly_what_is_sent(): ...     # details == the request text, provider, model and ceiling
def test_decline_makes_no_request(): ...            # stand-in provider sees 0 calls, spend unchanged
def test_one_approval_is_one_request(): ...         # a provider error is not retried; asking again needs a new card
def test_paused_or_over_cap_never_shows_a_card(): ...   # vault paused; spent + ceiling > provider cap; Worker monthly cap
def test_worker_unreachable_means_no_paid_call(): ...
```

- [ ] **Step 2:** Run. Expected: fail. **Step 3: Implement.** Reuse the vault's `CALLS`. `max_tokens` is 8,000. Check pause and all caps both before the card and again at approval. Record spend with `_record` and `POST /api/studio/spend`. The card says "at the prices saved on your AI accounts page". Studio has its own model and prices per provider on that page. The Claude default is `claude-opus-5-6`; take its price from Anthropic's pricing page when building. Gemini and OpenAI start with the existing entries.
- [ ] **Step 4:** Run. Expected: pass. **Step 5: Commit** `ask before Studio uses paid AI`.

### Task 10: Prove it on the real PC

**Files:** Create `desktop/tests/fixtures/hostile-repo/`; Modify `README.md`

- [ ] **Step 1:** Record the installed Odysseus commit. If it is older than `082ce7e`, update through the app's update test first.
- [ ] **Step 2:** Set up the workspace. Run the hostile repo: it tries to read `C:\Users`, start `cmd.exe`, open a connection to `1.1.1.1` and to the router, and print its environment. Every attempt must fail.
- [ ] **Step 3:** Install one repo of each kind: a skill, an MCP server that needs no key, and a plain command-line tool. Use the owner's chosen repo for one of them. Use each from chat with the Task 1 model.
- [ ] **Step 4:** Tell Odie a fact on the phone and ask Odysseus for it in a new chat; then the reverse.
- [ ] **Step 5:** Decline a paid job and confirm the provider's usage page is unchanged. Approve one from the phone.
- [ ] **Step 6:** Run the Odysseus update test and confirm "Studio connector routes" is listed.
- [ ] **Step 7:** Add a Studio section to `README.md`: setup, what the seal does and doesn't cover, removal, and `wsl --unregister OdieStudio` to erase the workspace.
- [ ] **Step 8: Commit** `document Odysseus Studio`.

## Changes made while building

- The update check reads `app.openapi()["paths"]`. Current Odysseus hides included routers from `app.routes`, so the planned check would have held back every update.
- `studio-seal` is a Python script and gets the command as base64, because `wsl.exe` changes quotes and backslashes.
- Paid requests are limited to 100,000 bytes: some models charge more per token above 100,000 tokens, which would break the shown maximum.
- A skill with no scripts skips the trial card, because there is nothing to run.
- Internet for a connector is a choice on the page when adding it.
- The shared-memory instructions are added to Odysseus when memory is copied, instead of being a separate file to import.
- The parts are put together in `studio/service.py`.

From the independent review:

- Skills no longer go through Odysseus's own importer, which would have written their files outside the seal. Odysseus gets `SKILL.md`; the other files stay in the workspace.
- Paid jobs run one at a time, and spend is reported to the monthly budget even after a timeout or a lost connection.
- A connector must answer `tools/list` in its trial before it can be installed. Failed installs are recorded and cleaned up later if Odysseus can't be reached.
- All projects share one 40 GB disk image, so a repo can't fill the Windows drive.
