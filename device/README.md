# Morpheus 2 for the round device (step 1)

The round device talks to Morpheus through the Morph app over Bluetooth. Its Wi-Fi never starts. It's built from Meta's
[Muse Gadget SDK](https://github.com/facebookincubator/muse-gadget-sdk) (Apache-2.0) at a fixed version, for the
**Waveshare ESP32-S3-Touch-AMOLED-1.75C** only. It uses no Muse account, SDK token or Meta server.

## Install it

This replaces what's on the device. Wi-Fi, the link to your account and saved life counter games on it are cleared.

1. In Chrome or Edge on a computer, open https://espressif.github.io/esptool-js/ and plug the device in over USB.
2. Connect at 921600. Erase the flash, add `Morpheus2-full.bin` at address `0x0`, then Program.
3. The device shows a square code. In Morph, open Settings, **Round device link**, then **Scan the code**.
4. Hold the **top button**, ask something, and let go.

To go back, install `odie-firmware.bin` from the releases page the same way.

## Works now

- Hold the top button to talk; pressing it during an answer stops the answer.
- Volume (drag on the face, or in Morph), clock, battery, brightness, screen sleep, lift to wake.
- Pairing with one phone. "Reset pairing" in the device's Settings makes a new code.

## Not yet

"Hey Morpheus", timers and alarms, the life counter, widgets, media controls, notifications, Wi-Fi without the phone, and
live conversation through the home PC. If you ask for a timer, Morpheus may say it's set, but **nothing will ring**.
Morph must be open on the phone. New versions are installed over USB, like the first one.

## How it's made

`build.sh` fetches the SDK, applies `patch.py`, adds `sdkconfig.morpheus`, the faces and `morpheus_pair.c`, and builds
`out/Morpheus2-full.bin`. It needs ESP-IDF v6.0.3 and Pillow. The phone side is `phone/lib/gadget.dart` (the protocol),
`sbc.dart` (sound) and `gadget_link.dart` (Bluetooth).

The pairing key is made on the device and shown only in its own code. Until a phone has it, the microphone stays closed.
The Bluetooth link itself isn't encrypted yet: someone nearby with radio equipment could listen in on it.
