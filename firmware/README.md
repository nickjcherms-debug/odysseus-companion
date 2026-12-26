# Morpheus device firmware

Firmware for the Waveshare **ESP32-S3-Touch-AMOLED-1.75C** round screen.

Say **"Hey Morpheus"**, wait for the chirp and ask. Stop talking and it answers. Or hold the screen and talk, then let go. Morpheus sends what you said to your Cloudflare Worker
(`/odie/talk` in `relay/`). The Worker turns it into text, gets a reply from Morpheus's brain (Claude,
or Odysseus on your PC), and streams the spoken answer back. Morpheus's face changes to match.

Not yet: raise to wake, Bluetooth through the phone, and your custom voice.

## Set it up

Use the desktop app (Odysseus Companion). The **Round device** page flashes the newest firmware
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

## Faces

`main/faces/*.png` are drawn from the "Morpheus character previews" design. To redraw them after a
design change: `pip install cairosvg`, then `python tools/make_faces.py`.

## The wake word

`main/hey_morpheus.tflite` is a small microWakeWord model. It listens on the board; nothing is sent until it hears "Hey Morpheus" and
you start talking. It was trained on December 26, 2026 with computer-made speech in about 1,100 voices, mixed with music and room echo.

Tested with `wake.cc` itself, built for a PC, on about 100 voices it never trained on: it woke for 98% in a quiet room and 92% over
music, and for 1% of sound-alikes such as "hey Orpheus". In 5.3 hours of recorded dinner parties it woke by mistake about once every
two hours. **It hasn't been tried on the real board or with your own voice yet.** `CUTOFF` in `wake.cc` sets how sure it must be.

The scripts that made it are in `tools/wake/`. Some of the sounds they download may only be used for non-commercial projects, so
train again with other sounds before selling anything that uses this model.

## Things to tune on the real board

- Microphone gain (`esp_codec_dev_set_in_gain`, now 30 dB) if Morpheus mishears you or the sound clips.
- Speaker volume (`esp_codec_dev_set_out_vol`, now 75).
