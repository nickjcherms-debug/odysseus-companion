"""Render Odie's Liquid light faces to PNGs for the firmware (python tools/make_faces.py).

Drawn from the same shapes as the "Odie character previews" design canvas.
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
def liquid(i,k="neutral",sp=1):
    return f'<path d="{DROP}" fill="{B}" filter="url(#g{i})" opacity=".8"></path><path d="{DROP}" fill="{B}"></path><ellipse cx="80" cy="88" rx="8" ry="14" fill="#fff" opacity=".35"></ellipse><ellipse cx="100" cy="186" rx="44" ry="5" fill="{B}" opacity=".35"></ellipse>'+face(k)+spark(100,156,.8*sp)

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
