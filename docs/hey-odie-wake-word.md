# Getting a custom "Hey Odie" wake word

The round device listens for its wake word with Espressif's WakeNet (part of ESP-SR), which runs
on the ESP32-S3 itself. Only Espressif can train a new wake word. This page is what to send them
and what happens after.

## What to ask for

Espressif offers two routes:

- **Trained from synthetic speech (TTS samples).** Espressif generates the voices. This route
  supports English, needs no recordings from you, and is usually quicker and cheaper.
- **Trained from recordings you provide.** At least 20,000 qualified recordings, two to three
  weeks of training, and a fee.

Ask for the first route.

## Email to send

To: sales@espressif.com
Subject: Custom WakeNet wake word for ESP32-S3: "Hey Odie"

> Hello,
>
> I'm building a personal voice assistant on the Waveshare ESP32-S3-Touch-AMOLED-1.75C board
> (ESP32-S3R8, 8 MB PSRAM, 16 MB flash, two microphones through an ES7210, ESP-IDF 5.5, ESP-SR 2.x).
> I'd like a custom English wake word, "Hey Odie" (pronounced "hay OH-dee"), trained from TTS
> samples, as a WakeNet9 model for the ESP32-S3.
>
> It's a small personal project: a handful of devices for my family, not mass production.
> Could you tell me the price and timeline, and what you need from me?
>
> Thank you,
> [your name]

## After Espressif sends the model

1. Add the model files they send to `firmware/models/` (or send them to Claude) and say
   "add the Hey Odie wake word".
2. The firmware already reserves a `model` partition (0xC20000, about 4 MB) for it, so no new
   partition layout is needed. The model is flashed once from the desktop app's Round device page.
3. Hands-free then works like this: say "Hey Odie", hear the listening chirp, ask your question.
   Holding the screen keeps working too.

Until then, use the round device by holding its screen while you talk, and use hands-free
conversation in the phone app (Settings, then Accessibility).
