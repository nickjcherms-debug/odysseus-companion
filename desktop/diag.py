import sys,types,ctypes,os
from pathlib import Path
sys.path.insert(0,'.')
from odie_desktop import pictures
import pefile
p=pictures.Pictures(types.SimpleNamespace(extra={"pictures_dir":"D:/pics"}),lambda:False,print); pictures.MODELS={"image":{}}
p.download={"done":0,"error":""}; p._install(p._missing("image")); d=p.program().parent
for f in sorted(d.rglob("*")): print("FILE",f.relative_to(d),f.stat().st_size)
have={f.name.lower() for f in d.iterdir()}
for f in d.glob("*"):
    if f.suffix.lower() not in (".exe",".dll") or f.stat().st_size>3e8: continue
    pe=pefile.PE(str(f),fast_load=True); pe.parse_data_directories([1])
    for i in getattr(pe,"DIRECTORY_ENTRY_IMPORT",[]):
        n=i.dll.decode().lower()
        if n in have or n.startswith("api-ms"): continue
        if not (Path(os.environ["WINDIR"])/"System32"/n).exists(): print("MISSING",f.name,"needs",n)
