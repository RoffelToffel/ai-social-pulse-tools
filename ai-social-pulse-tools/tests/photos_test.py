#!/usr/bin/env python3
"""Prüft tools/photos.py und die Fotobibliothek ohne Netz: Lizenzen, Überlastung, Zuschnitt, Nachweis.

  python3 -I tests/photos_test.py      Exit-Code 0 = alles bestanden
"""
import contextlib
import importlib.util
import io
import json
import multiprocessing
import os
import sys
import tempfile
import urllib.error

from PIL import Image

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location("photos", os.path.join(ROOT, "tools", "photos.py"))
P = importlib.util.module_from_spec(spec)
spec.loader.exec_module(P)
failed, passed, waits = [], 0, []
P.time.sleep = waits.append


def check(name, got, want=True):
    global passed
    if got == want:
        passed += 1
    else:
        failed.append(f"{name}: erwartet {want!r}, erhalten {got!r}")


def run(*argv):
    out, sys.argv = io.StringIO(), ["photos.py", *argv]
    with contextlib.redirect_stdout(out):
        P.main()
    return out.getvalue()


def page(title, **over):
    """Ein Bild, wie es die Schnittstelle liefert."""
    o = {"license": "CC BY-SA 4.0", "artist": '<a href="//x">Erika Beispiel</a>', "date": "2024-05-01", "width": 3000, "height": 2000, "mime": "image/jpeg", **over}
    meta = {"LicenseShortName": o["license"], "LicenseUrl": "http://creativecommons.org/licenses/by-sa/4.0", "Artist": o["artist"], "DateTimeOriginal": o["date"], "ImageDescription": "Text"}
    return {"title": title, "imageinfo": [{"width": o["width"], "height": o["height"], "mime": o["mime"], "url": f"https://upload.example/{title[5:]}",
                                           "thumburl": f"https://thumb.example/500px-{title[5:]}", "descriptionurl": f"https://commons.wikimedia.org/wiki/{title}",
                                           "extmetadata": {k: {"value": v} for k, v in meta.items()}}]}


# ---------------------------------------------------------------- Welche Fotos sind erlaubt?
for name, over, want in (
        ("CC BY-SA", {}, True), ("CC BY mit Länderfassung", {"license": "CC BY 2.0 de"}, True), ("CC0 ohne Urheber", {"license": "CC0", "artist": ""}, True),
        ("gemeinfrei", {"license": "Public domain"}, True), ("nur nicht-kommerziell", {"license": "CC BY-NC 4.0"}, False),
        ("keine Bearbeitung erlaubt", {"license": "CC BY-ND 4.0"}, False), ("nur GFDL", {"license": "GFDL"}, False), ("ohne Lizenzangabe", {"license": ""}, False),
        ("CC BY ohne Urheber", {"artist": ""}, False), ("Hochformat", {"width": 2000, "height": 3000}, False), ("zu klein", {"width": 900, "height": 600}, False),
        ("SVG", {"mime": "image/svg+xml"}, False), ("Gemälde von 1860", {"date": "1860"}, False)):
    check(name, P.usable(page("File:A.jpg", **over)) is not None, want)
check("Urheber ohne Beiwerk", P.usable(page("File:A.jpg", artist="Bluedisk ( talk )"))["author"], "Bluedisk")
check("fehlendes Bild", P.usable({"title": "File:A.jpg", "missing": ""}), None)

# ---------------------------------------------------------------- Überlastung ist kein leeres Ergebnis
busy, good = b'{"error": {"code": "too-busy", "info": "zu viel los"}}', b'{"query": {"pages": {}}}'
answers = []
real_fetch, P.fetch = P.fetch, lambda url, form=None, tries=6: answers.pop(0)
with contextlib.redirect_stdout(io.StringIO()):
    answers[:] = [busy, good]
    check("nach Überlastung klappt der zweite Versuch", (P.ask("commons.wikimedia", {}), len(waits)), ({"query": {"pages": {}}}, 1))
    answers[:] = [busy] * 4
    try:
        P.ask("commons.wikimedia", {})
        check("dauerhafte Überlastung wird gemeldet", False)
    except OSError as e:
        check("dauerhafte Überlastung wird gemeldet", "zu viel los" in str(e))
P.fetch = real_fetch


class Answer(io.BytesIO):
    def __enter__(self):
        return self


def limited(request, context, timeout):
    if not waits:
        raise urllib.error.HTTPError(request.full_url, 429, "", {"Retry-After": "7"}, None)
    return Answer(b"ok")


waits.clear()
real_open, P.urllib.request.urlopen = P.urllib.request.urlopen, limited
with contextlib.redirect_stdout(io.StringIO()):
    check("HTTP 429: wartet so lange wie verlangt", (P.fetch("https://x.example/"), waits), (b"ok", [8]))
P.urllib.request.urlopen = real_open

# ---------------------------------------------------------------- Suche: erst Artikelbilder, dann Volltext
ARTICLES = {"de.wikipedia": {"SAP SE": ["Datei:Sap.jpg", "Datei:Logo.svg", "Datei:Konzert.jpg"], "Wafer": ["Datei:Waffel.jpg"]}, "en.wikipedia": {"SAP": ["File:Sap2.jpg", "File:Sap3.jpg"]}}
searched = []


