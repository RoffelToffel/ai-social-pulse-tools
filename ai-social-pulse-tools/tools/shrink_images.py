#!/usr/bin/env python3
"""Verkleinert die Bildmotive ohne sichtbaren Unterschied (Farbpalette statt Echtfarben).

  python3 tools/shrink_images.py [assets/motive]

Nach tools/browser/motive.js ausführen. Braucht Pillow (in der Cloud-Umgebung vorhanden); weil
Pillow außerhalb der Standardbibliothek liegt, ausnahmsweise ohne -I aufrufen. Verarbeitet nur
unsere eigenen PNGs.
"""
import io
import os
import sys

from PIL import Image

folder = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "assets", "motive")
before = after = 0
for name in sorted(n for n in os.listdir(folder) if n.endswith(".png")):
    path = os.path.join(folder, name)
    old = open(path, "rb").read()
    out = io.BytesIO()
    Image.open(io.BytesIO(old)).convert("RGB").quantize(colors=48, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE).save(out, "PNG", optimize=True)
    new = min(old, out.getvalue(), key=len)
    open(path, "wb").write(new)
    before, after = before + len(old), after + len(new)
print(f"Bildmotive: {before // 1024} KB -> {after // 1024} KB")
