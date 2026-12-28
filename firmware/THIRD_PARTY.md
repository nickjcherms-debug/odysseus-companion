# Code from other projects

- `main/audio.c` (duplex sound setup with the echo reference) and `main/power.c` (battery chip settings) are adapted from
  [xiaozhi-esp32](https://github.com/78/xiaozhi-esp32), under the MIT License below.
- `main/blufi/` is ESP-IDF v5.5.5's BluFi example, unchanged (Unlicense OR CC0-1.0).
- Echo cancelling and voice detection are Espressif's [ESP-SR](https://github.com/espressif/esp-sr) (its own license, for Espressif chips).

```
MIT License

Copyright (c) 2025 Shenzhen Xinzhi Future Technology Co., Ltd.
Copyright (c) 2025 Project Contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## RIG-Omni (Apache License 2.0)

https://github.com/ (RIG-Omni, "An Open-Source ESP32-S3 Firmware for Multipurpose Intelligent Robots"),
Copyright 2024-2026 RIG-Omni Contributors, licensed under the Apache License, Version 2.0
(https://www.apache.org/licenses/LICENSE-2.0).

Used here:
- `main/robot/*.eaf`: six of its animated expressions (neutral, listen, thinking, happy, confused, confident),
  unchanged, shown as the "Robot eyes" home screen.
- `main/eaf.c`: our own player for that format, written from the layout in its `tools/analyze_eaf.py`.
- The idea of gestures from its motion-chip code (`main/gesture.c` is our own).

## Muse Gadget SDK

Copyright (c) Meta Platforms, Inc. and affiliates, Apache License 2.0 (https://github.com/facebookincubator/muse-gadget-sdk).

- `device/build.sh` fetches it at a fixed version and builds the Morpheus 2 firmware from it. Its avatar isn't used.
- `phone/lib/gadget.dart` follows its published Bluetooth protocol; `phone/test/gadget/mg-token-proof-v1.json` is its test file.
- `phone/lib/sbc.dart` is our own, written from the Bluetooth A2DP specification and checked against Google's libsbc.
