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

## Things to tune on the real board

- Microphone gain (`esp_codec_dev_set_in_gain`, now 30 dB) if Morpheus mishears you or the sound clips.
- Speaker volume (`esp_codec_dev_set_out_vol`, now 75).
