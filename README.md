# Morph

**Morph** is the app. **Morpheus** is the AI you talk to. Both were called Odie before, and a few things behind the scenes still
are, so nothing you've set up gets disconnected: the Cloudflare address, the "Odie Memory" Drive folder, the "Odie Studio"
connector and the download's file name.

Two apps for a self-hosted [Odysseus](https://github.com/odysseus-dev/odysseus) server:

| | What it is |
|---|---|
| **`desktop/`** – OdysseusDesktop.exe | A Windows window and tray icon in place of the PowerShell launcher. Starts and stops Odysseus in the background, opens the chat, connects your phone through your relay, and **tests each Odysseus update in a separate copy before it touches your real install**. |
| **`phone/`** – Morph (Android .apk) | The Morpheus companion: hold to talk, read-aloud replies, a chat tab and settings. Reaches your home PC from anywhere through your own relay. |
| **`odysseus-kit/`** – Odysseus kit | Runs Odysseus on Claude with a Claude-style persona and skills, plus a GitHub connector that changes your repos only through pull requests. See [odysseus-kit/README.md](odysseus-kit/README.md). |
| **`relay/`** – Morpheus relay (Cloudflare Worker) | Your own relay. The PC and phone both connect *out* to it, so no router ports are opened. Everything between them is encrypted end to end, and the relay can't read it. |
| **`firmware/`** – Morpheus device | Firmware for the round Waveshare ESP32-S3 AMOLED screen. Hold to talk; the relay Worker's `/odie/talk` route answers with Claude and a spoken reply. See [firmware/README.md](firmware/README.md). |

Both talk to Odysseus through its own companion API (`/api/companion/*`, `/api/session`, `/api/chat`) with a pairing token, and Odysseus's login stays on.

## Chat

![The chat with a page preview beside it](docs/odie-chat.png)

The desktop app opens on a chat with Odysseus's models. Your chats stay in Odysseus, so they're the same ones you see there.
Under **Settings** you can make the app open on the old Overview page instead.

- **Preview:** a web page, SVG or 3D scene the model writes runs beside the chat, sealed off from the app, your keys and your
  network. It can load libraries only from cdnjs.cloudflare.com and cdn.jsdelivr.net.
  **Open in browser** runs it without that protection, so it asks first.
- **Use tools:** when it's on, your message goes to Odysseus as you, so sign in to Odysseus first. Odysseus asks before
  anything it considers risky, and only your click answers. When it's off, Odysseus still uses a few built-in tools for
  messages that clearly ask for them, such as adding a note or a reminder, but not Studio's or other connectors'.
- **⋯** beside a chat renames or deletes it. **Delete all** clears the whole list, except chats starred in Odysseus.
- **Do something in Studio…** writes a tool's full name into your message. Odysseus needs to see it there before it hands the
  model a tool that does something.

## Pictures and videos

Set the message box to **Picture** or **Video**, or press **Pictures and videos**. Everything is made on your own graphics card, free and
without the internet once it's set up. It needs an NVIDIA card; 16 GB is comfortable.

- **The first time**, press Download: about 10 GB for pictures and 17 GB more for videos. Each file is a fixed version and is checked before use.
- **Change a picture:** tick *Start from the one shown* and say what to change. **Make it move** turns a picture into a five-second video, without sound.
- The chat's local model and this don't fit on the card together. Morph waits for an answer to finish, and takes Ollama's model off the card first.
- It refuses requests with sexual words. If a local chat model is already loaded, that model also checks for sexual content and realistic
  pictures of real people before it's taken off the card. Either check can miss things.
- Morph on your PC and phone shows each step: checking, making room on the card, loading the model, drawing. The phone never gets the words.

It uses [stable-diffusion.cpp](https://github.com/leejet/stable-diffusion.cpp) (MIT) with FLUX.2 klein 4B and FastWan 2.2 (both Apache 2.0, so
you may sell what you make).

## Odysseus Studio

The desktop app's **Studio** page turns public GitHub repos into skills and connectors for Odysseus.

1. On the Studio page press **Set up**. If Windows' Linux support isn't installed yet, Windows asks for permission to install it.
   Say yes, restart the PC when it's done, and press **Set up** again.
2. Set up then downloads Ubuntu (about 370 MB), checks it, adds a separate workspace called
   `OdieStudio` and connects itself to Odysseus. Sign in to Odysseus as the admin first.
3. Paste one or more repo links and press **Read**. If a repo holds several tools, its card lists them all: tick some and press
   **Install selected**, or press **Install all**. Skills are installed right away. Connectors and command-line tools need a
   second approval, after they've been tried. The cards also appear under **Needs you** on your phone, where approving means all.

**What keeps you safe**
- Repo code runs only in the workspace, sealed again for every run. It can't see Windows files, other projects, or any key.
  If the seal can't be set up, nothing runs. All projects together can use at most 40 GB.
- A skill's instructions go to Odysseus only after you approve them. In a list of several, open **Read it first** to see them. Any other files it brings stay in the workspace.
- No internet unless you allow it for one run. Allowing it also lets the code reach other devices on your home network.
- Odysseus offers Studio's reading tools to the model by itself. The ones that do something (run, add a repo, remember, ask paid
  AI) are offered only when your message names them, such as `mcp__1a2b3c4d__studio_run`. That's Odysseus's own rule for connectors.
