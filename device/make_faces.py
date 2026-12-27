"""Packs the Morpheus faces for morpheus_face.c: 240x240, up to 255 colors each, on black. Usage: make_faces.py <faces dir> <out.h>"""
import sys
from pathlib import Path
from PIL import Image

SIZE = 240
NAMES = ["neutral", "listening", "thinking", "happy", "confused"]
out = [f"#define FACE_PX {SIZE}\n"]
for n in NAMES:
    src = Image.open(Path(sys.argv[1]) / f"{n}.png").convert("RGBA").resize((SIZE, SIZE), Image.LANCZOS)
    im = Image.new("RGB", src.size)
    im.paste(src, mask=src.getchannel("A"))
    im = im.quantize(255, dither=Image.Dither.NONE)
    p = (im.getpalette() + [0] * 768)[:768]
    pal = [(p[i] >> 3) << 11 | (p[i + 1] >> 2) << 5 | p[i + 2] >> 3 for i in range(0, 768, 3)]
    out.append(f"static const uint16_t PAL_{n.upper()}[256] = {{{','.join(map(str, pal))}}};\n")
    out.append(f"static const uint8_t IMG_{n.upper()}[FACE_PX * FACE_PX] = {{{','.join(map(str, im.tobytes()))}}};\n")
Path(sys.argv[2]).write_text("".join(out))
