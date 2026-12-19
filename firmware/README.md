# Odie device firmware

Firmware for the Waveshare **ESP32-S3-Touch-AMOLED-1.75C** round screen.

**Step 1 (this build):** hold the screen and talk, then let go. Odie sends what you said to your
Cloudflare Worker (`/odie/talk` in `relay/`). The Worker turns it into text, gets a short reply
from Claude, and streams the spoken answer back. Odie's face changes to match the reply.

Not in this step yet: the "Hey Odie" wake word, raise to wake, Bluetooth through the phone,
your custom voice, and tools (Gmail, GitHub, MTG and the rest).

## 1. Set up the Worker (once)

From the `relay/` folder:

```
npx wrangler secret put ANTHROPIC_API_KEY     # your Anthropic API key
npx wrangler secret put ODIE_DEVICE_TOKEN     # make up a long random string, e.g. 40+ characters
npx wrangler deploy
```

Workers AI (speech to text and the voice) is billed to your Cloudflare account. Claude is billed
to your Anthropic account. Optional: `ODIE_MODEL` picks a different Claude model.

## 2. Build and flash

Install [ESP-IDF v5.5.5](https://docs.espressif.com/projects/esp-idf/en/v5.5.5/esp32s3/get-started/)
on Windows (the ESP-IDF installer gives you an "ESP-IDF PowerShell" shortcut). Then, in this folder:

```
idf.py set-target esp32s3
idf.py menuconfig          # Odie -> Wi-Fi name, Wi-Fi password, Worker address, device token
idf.py build flash monitor
```

Plug the board in with a USB-C data cable. If flashing doesn't start, hold BOOT while pressing
reset, then try again.

Your Wi-Fi password and token stay in `sdkconfig`, which git ignores, so they never reach GitHub.

## Faces

`main/faces/*.png` are drawn from the "Odie character previews" design. To redraw them after a
design change: `pip install cairosvg`, then `python tools/make_faces.py`.

## Things to tune on the real board

- Microphone gain (`esp_codec_dev_set_in_gain`, now 30 dB) if Odie mishears you or the sound clips.
- Speaker volume (`esp_codec_dev_set_out_vol`, now 75).
