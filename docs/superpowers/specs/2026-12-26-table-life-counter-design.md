# Table: Commander life counter on the round device (ideas from Soul Dial)

## Why
Nick plays Commander with a regular group. He wants the round device to be the life counter at the table, with the Soul Dial features, run by touch and by voice, and followed on phones.

## Goals
- 1–6 players (4 by default) as wedges around the screen, each wedge turned to face its seat. Tap a wedge to open that player full-screen.
- Life: drag around the edge (one click sound per point) or tap + / −. Start at 40 (Commander) or 20 (Standard).
- Commander damage from each opponent, partners counted apart; a switch for whether it also lowers life (on by default). 21 from one commander or 10 poison = out (shown, never forced).
- Poison, Monarch, Initiative (one holder each, passed by tapping), Day/Night.
- Turn order, Next Turn, a turn timer (off, or 1–10 minutes, chime at the end).
- Undo (last 50 actions) and a game log.
- Dice (d4, d6, d8, d10, d12, d20, d100), coin flip, random player; the device's hardware random numbers.
- Voice through Morpheus: "Kat took 6 from my commander", "I gain 3", "everyone loses 2", "next turn", "roll a d20", "who's the monarch".
- Playgroup saved once (names and colors, set on the phone or by voice); pick who plays each game.
- Live table on the phone: the Morph app shows the game and can change it. Each player can follow on their own phone through a read-only link that shows names and totals only and stops working when the game ends.
- Morpheus keeps each finished game (players, commanders if given, winner, length) so Nick can ask about past games.
- D&D mode: a party of up to 6 with hit points, temporary hit points, spell slots by level, class resources, and dice with modifiers.

## Non-goals
Snake and other mini-games; tracking cards in play; rules checking; synced dials per seat.

## Approaches
1. **The device owns the game, the Worker keeps a copy (picked).** Works at a table with no Wi-Fi; the phone and links catch up when it's back. Two places to keep in step, solved by numbering every change.
2. The Worker owns the game. Simplest syncing, but the counter stops when Wi-Fi drops.
3. The phone owns the game and the device only shows it. Needs the phone out all game.

## How it works
- Device: a new Table page next to the widgets. State and the undo list live in memory and are saved to flash after each change, so a restart keeps the game.
- Each change is an action with a number (`life`, `cmd`, `poison`, `token`, `turn`, `undo`...). The device sends actions to the Worker over a WebSocket while a game is open; the phone sends its actions the same way and the device applies them in order. The same live link is what watch part B needs.
- Worker: playgroup and past games in the Account store; a `table` rule for the voice phrases (names matched to the playgroup); `GET /t/<code>` serves the read-only page (random 10-character code, plain text only).
- Phone: a Table screen (game view, playgroup, history) and a Share button for the link.

## Safety
Only the owner's phone and device can change a game. The shared page shows names and numbers, never anything else, and dies with the game. Nothing here costs money.

## Left to the builder
Exact wedge layout and colors (pink on near-black like the rest), drag sensitivity, the timer chime.

## Hardware notes
The board has no vibration motor, so "haptics" are click sounds through the speaker. Six wedges on a 1.75" screen are small; the full-screen player view is how six players stay usable.