- Paid AI is asked only after you approve a card showing the full request and the most it can cost.

**What it doesn't do:** private repos, connectors that need their own key or the internet, or checking whether a skill's *instructions* are
sensible. Read them on the card, because Odysseus will follow them.

**One memory:** *Show what would be copied* lists Odysseus's memories. Approving copies them to Morpheus's memory, which both then use.

**Pick a local model:** `python desktop/tools/model_trial.py gpt-oss:20b devstral-small-2 qwen3.5:9b` tries them on this PC.

**Remove everything:** remove the items on the Studio page, delete *Odie Studio* under Odysseus's integrations, then run
`wsl --unregister OdieStudio`.

## Set up Morpheus with Google sign-in

One Google sign-in links the desktop app, the Morph phone app and the round device. Morpheus also
gets your Gmail (read and draft only), Calendar, and the Drive files it makes. Only the Google
account you name below can sign in.

1. **Google Cloud (once).** At [console.cloud.google.com](https://console.cloud.google.com), make a project called Morpheus.
   - Under APIs & Services, turn on the **Gmail API**, the **Google Calendar API** and the **Google Drive API**.
   - Under Google Auth Platform: set the audience to **External** and add your Gmail address as a test user.
     Then choose **Publish app**. While the app is in "Testing", Google signs Morpheus out every 7 days.
     A personal app doesn't need Google's review. You'll see an "unverified app" warning;
     choose **Advanced**, then **Go to Morpheus**.
   - Under Clients, add a **Web application** client with this authorized redirect URI:
     `https://<your relay>.workers.dev/auth/google/callback`
2. **Worker secrets.** From `relay/`:
   ```
   npx wrangler secret put GOOGLE_CLIENT_ID
   npx wrangler secret put GOOGLE_CLIENT_SECRET
   npx wrangler secret put ODIE_OWNER_EMAIL      # your Gmail address
   npx wrangler secret put ANTHROPIC_API_KEY
   npx wrangler deploy
   ```
3. **Desktop app:** on the **Morpheus** page, choose **Sign in with Google**. Morpheus's Worker is built into the desktop app, the phone app and the round device's firmware, so there's no address to enter. (Running your own Worker? Set its address under **Advanced** on the same page.)
4. **Phone:** tap **Sign in with Google** on the first screen. Nothing else to enter.
5. **Round device:** plug it in, then on the **Round device** page choose **Flash newest firmware** and
   **Send to Morpheus** (Wi-Fi). It shows a 6-letter code; enter it on the Morpheus page or on the phone.

On the Morpheus page you choose Morpheus's brain: Claude through Cloudflare (works with the PC off) or
Odysseus on this PC (falls back to Claude when the PC is off). Tools, usage against your monthly
budget, and signed-in devices are on the desktop pages and in the phone's Morpheus account screen.

### Quick commands (free, no AI)

These are answered by simple rules on the Worker, instantly and at no cost. Anything else goes to Morpheus's brain.

- "What time is it?", "What's the date?" (time zone on the desktop Morpheus page)
- "Set volume to 40", "Louder", "Quieter" (the round device)
- "Remember that …" (saved to memory even with auto-save off)
- "Look up card Liliana Vess", "Card Llanowar Elves" (from Scryfall, kept for a day)
- "How much have you cost this month?"
- "PC status", "Is my PC on?"
- "Set a timer for 10 minutes", "Set an alarm for 7 AM (every day)", "Snooze", "Stop", "Cancel my alarms": these ring on the
  round device itself, also without Wi-Fi.
- "How many steps today?", "Analog clock face", "Change the clock face", "Keep the clock on".
- "Remind me to call Mom at 5 pm", "Remind me to stretch in 20 minutes". These go straight onto your
  Google Calendar as a five-minute event with an alert, and don't mark you as busy. Say am or pm; a time that has passed means tomorrow.
  Anything less clear, or for another day, goes to Morpheus's brain.

If Claude can't answer (down, out of credit), a small free Cloudflare model answers instead. If the
day's free speech allowance runs out, the round device still shows the words.

### Memory

Morpheus remembers lasting things you tell it (people, projects, routines, preferences) on its own.
It also turns older conversation into short summaries. With every question it looks up the
memories closest in meaning and uses them. When many are close, a second free model picks the most useful. All your devices share one memory.

When a new fact makes an old one untrue ("my dentist is Dr. Park now"), the new one takes its place, whether you said it or edited it in
Drive. A small free model judges that, and it can be wrong, so the last 50 replaced facts stay readable under Memory on the desktop
Morpheus page. Forgetting a fact also deletes the versions it replaced.

The same memory is mirrored to an **Odie Memory** folder in your Google Drive, as `facts.md` and
`conversation-summaries.md`. Edit or delete a line there, or in `G:\My Drive\Odie Memory` on your
PC, and Morpheus picks up the change within 30 minutes, or right away with "Sync with Google Drive now".
Morpheus can only open files it made itself. You can turn auto-saving off on the Morpheus page or in the
phone app, and forget single memories there.

### Family

On the desktop app's **Family** page, invite the adults in your house by their Google email and
give each a monthly limit (default $5). They install the Morph phone app and sign in with their own
Google account. Each gets a private Morpheus: their own chat and memory (mirrored to their own Google
Drive), using your PC's AI when it's on and Claude through Cloudflare when it's off, counted
against their limit. Only you can change AI keys, tools, the round device and the family list; your
emergency stop pauses everyone. Removing someone deletes their Morpheus data on the Worker and signs
them out.

### Morning report

Around 7 AM Morpheus emails you a short report from your own Gmail to yourself: what changed on your PC
overnight (new skills and tools, with how to undo each), the round device's midnight update, facts that
replaced older ones, and spending. It only ever sends to your own address. If you signed in before this
existed, sign in with Google again once to allow it. Turn it off on the desktop app's Morpheus page.

### Table: the life counter

The round device is a Commander (or D&D) life counter. Swipe up from Morpheus to the stopwatch, then right.
Each player's wedge faces their seat; tap one to open that player, then turn your finger around the edge
(clockwise adds, one point per click) or tap +1 / -1. Changes go in as one after a moment, so a drag of 6 is
one line in the log and one undo. The chips below pick what you're counting: life, poison, commander damage
from each opponent (tap their chip again for their partner), Monarch and Initiative; in D&D, temp HP, spell
slots and class resources. The middle button has Next turn, Undo, dice, coin, random player, Day/Night, a
turn timer, Rematch, End game and Share.

Say it instead: "Kat took 6 from my commander", "I gain 3", "everyone loses 2", "Sam gets 2 poison", "I'm the
monarch", "next turn", "undo that", "roll a d20 plus 5", "flip a coin", "it's night", "Kat wins", "start a
commander game with Kat and Sam", "what's Kat's life", "who won the last game", "how many games has Sam won".

Other players don't need the app. Share (or a player's QR chip) shows a QR code; any phone camera opens it.
The watch link shows the whole table; a player's own link also lets them change their own life, poison and
the commander damage they take, and nothing else. Every link stops working when the game ends. In Morph,
Settings → Table shows the live game, your playgroup (names, colors, which one is you) and past games.

