"""Render Morpheus's Liquid light faces to PNGs for the firmware (python tools/make_faces.py).

Drawn from the same shapes as the "Morpheus character previews" design canvas.
Needs: pip install cairosvg
"""
import pathlib, cairosvg
B="#FF4FA3"; DK="#1A0B14"; W="#fff"
DROP="M100 28 C 118 58 150 88 150 122 A 50 50 0 0 1 50 122 C 50 88 82 58 100 28 Z"
def spark(cx,cy,s=1,op=1,cls=""):
    p=[(0,-10),(3,-3),(10,0),(3,3),(0,10),(-3,3),(-10,0),(-3,-3)]
    d="M"+" L".join(f"{cx+x*s:.1f} {cy+y*s:.1f}" for x,y in p)+"Z"
    c=f' class="{cls}"' if cls else ""
    return f'<path{c} d="{d}" fill="#FFF4FA" opacity="{op}"></path>'
def ln(d,w=3.5): return f'<path d="{d}" fill="none" stroke="{W}" stroke-width="{w}" stroke-linecap="round" stroke-linejoin="round"></path>'
def cap(x,y,h=26,w=10): return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{w/2}" fill="{W}"></rect>'
def face(k,cx=100,ey=98):
    L,R=cx-16,cx+6
    if k=="neutral": return cap(L,ey)+cap(R,ey)+ln(f"M{cx-18} {ey-8} L{cx-6} {ey-10}")+ln(f"M{cx+6} {ey-10} L{cx+18} {ey-8}")+ln(f"M{cx-7} {ey+34} q7 6 14 0")
    if k=="happy": return ln(f"M{L-1} {ey+14} q6 -11 12 0",5)+ln(f"M{R+1} {ey+14} q6 -11 12 0",5)+ln(f"M{cx-18} {ey-4} L{cx-6} {ey-7}")+ln(f"M{cx+6} {ey-7} L{cx+18} {ey-4}")+f'<path d="M{cx-11} {ey+28} q11 15 22 0 Z" fill="{DK}" stroke="{W}" stroke-width="3" stroke-linejoin="round"></path>'
    if k=="thinking": return cap(L+3,ey-4,20)+cap(R+3,ey-4,20)+ln(f"M{cx-18} {ey-11} L{cx-6} {ey-11}")+ln(f"M{cx+6} {ey-17} L{cx+18} {ey-13}")+ln(f"M{cx-3} {ey+36} l10 -2")+"".join(f'<circle cx="{cx+38+i*9}" cy="{ey-26-i*8}" r="{3+i}" fill="{W}" opacity="{.5+i*.2}"></circle>' for i in range(3))
    if k=="listening": return cap(L,ey-3,31)+cap(R,ey-3,31)+ln(f"M{cx-18} {ey-14} L{cx-6} {ey-16}")+ln(f"M{cx+6} {ey-16} L{cx+18} {ey-14}")+f'<circle cx="{cx}" cy="{ey+40}" r="4.5" fill="{DK}" stroke="{W}" stroke-width="3"></circle>'
    if k=="confused": return cap(L,ey)+cap(R,ey+5,20)+ln(f"M{cx-18} {ey-13} L{cx-6} {ey-8}")+ln(f"M{cx+6} {ey-4} L{cx+18} {ey-6}")+ln(f"M{cx-9} {ey+37} q4.5 -5 9 0 t 9 0")+f'<text x="{cx+36}" y="{ey-10}" font-family="Space Grotesk" font-weight="700" font-size="26" fill="{W}">?</text>'
    if k=="proud": return ln(f"M{L-1} {ey+12} q6 -11 12 0",5)+ln(f"M{R+1} {ey+12} q6 -11 12 0",5)+ln(f"M{cx-18} {ey-10} L{cx-6} {ey-13}")+ln(f"M{cx+6} {ey-13} L{cx+18} {ey-10}")+ln(f"M{cx-10} {ey+32} q10 9 20 0")+spark(cx-52,ey-36,.7,.8)+spark(cx+50,ey-24,.55,.7)+spark(cx+40,ey+60,.45,.6)
MOON="M94.5 39.8 A70 70 0 1 0 164.3 126 A76 76 0 0 1 94.5 39.8 Z"
def liquid(i,k="neutral",sp=1):
    edge=f'stroke="{B}" stroke-width="8" stroke-linejoin="round"'
    return f'<path d="{MOON}" fill="{B}" {edge} filter="url(#g{i})" opacity=".8"></path><path d="{MOON}" fill="{B}" {edge}></path><ellipse cx="46" cy="98" rx="7" ry="14" fill="#fff" opacity=".35"></ellipse><ellipse cx="100" cy="186" rx="44" ry="5" fill="{B}" opacity=".35"></ellipse>'+'<g transform="translate(-16 12)">'+face(k)+'</g>'+spark(84,164,.7*sp)

FACES = ["neutral", "listening", "thinking", "happy", "confused", "proud"]
OUT = pathlib.Path(__file__).resolve().parent.parent / "main" / "faces"

def svg(i, k):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 200" width="280" height="280">'
            f'<defs><filter id="g{i}" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="9"/></filter></defs>'
            f'{liquid(i, k, 1.4 if k == "proud" else 1)}</svg>')

