"""Draws Morpheus's app icon for the phone and desktop apps (python phone/tool/make_icons.py).

Morpheus (the same drop and face as the round screen, from firmware/tools/make_faces.py) on the
near-black, faintly plum ground of the approved design. Needs: pip install cairosvg pillow
"""
import io, pathlib, sys
import cairosvg
from PIL import Image

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "firmware" / "tools"))
from make_faces import liquid  # noqa: E402

GROUND = "#0C0A10"

def odie(scale, dx, dy):
    """Morpheus's 200x200 drawing, scaled and moved into a 1024 box."""
    return f'<g transform="translate({dx} {dy}) scale({scale})">{liquid(0, "happy")}</g>'

def svg(ground=True, size=1024, odie_scale=4.3):
    d = (1024 - 200 * odie_scale) / 2
    glow = ('<radialGradient id="r" cx="50%" cy="55%" r="50%"><stop offset="0" stop-color="#FF4FA3" stop-opacity=".28"/>'
            '<stop offset="1" stop-color="#FF4FA3" stop-opacity="0"/></radialGradient>')
    back = (f'<rect width="1024" height="1024" rx="230" fill="{GROUND}"/><rect width="1024" height="1024" rx="230" fill="url(#r)"/>'
            if ground else "")
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1024 1024" width="{size}" height="{size}">'
            f'<defs>{glow}<filter id="g0" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="9"/></filter></defs>'
            f'{back}{odie(odie_scale, d, d - 10)}</svg>')

def png(svg_text, size):
    return Image.open(io.BytesIO(cairosvg.svg2png(bytestring=svg_text.encode(), output_width=size, output_height=size)))

if __name__ == "__main__":
    out = ROOT / "phone" / "assets" / "icon"
    out.mkdir(parents=True, exist_ok=True)
    png(svg(), 1024).save(out / "odie_icon.png")
    # Android 8+ adaptive icon: Morpheus alone, inside the middle 66% the launcher never crops; the ground is a color.
    png(svg(ground=False, odie_scale=3.2), 432).save(out / "odie_foreground.png")
    ui = ROOT / "desktop" / "odie_desktop" / "ui"
    big = png(svg(), 256)
    big.save(ui / "icon.png")
    big.save(ui / "icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print("wrote", out, "and", ui)