The game lives on the round device and in its flash, so it keeps counting without Wi-Fi and through a
restart; the phone and the links catch up when it's back online.

### Needs you

Morpheus can draft an email or plan a calendar event, but it never sends mail or changes your
calendar on its own (a reminder or timer you ask for in plain words is the one exception). When it wants to, the request waits in **Needs you** on the phone app's
home screen ("Send the email "Game night" to sam@example.com", with the subject and recipient
read from Gmail itself). Nothing happens until you tap **Approve**, and each tap does it once.
Deny or leave it, and it's gone after a week. The round device can ask, but only an app can
approve.

### Ask Morpheus from other apps

Share text or a link to **Ask Morpheus** from Android's share menu, or select text anywhere and
choose **Ask Morpheus**. It lands in the chat box for your question. In simple mode Morpheus answers
about it right away.

### Accessibility

- **Phone:** Settings, then Accessibility. **Simple mode** makes text a quarter bigger on top of
  Android's own text size, and leaves just the Morpheus and Settings tabs. **Hands-free conversation**
  listens again after Morpheus answers out loud; stay quiet to stop. TalkBack reads the connection
  status, the talk button and each new reply.
- **Desktop:** Settings, then Display, for larger text (Ctrl + and Ctrl - also zoom). There's a
  visible keyboard focus, and each page's heading is announced when it opens. Windows contrast
  themes and "more contrast" are followed. Works with Narrator and NVDA.