if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    for i, k in enumerate(FACES):
        cairosvg.svg2png(bytestring=svg(i, k).encode(), write_to=str(OUT / f"{k}.png"))
        print("wrote", OUT / f"{k}.png")


# ---- widget shapes: Morpheus folded into a widget's icon (same shapes as phone/lib/widgets/odie_shape.dart) ----
import math
def eyes(x1, x2, y, h=22, w=10): return cap(x1, y, h, w) + cap(x2, y, h, w)
def smile(y): return ln(f"M93 {y} q7 6 14 0")
def star_path():
    pts = [(100 + (76 if i % 2 == 0 else 34) * math.cos(-math.pi / 2 + i * math.pi / 5),
            114 + (76 if i % 2 == 0 else 34) * math.sin(-math.pi / 2 + i * math.pi / 5)) for i in range(10)]
    return "M" + " L".join(f"{x:.1f} {y:.1f}" for x, y in pts) + "Z"
SHAPES = {
    "drop": (DROP, '<ellipse cx="80" cy="88" rx="8" ry="14" fill="#fff" opacity=".35"/>' + eyes(84, 106, 98, 26) + smile(132)),
    "cup": ("M66 62 H118 A14 14 0 0 1 132 76 V148 A14 14 0 0 1 118 162 H66 A14 14 0 0 1 52 148 V76 A14 14 0 0 1 66 62 Z",
            f'<path d="M134 92 A20 20 0 0 1 134 132" fill="none" stroke="{B}" stroke-width="10" stroke-linecap="round"/>'
            + "".join(f'<path d="M{x} 50 Q{x-8} 40 {x} 30" fill="none" stroke="#fff" stroke-opacity=".6" stroke-width="3.5" stroke-linecap="round"/>' for x in (80, 104))
            + eyes(76, 98, 96) + smile(132)),
    "check": ("M38 108 A62 62 0 1 0 162 108 A62 62 0 1 0 38 108 Z", eyes(84, 106, 78) + ln("M82 124 L95 137 L120 112", 6)),
    "clock": ("M36 108 A64 64 0 1 0 164 108 A64 64 0 1 0 36 108 Z",
              f'<circle cx="100" cy="108" r="51" fill="{DK}"/>' + eyes(86, 106, 72, 18, 8) + ln("M100 112 L100 96", 4) + ln("M100 112 L120 122", 4)),
    "card": ("M68 32 H132 A10 10 0 0 1 142 42 V148 A10 10 0 0 1 132 158 H68 A10 10 0 0 1 58 148 V42 A10 10 0 0 1 68 32 Z",
             f'<rect x="66" y="42" width="68" height="54" rx="5" fill="{DK}"/>' + eyes(88, 104, 56, 22, 9)
             + '<g stroke="#fff" stroke-width="4" stroke-linecap="round" opacity=".6"><line x1="68" y1="108" x2="130" y2="108"/><line x1="68" y1="120" x2="122" y2="120"/></g>'),
    "note": ("M118 40 L150 32 L150 54 L124 61 L124 132 A26 22 0 1 1 112 113 L112 46 Z", eyes(73, 91, 124, 18, 8)),
    "sun": ("M56 108 A44 44 0 1 0 144 108 A44 44 0 1 0 56 108 Z",
            "".join(f'<line x1="{100+58*math.cos(i*math.pi/4):.1f}" y1="{108+58*math.sin(i*math.pi/4):.1f}" x2="{100+76*math.cos(i*math.pi/4):.1f}" '
                    f'y2="{108+76*math.sin(i*math.pi/4):.1f}" stroke="{B}" stroke-width="9" stroke-linecap="round"/>' for i in range(8))
            + eyes(84, 106, 90) + smile(126)),
    "book": ("M100 70 Q70 56 36 64 L36 152 Q70 144 100 158 Q130 144 164 152 L164 64 Q130 56 100 70 Z",
             ln("M100 74 L100 154", 3).replace('stroke="#fff"', f'stroke="{DK}"') + eyes(82, 108, 92) + smile(130)),
    "heart": ("M100 162 C36 122 36 58 76 56 C90 55 98 64 100 74 C102 64 110 55 124 56 C164 58 164 122 100 162 Z", eyes(84, 106, 86) + smile(122)),
    "star": (star_path(), eyes(86, 104, 98, 18, 9) + smile(128)),
}
ICONS = pathlib.Path(__file__).resolve().parent.parent / "main" / "icons"

def icon_svg(name):
    body, extra = SHAPES[name]
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 200" width="140" height="140">'
            f'<defs><filter id="g" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="9"/></filter></defs>'
            f'<path d="{body}" fill="{B}" filter="url(#g)" opacity=".8"/><path d="{body}" fill="{B}"/>{extra}</svg>')

if __name__ == "__main__":
    ICONS.mkdir(parents=True, exist_ok=True)
    for name in SHAPES:
        cairosvg.svg2png(bytestring=icon_svg(name).encode(), write_to=str(ICONS / f"{name}.png"))
        print("wrote", ICONS / f"{name}.png")
