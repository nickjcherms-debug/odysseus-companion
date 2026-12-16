# Odysseus Companion

Two apps for a self-hosted [Odysseus](https://github.com/odysseus-dev/odysseus) server:

| | What it is |
|---|---|
| **`desktop/`** – OdysseusDesktop.exe | A Windows window and tray icon in place of the PowerShell launcher. Starts and stops Odysseus in the background, opens the chat, pairs your phone, turns on phone access over Tailscale, and **tests each Odysseus update in a separate copy before it touches your real install**. |
| **`phone/`** – Odie (Android .apk) | The Odie companion: hold to talk, read-aloud replies, a chat tab and settings. Connects to your home PC through Tailscale, so it also works on cellular. |

Both talk to Odysseus through its own companion API (`/api/companion/*`, `/api/session`, `/api/chat`) with a pairing token, and Odysseus's login stays on.

## Download

Get both files from the **[Latest build release](https://github.com/nickjcherms-debug/odysseus-companion/releases/latest)**:

- `OdysseusDesktop.exe`: the Windows app
- `app-release.apk`: Odie for Android

Every push to `main` builds and tests both apps on GitHub and updates that release.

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

## Set up the phone

1. Install **Tailscale** on the PC and on the phone, and sign in to the same account on both.
2. In the desktop app, go to **Phone**, press **Find it** to fill in the PC's Tailscale address (100.x.y.z), tick **Let my phone reach Odysseus** and save. Odysseus restarts and listens on all of the PC's network addresses, with its login still on. Press **Allow only Tailscale devices** to add a Windows Firewall rule for the port (Windows asks for permission).
3. Install the APK on the phone (allow installs from your browser or file manager when asked).
4. In the desktop app press **Show pairing code**, sign in as the Odysseus admin, create a code, and scan it in Odie. Each code works once. To revoke one, go to Odysseus **Settings → API tokens**.

Odie does speech recognition and read-aloud on the phone. It sends only text to Odysseus.

> The APK is signed with a temporary key that changes on each build, so to install a newer build you'll first need to uninstall the old one. If you want updates to install over the old app, add a permanent signing key as a GitHub secret.

## Develop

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

- The custom chat design (the Chat tab opens Odysseus's own chat for now)
- Desktop quick launcher and desktop companion window
- Round-screen settings in the phone app, and test-before-push for the round-screen firmware and the APK

