#!/bin/bash
# Builds Morpheus 2 for the Waveshare ESP32-S3-Touch-AMOLED-1.75C: Meta's Muse Gadget SDK (Apache-2.0) at a fixed
# version, with this folder's changes. Needs ESP-IDF v6.0.3 active, and python3 with Pillow.   build.sh [work dir]
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd); work=${1:-$here/build}; out=$here/out
rev=c32fbfaebe4b95fa6b0c704c46e96ec20ab26c18
mkdir -p "$work" "$out"
if [ ! -d "$work/sdk/.git" ]; then git init -q "$work/sdk"; git -C "$work/sdk" remote add origin https://github.com/facebookincubator/muse-gadget-sdk; fi
git -C "$work/sdk" cat-file -e $rev 2>/dev/null || git -C "$work/sdk" fetch -q --depth 1 origin $rev
git -C "$work/sdk" checkout -q -f $rev
cd "$work/sdk/esp32"
cp "$here"/morpheus_pair.[ch] main/
mkdir -p components/muse/avatar && cp "$here/morpheus_face.c" components/muse/avatar/muse_pixel.c
python3 "$here/make_faces.py" "$here/../firmware/main/faces" components/muse/avatar/morpheus_faces.h
python3 "$here/patch.py" .
cat "$here/sdkconfig.morpheus" >> devices/sdkconfig.muse-waveshare-s3-175c-gadget
tools/muse/board.sh build s3-gadget
B=$(tools/muse/board.sh dir s3-gadget)
cd "$B" && python -m esptool --chip esp32s3 merge-bin -o "$out/Morpheus2-full.bin" @flash_args
