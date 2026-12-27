# Morpheus device firmware

Firmware for the Waveshare **ESP32-S3-Touch-AMOLED-1.75C** round screen.

Say **"Hey Morpheus"**, wait for the chirp and ask. Stop talking and it answers. Or hold the screen and talk, then let go. Morpheus sends what you said to your Cloudflare Worker
(`/odie/talk` in `relay/`). The Worker turns it into text, gets a reply from Morpheus's brain (Claude,
or Odysseus on your PC), and streams the spoken answer back. Morpheus's face changes to match.

**Interrupt it** by saying "Hey Morpheus" while it talks (it cancels its own voice to hear you), or tap the screen to stop it.
The battery level shows at the top; it warns at 15% and rests in carry mode (below) after 10 minutes on
the battery without a touch or a question. Hold the power button 4 seconds to switch it off, press it to switch it on. Ask Morpheus to "dim the screen", "set brightness to 40",
"turn the screen off", "restart yourself", "what's your battery" or "set up Wi-Fi".

**Watch features.** Morpheus is the home screen; "Hey Morpheus" brings it back from any page. Swipe up for a stopwatch and your
timers and alarms, which ring on the device, keep working without Wi-Fi, and stop or snooze with a tap or by voice. The screen lights
up while one rings, unless the device is face down. While charging,
the screen dims to a clock instead of going dark (say "keep the clock on" for always, on the battery too). Prefer a clock as the home
screen? Say "digital clock face" or "analog clock face", or choose in the phone app (Settings, Round device). Steps are counted while
you carry it and start again at midnight. The time comes from the internet and is kept by the board's clock chip when offline.