- **Round device:** a rising chirp means it's listening and a falling chirp means it's thinking,
  so you don't need to look at it. The screen dims after 30 seconds and turns off after 2 minutes;
  a touch or a new reply lights it again. A custom "Hey Morpheus" wake word is on its way: see
  [docs/hey-odie-wake-word.md](docs/hey-odie-wake-word.md).

### Automatic updates

Every build of `main` publishes a release with `version.txt` (the build number). Each Morpheus setup
checks it every 6 hours:

- **Round device:** it installs the new firmware over Wi-Fi at midnight where you live (the time zone on
  the Morpheus page), once you haven't talked to it for 2 minutes, and restarts. The phone app shows the
  next morning that it updated, and so does the morning report. A build that can't get back online within a minute
  rolls itself back to the previous one. The first install of this feature needs one USB flash
  from the desktop app's Round device page, because it adds the two update slots; Wi-Fi and the
  link are kept.
- **Desktop app:** it shows a Windows notification, waits until it isn't updating Odysseus or
  flashing the device, then swaps in the new exe and restarts. Odysseus keeps running.
- **Phone app:** the home screen shows "Morpheus build N is ready"; tap it, then tap Install when
  Android asks. Android doesn't let apps install themselves without that tap.
- **Worker:** Cloudflare Workers Builds (connected to this repo) deploys `relay/` on every
  push to `main`.

### Models and optional paid extras

The Worker's models are in `wrangler.toml`, under `[vars]`. Change one, push to `main`, and every app and the round device use it without a
new build. `relay/wrangler.toml` holds the same list; keep both alike (a test checks). A Claude model chosen on the Morpheus page, or a
model or price changed on the AI accounts page, still wins.

| Setting | What it does |
|---|---|
| `CLAUDE_MODEL` | Claude through Cloudflare. If its price differs, change the rates on the Usage page too. |
| `CLAUDE_CACHE_TTL` | How long Claude keeps the unchanging part of each request: `5m`, or `1h` if you ask things more than 5 minutes apart. |
| `SMALL_MODEL`, `EMBED_MODEL`, `RERANK_MODEL` | Free backup answers, finding memories, and picking the best ones (`""` turns that off). |
| `STT_MODEL`, `STT_FALLBACK_MODEL`, `TTS_MODEL` | Hearing and speaking. |
| `[vars.PC_MODELS]` | Models and prices the AI accounts on your PC start from. |

These are **off** until you turn them on. They cost money, count toward your monthly budget, and stop when it's used up:

