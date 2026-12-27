# Pixel Watch features for the round device: design for approval

The owner's answers (2026-12-26): notifications with voice replies, media controls, find my phone, incoming calls; timers,
alarms and stopwatch on the device, clock faces, step count; carried around (not worn, not left on a desk); notifications
only from apps the owner switches on; link the phone and device over Bluetooth nearby and the Worker otherwise.

Not possible on this board: Play Store apps on the device, heart rate, Wallet, GPS, vibration. Not chosen: pick-up-to-wake.

## Order (each a pull request)
1. **On the device, no phone needed:** real time (internet time, kept by the board's clock chip when offline), timers, alarms and a
   stopwatch that ring on the device, three clock faces plus an always-on dim clock, and steps from the motion chip's pedometer.
2. **Phone features through the Worker:** a live connection from the device and from the phone app to the Worker, so
   notifications, calls, media and find-my-phone arrive within a second. Works on home Wi-Fi or the phone's hotspot.
3. **Direct Bluetooth:** the same messages over Bluetooth when the phone is near, so phone features work with no internet.
   Built after 1 and 2 are tested on the board, because Bluetooth staying on costs memory and battery.

## Phone (Morph on Android)
- A notification listener (Android's own permission screen, "Notification access"). Morph lists apps; each is off until switched on.
- **Notifications:** app, title and text go to the device; dismissing on the device dismisses on the phone.
- **Voice replies:** for apps that support replying, you speak, the device shows the words, and **it sends only when you tap Send**.
- **Calls:** the phone app's call alert gives the caller's name, with Decline (the dialer's own button) and Silence.
- **Media:** the playing app's title, artist and small cover; play/pause, next, previous and volume, using Android's media controls.
- **Find my phone:** plays an alarm at full volume, on silent too, until stopped on either device or after 30 s.
- Android may delay the phone's connection while it's idle (Doze). Bluetooth (step 3) avoids that when nearby.

## Device
- Notification card over the face; swipe away; a list page of the last 20. Calls fill the screen with a ring on the speaker.
- Media page with cover and buttons. Timers, alarms and stopwatch pages; alarms snooze or stop by tap or voice.
- Faces: Morpheus with the time, big digital, analog. Choose by voice ("change the clock face") or in Morph.
  Always-on dim clock while charging; on the battery, dim for 2 minutes and then off (a setting can keep it on).
- Steps reset at midnight. "How many steps today?" works; a week of daily totals is kept by the Worker.
- Voice: "set a timer for 10 minutes" and "set an alarm for 7 AM" now ring on the device. Reminders with a task still go to the
  calendar. New free quick commands: "find my phone", "pause", "next song", "how many steps".

## Privacy
- Notification and message text passes through the Worker only in transit: never stored, logged, remembered or summarized.
  Over Bluetooth it never leaves the two devices.
- Only the owner's phone and device. Family members' accounts don't get this.
- Bluetooth pairing uses a 6-digit code on the round screen (LE Secure Connections).

## Left to the builder
Message formats, screen layouts, the Kotlin code added through `tool/patch_android.py`, and the pedometer's sensitivity
for being carried, with values to retune on the real board.