def fake_ask(site, query, tries=4):
    if "wikipedia" in site:
        articles, alias = ARTICLES[site], [{"from": "SAP", "to": "SAP SE"}] if site.startswith("de") else []
        return {"query": {"redirects": alias, "pages": {n: {"title": t, "images": [{"title": x} for x in files]} for n, (t, files) in enumerate(articles.items())}}}
    if "titles" in query:
        return {"query": {"pages": {n: page(t) for n, t in enumerate(query["titles"].split("|"))}}}
    searched.append(query["gsrsearch"])
    if "Wafer" in query["gsrsearch"]:
        raise OSError("überlastet")
    return {"query": {"pages": {1: {**page("File:Fund.jpg"), "index": 1}}}}


real_ask, P.ask = P.ask, fake_ask
sheet = io.BytesIO()
Image.new("RGB", (500, 333), "red").save(sheet, "JPEG")
P.fetch = lambda url, form=None, tries=6: sheet.getvalue()
with tempfile.TemporaryDirectory() as t:
    log = run("search", "SAP", "Wafer", "Nirgendwo", "--out", t)
    known = json.load(open(os.path.join(t, "auswahl.json"), encoding="utf-8"))
    check("Weiterleitung und beide Sprachen, Treffer im Namen zuerst", [x["title"] for x in known["sap"]], ["Sap.jpg", "Sap2.jpg", "Sap3.jpg", "Konzert.jpg"])
    check("Volltextsuche nur bei zu wenig Artikelbildern", searched, ["Wafer filetype:bitmap", "Nirgendwo filetype:bitmap"])
    check("Störung wird genannt, vorhandene Bilder bleiben", ("nicht abrufbar: Volltextsuche: überlastet" in log, len(known["wafer"])), (True, 1))
    check("Kontaktbogen angelegt", Image.open(os.path.join(t, "auswahl_sap.jpg")).size, (1200, 540))
P.ask = real_ask

# ---------------------------------------------------------------- Übernehmen und Zuschneiden
quarters = Image.new("RGB", (1600, 1000), "red")   # links oben rot, rechts oben grün, links unten blau, rechts unten weiß
for color, x, y in (("green", 800, 0), ("blue", 0, 500), ("white", 800, 500)):
    quarters.paste(color, (x, y, x + 800, y + 500))
exif = Image.Exif()
exif[0x010F] = "Kamera"
photo = io.BytesIO()
quarters.save(photo, "JPEG", quality=95, exif=exif)
wanted = []
P.fetch = lambda url, form=None, tries=6: wanted.append(url) or photo.getvalue()


def prepared(folder):
    json.dump({"test": [P.usable(page("File:Test.jpg"))]}, open(os.path.join(folder, "auswahl.json"), "w", encoding="utf-8"))


def take(folder, name, *options):
    run("take", "test:1", "--name", name, "--caption", "Testbild", "--out", folder, *options)
    return Image.open(os.path.join(folder, f"{name}.jpg"))


with tempfile.TemporaryDirectory() as t:
    prepared(t)
    im = take(t, "ganz", "--symbol", "--tags", "A, B")
    entry = json.load(open(os.path.join(t, "index.json"), encoding="utf-8"))["ganz"]
    check("Größe, ohne Kameradaten", (im.size, dict(im.getexif())), (P.SIZE, {}))
    check("Nachweis gespeichert", (entry["author"], entry["license"], entry["license_url"], entry["source"], entry["symbol"], entry["tags"]),
          ("Erika Beispiel", "CC BY-SA 4.0", "https://creativecommons.org/licenses/by-sa/4.0", "https://commons.wikimedia.org/wiki/File:Test.jpg", True, ["A", "B"]))
    check("lädt eine Vorschaugröße, nicht das Original", wanted[0], "https://thumb.example/1920px-Test.jpg")
    corner = lambda *o: [round(v / 255) for v in take(t, "ecke", *o).getpixel((P.SIZE[0] // 2, P.SIZE[1] // 2))]
    check("Ausschnitt links oben", corner("--zoom", "3", "--focus", "0,0"), [1, 0, 0])
    check("Ausschnitt links unten", corner("--zoom", "3", "--focus", "0,1"), [0, 0, 1])
    check("Ausschnitt rechts unten", corner("--zoom", "3", "--focus", "1,1"), [1, 1, 1])
with tempfile.TemporaryDirectory() as t:
    prepared(t)
    jobs = [multiprocessing.get_context("fork").Process(target=take, args=(t, f"bild{n}")) for n in range(8)]
    [j.start() for j in jobs]
    [j.join() for j in jobs]
    check("gleichzeitige Aufrufe verlieren keinen Eintrag", len(json.load(open(os.path.join(t, "index.json"), encoding="utf-8"))), 8)

# ---------------------------------------------------------------- Bibliothek
folder = os.path.join(ROOT, "assets", "fotos")
index = json.load(open(os.path.join(folder, "index.json"), encoding="utf-8"))
check("jede Datei hat einen Eintrag und umgekehrt", {e["file"] for e in index.values()}, {f for f in os.listdir(folder) if f != "index.json"})
for key, e in index.items():
    path = os.path.join(folder, e["file"])
    im = Image.open(path)
    check(f"Bibliothek: {key}", (im.size, im.format, len(im.getexif()), os.path.getsize(path) < 180 * 1024, bool(P.FREE.match(e["license"])), 0 < len(e["caption"]) <= 90,
                                 e["source"].startswith("https://commons.wikimedia.org/"), bool(e["author"])), (P.SIZE, "JPEG", 0, True, True, True, True, True))

print(f"{passed} bestanden, {len(failed)} fehlgeschlagen")
for f in failed:
    print("FEHLER", f)
sys.exit(1 if failed else 0)