Not yet: raise to wake and your custom voice. Echo cancelling, the battery settings and Bluetooth set-up build on
[xiaozhi-esp32](https://github.com/78/xiaozhi-esp32); see [THIRD_PARTY.md](THIRD_PARTY.md).

## Set it up

**Wi-Fi on the screen:** a device with no Wi-Fi (or one that can't join its network for a minute) opens a Wi-Fi page by
itself: tap your network, type the password on the keyboard (the eye shows what you typed) and tap the check key. It joins,
saves it and restarts. Open it any time with the Wi-Fi button on the stopwatch page (swipe up from Morpheus), or say
"set up Wi-Fi". Networks with no name (hidden) can be set from the phone or over USB instead.

**Flashing without the desktop app:** in Chrome or Edge, open https://espressif.github.io/esptool-js/, connect at 921600,
add `Morpheus-firmware-full.bin` at address `0x0` and Program. This full image starts fresh: Wi-Fi, the link and saved
games are cleared, so choose Wi-Fi on the screen and link it again afterwards.

**Wi-Fi from your phone:** a device with no Wi-Fi shows "Wi-Fi set-up" and a 4-digit code. In the Morph phone app, open
Settings, then **Round device Wi-Fi**, pick the device, type the code, choose your network and enter its password. It's encrypted
over Bluetooth, and the device ignores anyone without the code (a new code appears after five wrong tries). For
a device that already has Wi-Fi, say "set up Wi-Fi" or tap Settings, **Bluetooth set-up**: it restarts into set-up, and goes
back to normal by itself after 10 minutes. It needs 2.4 GHz Wi-Fi.

**Your phone's connection when there's no Wi-Fi:** turn on the phone's hotspot (2.4 GHz) once and choose it on the Wi-Fi
page. The device keeps the network it had as well, and whenever one is out of reach it tries the other.

Or use the desktop app (Odysseus Companion). The **Round device** page flashes the newest firmware
from the GitHub release over USB-C and sends your Wi-Fi and Worker address. Then Morpheus shows a
6-letter link code; enter it on the desktop app's Morpheus page or in the phone app. See the
"Set up Morpheus with Google sign-in" section in the top-level README first.

The firmware keeps Wi-Fi, the Worker address and its device token in its own storage (NVS).
Flashing from the desktop app leaves them in place. To unlink it, remove it from "Signed-in
devices"; it then shows a new code.

USB set-up commands (115200 baud, one per line, each answers `ok`):
`ssid <name>`, `pass <password>`, `url https://…`, `unlink`, `restart`, `info`.

## Build it yourself

Install [ESP-IDF v5.5.5](https://docs.espressif.com/projects/esp-idf/en/v5.5.5/esp32s3/get-started/), then in this folder:

```
idf.py set-target esp32s3
idf.py build flash monitor
```

If flashing doesn't start, hold BOOT while you plug the board in.

## BOOT button: apps, volume and Settings

Press BOOT for the volume slider and the app list; press it again, from anywhere, to go back to Morpheus. **Settings** has
Wi-Fi, Bluetooth set-up, unlinking, brightness, home screen, always-on clock, volume, "Hey Morpheus" on or off, battery,
carry mode, checking for an update now, and restart (`main/settings.c`). Alarms and timers ring even at volume 0.

## Faces

`main/faces/*.png` are drawn from the "Morpheus character previews" design. To redraw them after a
design change: `pip install cairosvg`, then `python tools/make_faces.py`.

## The wake word

`main/hey_morpheus.tflite` is a small microWakeWord model. It listens on the board; nothing is sent until it hears "Hey Morpheus" and
you start talking. It was trained on December 26, 2026 with computer-made speech in about 1,100 voices, mixed with music and room echo.

Tested with `wake.cc` itself, built for a PC, on about 100 voices it never trained on: it woke for 98% in a quiet room and 91% over
music, and for 1% of sound-alikes such as "hey Orpheus". In 5.3 hours of recorded dinner parties it woke by mistake about once every
two hours. **It hasn't been tried on the real board or with your own voice yet.** `CUTOFF` in `wake.cc` sets how sure it must be.

The scripts that made it are in `tools/wake/`. Some of the sounds they download may only be used for non-commercial projects, so
train again with other sounds before selling anything that uses this model.

## Table

`main/game.c` holds the life counter's rules and has no LVGL or network in it, so it's tested on a PC:
`cc -Imain -I$IDF_PATH/components/json/cJSON tools/game/game_test.c main/game.c $IDF_PATH/components/json/cJSON/cJSON.c -lm && ./a.out`.
`main/table.c` draws it (tile right of the stopwatch), saves it to flash after each change, sends it to the
Worker and waits there for changes from the phone and the players' links.

## Motion, living faces, robot eyes, battery saver (ideas from RIG-Omni)

- **Motion** (`main/gesture.c`, tested in `tools/gesture`): pick it up and the screen wakes; put it face down for
  1.5 s and it goes dark, stops talking and stops listening for "Hey Morpheus" until it's turned back over;
  shake it to snooze a ringing alarm or timer (face down stops it). Which way is "up" is learned from touches.
- **Living faces**: Morpheus floats gently; a pink ring glows while it listens (slow) or talks (quick); a spinner
  while it thinks. Decoded faces are kept in external RAM (3 MB picture cache) so this costs little.
- **Robot eyes**: RIG-Omni's animated expressions as a home screen choice ("switch to robot eyes", or Settings,
  Home screen). 240x240 originals drawn at 464x464, about 12 frames a second while the home screen is on.
- **Carry mode**: on the battery, 10 minutes after you last touched or talked to it (being carried doesn't count), the
  screen, microphones, speaker and Wi-Fi go off and the chip sleeps. Alarms and timers still ring and steps still count.
  **"Hey Morpheus" doesn't work until you wake it**: touch the screen or press BOOT; plugging it in wakes it too.
  Every 15 minutes it checks in with the Worker, so an alarm set from the phone can take that long to arrive.
  It stays awake while the clock is always on ("keep the clock on"), during a Table game and during Wi-Fi set-up.
  It can't install updates while it rests: they go in at midnight when it's charging or in use. If it ever crashes
  asleep, it stops using carry mode until it's switched off and on, and goes back to switching off after 30 minutes
  (but not while a timer or alarm is set).
- **If it keeps restarting**: after 3 starts in a row that didn't last a minute, it stops and shows why: a code, and where
  it crashed. Hold the screen to try again. A photo of that screen is enough to find the line of code.
- **Battery saver**: on battery with the screen off, the chip runs at 160 MHz instead of 240.

## Things to tune on the real board

- Table: the dial step (6 degrees a point), the 1.5 s before a change goes in, and the click's loudness.

- Carry mode (`carry` in `main/main.c`): not tried on the real board yet. Check that a touch wakes it, that an alarm rings
  on time, and how much battery a night takes.
- Microphone gain (`esp_codec_dev_set_in_gain`, now 30 dB) if Morpheus mishears you or the sound clips.
- Internal RAM: `heap_caps_get_minimum_free_size(MALLOC_CAP_INTERNAL)` after a few minutes of use. Simulated, it stays above
  8 KB with 20 KB set aside for the radio. Secure connections are opened one at a time (`net.h`) to keep it there.
