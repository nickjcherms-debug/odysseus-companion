# Table Life Counter Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Commander (and D&D) life counter on the round device, run by touch, voice and the Morph phone app, with a view-only link for other players and saved game history.

**Architecture:** A pure C game engine (`game.c`) owns the state on the device and applies numbered actions; the LVGL Table page draws it. The device posts its state to the owner's Account Durable Object after every change and long-polls an inbox for actions sent from the phone. Voice phrases become actions in the Worker's quick rules and reach the device through the existing `device` field of the reply.

**Tech Stack:** ESP-IDF 5.5.5 C + LVGL 9 + cJSON; Cloudflare Worker JS (Durable Object `Account`), node test runner; Flutter.

**Spec:** `docs/superpowers/specs/2026-12-26-table-life-counter-design.md`

## Global Constraints

- 1–6 players, 4 by default; start life 40 (commander) or 20 (standard).
- Commander damage per opponent, partners counted apart; `cmd_life` switch on by default; 21 from one commander or 10 poison marks a player out (shown, never forced).
- Undo keeps the last 50 actions; the log keeps the last 20 lines.
- Turn timer off or 1–10 minutes.
- Dice d4, d6, d8, d10, d12, d20, d100, coin, random player, from `esp_random()` on the device.
- Only the owner's phone and device can change a game; members get 403.
- The share link is a random 10-character code; its page shows names and numbers only, as text; it returns 404 once the game ends or a new one starts.
- Pink on near-black, like the rest of Morph. Nothing here costs money or calls paid AI.

## The shared formats (every task uses these exactly)

**Player reference `p`:** a seat number 0–5, `"me"` (the player with `me: true`), or a name (case-insensitive; first seat whose name starts with it).

**Actions** (JSON objects, key `a`):
`{"a":"life","p","n"}` · `{"a":"all","n"}` · `{"a":"cmd","p","from","partner":0|1,"n"}` · `{"a":"poison","p","n"}` · `{"a":"token","t":"monarch"|"initiative","p"}` · `{"a":"day"}` (none → day → night → day) · `{"a":"turn"}` · `{"a":"timer","s":0..600}` · `{"a":"cmdlife","on":bool}` · `{"a":"undo"}` · `{"a":"roll","d","mod"}` · `{"a":"coin"}` · `{"a":"pick"}` · `{"a":"end","winner":p?}` · `{"a":"new","mode":"commander"|"standard"|"dnd","players":[{"name","color":"#rrggbb","me"?,"commander"?,"hp"?,"slots"?:[max x up to 9],"res"?:[{"name","max"}] up to 4}]}`
D&D only: `{"a":"hp","p","n"}` (damage takes temp first) · `{"a":"temp","p","n"}` (sets temp, never below 0) · `{"a":"slot","p","lvl":1..9,"n"}` · `{"a":"res","p","i":0..3,"n"}`.

**State** (device → Worker → phone): `{"id":"8 hex","v":int,"mode","start","cmd_life":bool,"turn":seat,"round":int,"timer":s,"timer_left":s,"day":0|1|2,"monarch":-1..5,"initiative":-1..5,"started":unix_s,"over":bool,"winner":-1..5,"last":"d20 + 5: 22","log":[...],"players":[{"name","color","me","commander","life","poison","cmd":[[n,n] x players],"out":bool,"hp","max","temp","slots":[[used,max]...],"res":[{"name","cur","max"}]}]}`.

## Review Focus