| Extra | Turn it on | Good to know |
|---|---|---|
| **Fast lane:** a quick AI for short questions to the round device | `FAST_LLM_PROVIDER = "groq"` and `npx wrangler secret put GROQ_API_KEY`, or `"gemini"` and `GEMINI_API_KEY`; set `FAST_LLM_MODEL` and its two prices | It goes before your PC, so your question, recent chat and matching memories go to that company. It hands over anything that needs your calendar, email or other tools. It's never used when the brain is set to Odysseus only. |
| **Better voice** on the round device | `PAID_TTS_PROVIDER = "aura-2"` (no key), or `"elevenlabs"` with `ELEVENLABS_VOICE_ID` and `npx wrangler secret put ELEVENLABS_API_KEY`; set `PAID_TTS_USD_PER_1K` | What it says goes to that company. If it fails, the usual voice carries on; if that fails too, the words still show. |

### Voice speed

The round device opens its connection and streams your words to the Worker while you talk, and
keeps the connection for the next question. The Worker uses Whisper large-v3 turbo (with the
original Whisper as a backup), and spoken replies are capped at about two sentences.

Morpheus starts talking before the whole answer is written: each sentence is turned into speech as soon as it's done,
and the next ones follow in order. When you start talking, the Worker also tells your PC to load its model. **Usage and
costs → How fast Morpheus answers** shows how long each step typically takes. It keeps times only, never your words.
A device without this update still gets its answer the old way, all at once.

### AI accounts (keys stay on your PC)

The desktop app's **AI accounts** page holds your Claude, Gemini and OpenAI API keys, encrypted
with Windows DPAPI. They never go to the Worker, Google Drive or the phone. With the **Auto** brain
(the default), Morpheus asks your PC first. The PC tries Odysseus (free), then Gemini, Claude and
OpenAI, skipping any AI without a key or over its monthly limit, and tells the Worker the cost.
When the PC is off, Morpheus falls back to Claude through Cloudflare.
**Test** lists the provider's models, so it never costs anything. Each phone answer shows which
AI replied and what it cost. **Emergency stop** pauses every AI answer, on the PC and the Worker,
until you resume; quick commands still work. Claude Pro or Google AI Pro subscriptions are not API
keys; create keys in each provider's console.

## Download

