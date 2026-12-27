# Overnight self-improver, PowerShell coder, and pictures in chat: approved design

Approved by the owner on 2026-12-26. Builds on #27 (faster answers), #28 (upgrades) and #29 (midnight updates, morning report).

## Order
1. Pictures in ordinary chat, like ChatGPT ("make me a picture of…" goes to the picture maker; the result appears in the conversation; follow-ups change it).
2. Overnight self-improver.
3. PowerShell coder.

## Overnight self-improver (owner's answers)
- Runs when the PC has been idle 30 minutes (no time window).
- One change at a time: a skill or connector from GitHub, a better prompt, a faster setting.
- Tested in the sealed Studio workspace against fixed tests it can't edit. Kept only if quality scores and the speed timings (`/api/speed`) improve; otherwise undone.
- **Adds skills and tools by itself.** Changes to Morph's own code come as pull requests the owner merges. It never merges.
- Only free, open-license things. It never signs in anywhere, never spends money, never sends the owner's information out, never edits its own tests, safety rules, budget or approvals.
- Every kept change is posted to the Worker's `POST /api/changes` as `{what, why, undo}`, so it shows in the 7 AM email (#29).
- First things to add (owner picked all four): Playwright MCP (check pages it builds), Blender MCP (3D), Three.js and game-building skills, GEPA (improve its own skills against held-out tests). Check each license before installing; skip any without an open license and say so in the report.

## PowerShell coder (owner's answers)
- Works anywhere under the owner's user folder. Never outside it, never with admin rights, never inside credential folders (`.ssh`, browser profiles, Windows credential stores, Morph's own key files).
- Runs freely: listing, reading, searching, building, running tests.
- Asks first (a click in Morph, the same approval cards as Studio): writing, deleting or moving files, installing anything, network access, `git push`.
- Changes to Morph's own code go through pull requests.

## Already decided earlier
- Morning report: from the owner's Gmail to themselves, around 7 AM (#29).
- Round device updates itself at midnight; the phone only reports (#29).