1. A name that matches no seat ("Kat" when Kat isn't playing): the action is refused with a spoken/visible reason, nothing changes.
2. A phone action that arrives while the device is offline: it waits in the inbox (up to 50) and applies when the device reconnects; older state from the device never overwrites newer (`v` check).
3. Undo of a `new` or `end`: undo stops at the start of the current game; it never brings back another game.
4. A restart mid-game: the game comes back from flash with the same id and `v`.
5. The share page with a stale or guessed code: 404, and the page never shows the log or anything but names and numbers.

---

### Task 1: Game engine (pure C, host-tested)

**Files:**
- Create: `firmware/main/game.c`, `firmware/main/game.h`
- Test: `firmware/tools/game/game_test.c`

**Interfaces:**
- Produces: `typedef struct game game_t;` (fixed-size, no heap). `void game_init(game_t *g);` (4 players "Player 1"–"Player 4", commander, 40). `const char *game_apply(game_t *g, const cJSON *action, uint32_t (*rnd)(void), uint32_t now_s);` returns NULL on success or a short reason ("No player named Kat"). `cJSON *game_to_json(const game_t *g);` `bool game_from_json(game_t *g, const cJSON *state);` `int game_version(const game_t *g);`

- [ ] **Step 1: Write the failing tests** in `game_test.c` (asserts, `main` returns 0):
  - `new` with 4 players, commander → each life 40; standard → 20.
  - `life p:"kat" n:-6` → Kat 34; `life p:"Zed"` → returns "No player named Zed", `v` unchanged.
  - `cmd p:1 from:"me" n:21` → seat 1 out, life 19 with `cmd_life` on; with `cmdlife on:false` first, life stays 40 and seat is still out.
  - partner 0 and 1 counted apart: 11 + 11 → not out.
  - `poison n:10` → out.
  - `token monarch p:2` then `p:3` → monarch 3.
  - `turn` ×4 with 4 players → turn 0, round 2; skips players who are out.
  - `undo` after three actions restores the state before the last one; 60 actions then 60 undos stops at the `new`.
  - `roll d:20 mod:5` with a fixed `rnd` returning 16 → `last` = "d20 + 5: 22"; `d:7` refused.
  - D&D: hp 30, `temp 5`, `hp -8` → temp 0, hp 27; `slot lvl:1 n:-1` with max 4 → used 1, never above max or below 0.
  - `game_to_json` then `game_from_json` round-trips id, v and every player field.
- [ ] **Step 2: Run** `cc -O2 -Wall -I../../main -I/tmp/idf-full/components/json/cJSON game_test.c ../../main/game.c /tmp/idf-full/components/json/cJSON/cJSON.c -lm -o /tmp/game_test && /tmp/game_test` from `firmware/tools/game`. Expected: link fails (no game.c).
- [ ] **Step 3: Implement** `game.c`. Undo is a ring of 50 full `game_t` snapshots taken before each change (a game_t is under 2 KB; the ring lives in PSRAM on the device, a static array on the host); `new` clears the ring. Every successful action bumps `v` and adds one log line.
- [ ] **Step 4: Run the test.** Expected: exit 0, "game tests pass".
- [ ] **Step 5: Commit** `firmware/main/game.* firmware/tools/game/`.

### Task 2: Worker: table store, inbox, playgroup, history, share page, voice

**Files:**
- Modify: `relay/src/account.js`, `relay/src/rules.js`, `relay/src/index.js`
- Test: `relay/test/table.test.mjs`

**Interfaces:**
- Consumes: the shared formats above.
- Produces (owner app + device unless noted): `POST /api/table` (device only; body = state; stored when `id` is new or `v` is higher; a new `id` makes a new share code; `over:true` appends to `table:games` and drops the code) → `{ok, code}`. `GET /api/table` (app) → `{state, code, pending}`. `POST /api/table/do` (app, owner only) body = action, shape-checked against the list above → queued (max 50, oldest dropped). `GET /api/table/inbox` (device) → `{actions}` at once if any, else waits up to 25 s. `GET/PUT /api/playgroup` → `[{name ≤24 chars, color #rrggbb, me}]` max 12. `GET /api/table/games` → last 100 `{id, mode, players:[{name,commander}], winner, started, minutes}`. `GET /t/<code>` (no sign-in, routed to the owner object) → HTML page; `GET /t/<code>/state` → `{mode, players:[{name,color,life,poison,hp,out}], turn, monarch, initiative, day, over}`.
- Voice rule `table` in `rules.js` returns `{cmd:{table:action}, say}` for: "<name> took <n> (from <name|my> commander)", "<name|i> (gain|gains|lose|loses) <n>", "everyone loses <n>", "<name> gets <n> poison", "<name> is the monarch", "<name> takes the initiative", "next turn", "undo (that)", "roll a d<n>( plus|minus <m>)", "flip a coin", "pick a random player", "it's night|day", "start a commander|standard game with <names>" (names matched to the playgroup in `runRule`, the owner added first). Answers from history: "who won (the) last game", "how many games has <name> won".

- [ ] **Step 1: Write failing tests** in `table.test.mjs` using the `vars.mjs` Account helper: device posts v3 then v2 → stored v3; new id → new 10-char code, old code 404; `do` from a member → 403; malformed action (`a:"life"` with `n:"x"`) → 400; inbox returns queued action; inbox with nothing waits then returns `{actions:[]}` (fake timer, 25 s); `over:true` → one game in history; `/t/<code>/state` has no `log` key; playgroup with 13 names → 400; `matchRule("Kat took 6 from my commander")` → `{rule:"table", cmd:{table:{a:"cmd",p:"kat",from:"me",partner:0,n:6}}}`; "roll a d20 plus 5", "start a commander game with Kat and Sam" (playgroup Nick(me), Kat, Sam → players Nick, Kat, Sam).
- [ ] **Step 2: Run** `cd relay && node --test test/table.test.mjs`. Expected: FAIL.
- [ ] **Step 3: Implement.** The share page is a fixed HTML string with an inline script that polls `/t/<code>/state` every 3 s and builds rows with `textContent` only. Inbox waiters live in a `Map` like `this.waiting`.
- [ ] **Step 4: Run** `cd relay && node --test`. Expected: all pass (94 + new).
- [ ] **Step 5: Commit.**

### Task 3: Table page and sync on the device

**Files:**
- Create: `firmware/main/table.c`, `firmware/main/table.h`
- Modify: `firmware/main/main.c` (`table_ui` after `watch_ui`, `table_start()` after `watch_start`, `table_apply(d)` in `apply_device`), `firmware/main/CMakeLists.txt`

**Interfaces:**
- Consumes: `game_*` from Task 1; Worker routes from Task 2; the `api()` pattern from `widgets.c` (copy it, with this file's own buffer).
- Produces: `void table_ui(lv_obj_t *tileview);` `void table_start(esp_codec_dev_handle_t spk);` `void table_apply(const cJSON *device);` (reads `device.table`, applies, opens the Table page, says the reason aloud if refused by returning it in the log line).

- [ ] **Step 1:** Table tile at (1,1) of the tileview, reached by swiping right from the stopwatch tile; voice actions open it.
- [ ] **Step 2:** Overview: wedges around the screen, each rotated to face its seat (seat k at angle 360/n·k), name and life, colored ring segment, crown/initiative marks. Tap a wedge → player view: big total, drag around the edge = ±1 per 6° with a click sound, + and − buttons, a row of commander-damage chips (tap a chip, then ±), poison, Monarch/Initiative buttons. Center button menu: Next turn, Undo, Dice, Coin, Random player, Day/Night, Timer, Rematch, End game. D&D mode shows HP/temp, slot dots and resource counters in the player view.
- [ ] **Step 3:** Sync task (internal stack, writes flash): after each change save state to NVS `table/state` and post it (retry every 10 s with the newest state while offline); while a game is open and not over, long-poll `/api/table/inbox` and apply each action with `game_apply`.
- [ ] **Step 4:** Build: `. /tmp/idf-full/export.sh && cd firmware && idf.py build`. Expected: no warnings in `main`, app fits the 6 MB slot; note free internal RAM.
- [ ] **Step 5: Commit.**

### Task 4: Phone Table screen

**Files:**
- Create: `phone/lib/screens/table_screen.dart`
- Modify: `phone/lib/odie_cloud.dart` (`table()`, `tableDo(Map)`, `playgroup()`, `setPlaygroup(List)`, `games()`), `phone/lib/screens/settings_screen.dart` (a "Table (life counter)" tile)
- Test: `phone/test/table_screen_test.dart`

**Interfaces:**
- Consumes: Task 2 routes.
- Produces: `TableScreen` with three tabs: Game (live state, refreshed every 2 s while open; tap a player for ±1/±5, commander damage, poison; Next turn, Undo, Dice; New game sheet: mode, players picked from the playgroup in seat order), Playgroup (add, rename, color, mark "me"), History (last games, winner). A Share button copies the `/t/<code>` link.

- [ ] **Step 1: Failing widget test:** with a fake cloud returning a 4-player state, the Game tab shows the four names and totals; tapping Kat then "−5" sends `{a:"life",p:1,n:-5}`; History lists a game's winner.
- [ ] **Step 2: Run** `cd phone && flutter test test/table_screen_test.dart` (in CI if Flutter isn't local). Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit.**

### Task 5: Docs, CI and the pull request

- [ ] README sections (Table on the round device, voice phrases, sharing), firmware README (Table page), `.github/workflows/build.yml` runs the game host test.
- [ ] Dispatch CI on `table`, fix failures, open a non-draft PR to `watch-device` noting the merge order.

## Added after the plan was approved (Nick, 17:05–17:06)

Nick asked how other players connect, then: "Allow player changes from their device."

- Task 2: besides the view link, each seat gets its own 10-character code when a game starts. `GET /t/<code>` serves the same page; with a seat code it also shows ±1, ±5, poison and "commander damage from …" buttons for that seat only. `POST /t/<code>/do` accepts only `life`, `poison` and `cmd` with `p` forced to that seat (`cmd.from` any other seat), at most 1 action a second per code, and queues it in the inbox like the phone's. Every code dies with the game. Tests: a seat code can't change another seat (403), a view code can't change anything (403), a dead code 404.
- Task 3: the center menu has "Share" showing a QR code of the view link; each player view has a QR code of that seat's link (`lv_qrcode`).