Get both files from the **[Latest build release](https://github.com/nickjcherms-debug/odysseus-companion/releases/latest)**:

- `OdysseusDesktop.exe`: the Windows app
- `app-release.apk`: Morpheus for Android

Every push to `main` builds and tests both apps on GitHub and updates that release.

**Morpheus updates** install over the old app once the permanent signing key is saved as repository secrets (`ANDROID_KEYSTORE_BASE64`, `ANDROID_KEYSTORE_PASSWORD`, `ANDROID_KEY_ALIAS`, `ANDROID_KEY_PASSWORD`). Every build gets a higher build number, and Morpheus checks for new builds under **Settings → App updates**. Without those secrets, builds use a temporary key and need a fresh install.

## Set up the desktop app

1. Odysseus must have been installed once with `launch-windows.ps1` (that creates its `venv` folder). Close the PowerShell window that runs it.
2. Run `OdysseusDesktop.exe`. It assumes Odysseus is in `D:\odysseus` and uses port 7000; change these under **Settings**.
3. Under **Settings**, turn on **Open this app when I sign in to Windows** so Odysseus starts after a reboot without PowerShell.

Closing the window keeps the app in the tray. The tray menu has **Quit (keep Odysseus running)** and **Quit and stop Odysseus**.

## How tested updates work

**Updates → Check GitHub now** runs `git fetch` in your Odysseus folder. If the branch it follows has new commits:

1. **Test this update** copies that version into a separate test folder (default `D:\odysseus-update-test`) and gives it its own copy of your data folder. Your real data is never opened by the test. It then installs that version's packages in its own `venv`, starts it on port 7100 and checks that:
   - the server answers (`/api/health`),
   - the database and data folder are ready (`/api/ready`),
   - the login page loads,
   - phone pairing is still there (`/api/companion/ping`).
2. If every check passes, **Apply update** stops your server, records the current version, fast-forwards your folder to the tested version, reinstalls packages, restarts and runs the same checks. If any check fails after applying, the previous version is put back automatically.
3. If the test fails, the update is **held back**. You can read the log, test again later, skip that version, or apply it anyway (it still rolls back on its own if the restarted server fails).
4. **Roll back** returns to the version from before the last update.

Optional: test new versions every night at 3 AM, and apply versions that pass without asking.

Your own edits inside the Odysseus folder are protected. Apply uses `git merge --ff-only` and rollback uses `git reset --keep`, and both stop rather than overwrite local changes. The data copy can be large if your data folder holds big files. If Odysseus is set up with an outside ChromaDB server (`CHROMADB_HOST`), the test copy connects to that same server, but the checks only read from it.

## Phone from anywhere: your own relay

```
Morpheus (phone) ──wss──▶  Morpheus relay (your Cloudflare account)  ◀──wss── Odysseus desktop app ──▶ Odysseus (127.0.0.1)
             └──────────── end-to-end encrypted: the relay only passes sealed messages ────────────┘
```

**How it stays private**
- Pairing shows a QR code on your PC with a fresh 32-byte key for that phone. The key never goes through the relay.
- Every connection makes new keys (HKDF-SHA256), and every message is sealed with ChaCha20-Poly1305 and numbered, so the relay can't read, change or replay anything.
- The relay admits a phone only if your PC has registered it. Removing a phone in the desktop app disconnects it at once, and the app also tries to revoke its Odysseus token.
- The desktop app forwards only the calls Morpheus uses (ping, models, start a chat, send a message), and only with the phone's own Odysseus token. Odysseus's login still applies.
- The app refuses to connect if Odysseus's `.env` has `LOCALHOST_BYPASS=true` or `AUTH_ENABLED=false`, because relay traffic reaches Odysseus from the PC itself.
- Only a PC holding your **registration key** can claim a room on your relay, so other people can't use it.

**Deploy the relay once** (needs Node.js 22 or newer; uses Cloudflare's free plan, which supports this kind of Worker):

```powershell
cd relay
npm install
npx wrangler login                        # opens Cloudflare in your browser
npx wrangler deploy                       # prints your relay address, e.g. https://odie-relay.<you>.workers.dev
npx wrangler secret put REGISTRATION_KEY  # type a long random phrase and keep it somewhere safe
```

To have it redeploy on every push, connect this repository to the Worker in the Cloudflare dashboard (Workers Builds; it uses the root `wrangler.toml`).

**Connect the PC and pair a phone**
1. Desktop app → **Phone** → paste the relay address and the registration key, tick **Keep this PC connected**, and save. The status should change to **Connected**.
2. Type a name for the phone and press **Pair a phone**. Odysseus opens in a window. If it asks, sign in as the admin and press **Pair a phone** again.
3. In Morpheus, tap **Scan pairing code**. Close the code on the PC once it's scanned.

Morpheus does speech recognition and read-aloud on the phone, and sends only text to Odysseus.

## Develop

```bash
# relay: run locally and test the whole path (relay + desktop connector + simulated phone)
cd relay && npm install && echo 'REGISTRATION_KEY="test-register-key"' > .dev.vars && npx wrangler dev --port 8787
ODIE_TEST_RELAY=http://127.0.0.1:8787 python -m pytest -q desktop/tests/test_relay.py
```

```powershell
# desktop
cd desktop
python -m pip install -r requirements.txt pytest
python run_odysseus.py          # run from source
python -m pytest -q tests       # start/stop + test/apply/rollback against a fake Odysseus
.\build.ps1                     # dist\OdysseusDesktop.exe
```

```bash
# phone (Flutter)
cd phone
flutter create --platforms=android --org com.odysseus.companion --project-name odie .
rm -f test/widget_test.dart
python3 tool/patch_android.py .
flutter test && flutter build apk --release
```

## Not built yet

- A desktop quick launcher and a small always-on-top Morpheus window on the PC
- Pushing Odysseus notifications to the phone
- An Android home-screen widget for push-to-talk
- The round device talking straight to the PC at home, without the Worker in between
- The custom "Hey Morpheus" wake word (waiting on Espressif; see [docs/hey-odie-wake-word.md](docs/hey-odie-wake-word.md))
- Approving the Needs you list from the desktop app (for now it's in the phone app)
