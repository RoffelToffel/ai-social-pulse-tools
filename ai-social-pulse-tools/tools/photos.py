#!/usr/bin/env python3
"""Echte Fotos fürs Briefing aus Wikimedia Commons, mit Lizenzprüfung und Bildnachweis.

  python3 -I tools/photos.py list
      Zeigt die geprüften Fotos der Bibliothek (assets/fotos/) und die heute geholten (out/fotos/).
  python3 -I tools/photos.py search "SAP" ["Signal Iduna" "Kapitol (Washington)" …] [--out out/fotos]
      Sammelt je Begriff frei lizenzierte Querformat-Fotos: erst die Bilder der Wikipedia-Artikel dieses Namens
      (deutsch und englisch, also möglichst den Artikelnamen nennen), bei zu wenig Treffern die Volltextsuche
      von Wikimedia Commons. Legt einen Kontaktbogen an: out/fotos/auswahl_<begriff>.jpg.
      Den Bogen ANSEHEN, dann ein Bild übernehmen.
  python3 -I tools/photos.py take sap:2 --name sap --caption "SAP-Zentrale in Walldorf"
      [--symbol] [--focus 0.5,0.4] [--zoom 1.3] [--tags "SAP,Joule"] [--library]
      Schneidet zu und speichert Bild, Urheber, Lizenz und Quelle in out/fotos/ (mit --library in
      assets/fotos/). --symbol kennzeichnet ein Symbolfoto, --focus verschiebt den Ausschnitt (x,y von 0 bis 1),
      --zoom verkleinert ihn.

Erlaubt sind nur gemeinfreie Bilder, CC0, CC BY und CC BY-SA. Die Bibliothek braucht kein Netz.
Wikimedia begrenzt Anfragen je Adresse, und die teilt sich diese Umgebung mit anderen: Das Skript fragt nacheinander
an und wartet, wenn es darum gebeten wird (oft ein bis fünf Minuten). Deshalb alle Begriffe in EINEM Aufruf nennen,
sie werden gebündelt, und im Hintergrund suchen.
"""
import argparse
import datetime as dt
import fcntl
import html
import io
import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

from PIL import Image, ImageDraw, ImageOps

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
LIBRARY = os.path.join(ROOT, "assets", "fotos")
CTX = ssl.create_default_context(cafile="/root/.ccr/ca-bundle.crt")
UA = {"User-Agent": "AISocialPulseBriefing/1.0 (private daily digest)"}
INFO = {"prop": "imageinfo", "iiprop": "url|size|mime|extmetadata", "iiurlwidth": 500,
        "iiextmetadatafilter": "LicenseShortName|LicenseUrl|Artist|ImageDescription|DateTimeOriginal"}
PER_REQUEST = 50           # so viele Titel erlaubt Wikimedia je Anfrage
ENOUGH = 4                 # ab so vielen Fotos aus Artikeln entfällt die Volltextsuche
SHOWN = 12                 # Fotos je Kontaktbogen
FREE = re.compile(r"^(CC0( 1\.0)?|CC BY(-SA)? \d\.\d( [a-z]{2,3})?|Public domain|PD\b.*|No restrictions)$", re.I)
SIZE = (842, 400)          # angezeigt wird mit 632 x 300; mehr Pixel machen nur die Mail schwerer
QUALITY = 70
Image.MAX_IMAGE_PIXELS = 200_000_000


def fetch(url, form=None, tries=6):
    """Abruf mit Rücksicht auf die Begrenzung der Schnittstelle (HTTP 429, Retry-After)."""
    body = urllib.parse.urlencode(form).encode() if form else None
    for n in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=body, headers=UA), context=CTX, timeout=40) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code != 429 or n == tries - 1:
                raise
            wait = min(int(e.headers.get("Retry-After") or 5) + 1 + n, 65)
            print(f"  Wikimedia bittet um Geduld, warte {wait} s", flush=True)
            time.sleep(wait)


def ask(site, query, tries=4):
    """Anfrage mit Geduld. Überlastung meldet Wikimedia auch als HTTP 200 mit einem Fehler im JSON – das ist
    kein leeres Ergebnis und darf nicht als „kein Foto gefunden“ durchgehen."""
    for n in range(tries):
        data = json.loads(fetch(f"https://{site}.org/w/api.php", {"action": "query", "format": "json", **query}))
        if "error" not in data:
            return data
        if n < tries - 1:
            print(f"  Suche überlastet ({data['error'].get('code')}), warte {5 * (n + 1)} s", flush=True)
            time.sleep(5 * (n + 1))
    raise OSError(f"Wikimedia: {data['error'].get('info')}")


def plain(x):
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", str(x or ""))).split())


def slug(text):
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        text = text.lower().replace(a, b)
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:40]


def usable(page):
    """Angaben zu einem Foto, oder None: freie Lizenz, Querformat, groß genug, nicht historisch, Urheber bekannt."""
    i = (page.get("imageinfo") or [{}])[0]
    m = {k: plain(v.get("value")) for k, v in (i.get("extmetadata") or {}).items()}
    license_name = m.get("LicenseShortName", "")
    if i.get("mime") not in ("image/jpeg", "image/png") or i["width"] < 1000 or not 1.15 <= i["width"] / max(i["height"], 1) <= 3.4 or not FREE.match(license_name):
        return None
    year = re.search(r"\b(1\d{3}|20\d\d)\b", m.get("DateTimeOriginal", ""))
    if year and int(year.group()) < 1995:
        return None   # Gemälde und historische Aufnahmen
    author = re.sub(r"\s*(\( ?talk ?\)|from .*|at \w+ Wikipedia.*|(Unknown author ?)+)$", "", m.get("Artist", ""), flags=re.I)[:60].strip(" .,;/")
    if not author and license_name.upper().startswith("CC BY"):
        return None   # ohne Urheber kein zulässiger Bildnachweis
    return {"title": page["title"].split(":", 1)[-1], "width": i["width"], "height": i["height"], "thumb": i["thumburl"], "url": i["url"],
            "source": i["descriptionurl"], "license": license_name, "license_url": m.get("LicenseUrl", "").replace("http://", "https://"),
            "author": author or "unbekannt", "taken": m.get("DateTimeOriginal", "")[:40], "description": m.get("ImageDescription", "")[:300]}


def article_files(terms, site):
    """Je Begriff die Bilddateien des gleichnamigen Wikipedia-Artikels, alle Begriffe in einer Sammelanfrage."""
    query, files, alias = {"prop": "images", "imlimit": 500, "redirects": 1, "titles": "|".join(terms)}, {}, {}
    while True:
        data = ask(site, query)
        q = data.get("query") or {}
        alias.update({x["from"]: x["to"] for k in ("normalized", "redirects") for x in q.get(k, [])})
        for page in q.get("pages", {}).values():
            files.setdefault(page["title"], []).extend("File:" + x["title"].split(":", 1)[1] for x in page.get("images", [])
                                                       if x["title"].lower().endswith((".jpg", ".jpeg", ".png")))
        if "continue" not in data:
            break
        query.update(data["continue"])
    result = {}
    for term in terms:
        title = term
        for _ in range(3):   # Schreibweise, dann Weiterleitung
            title = alias.get(title, title)
        result[term] = files.get(title, [])
    return result


def collect(terms):
    """Kandidaten je Begriff: erst die Bilder der Wikipedia-Artikel (redaktionell ausgewählt), dann die Volltextsuche."""
    names, photos, problems = {t: [] for t in terms}, {}, {t: [] for t in terms}
    for site in ("de.wikipedia", "en.wikipedia"):
        for n in range(0, len(terms), PER_REQUEST):
            part = terms[n:n + PER_REQUEST]
            try:
                for term, files in article_files(part, site).items():
                    names[term] += [f for f in files if f not in names[term]]
            except (OSError, ValueError) as e:
                for term in part:
                    problems[term].append(f"{site}: {e}")
    wanted = sorted({f for files in names.values() for f in files})
    print(f"{len(wanted)} Bilder in Wikipedia-Artikeln, prüfe Lizenz und Format", flush=True)
    for n in range(0, len(wanted), PER_REQUEST):
        try:
            q = ask("commons.wikimedia", {**INFO, "titles": "|".join(wanted[n:n + PER_REQUEST])}).get("query") or {}
        except (OSError, ValueError) as e:
            for term in terms:
                problems[term].append(f"Bilddaten: {e}")
            continue
        photos.update({page["title"]: usable(page) for page in q.get("pages", {}).values()})   # lokale Dateien fehlen hier: oft nicht frei
    for term in terms:
        words = [w for w in slug(term).split("-") if len(w) > 2]
        found = [photos[f] for f in names[term] if photos.get(f)]
        if len(found) < ENOUGH:
            try:
                q = ask("commons.wikimedia", {**INFO, "generator": "search", "gsrsearch": f"{term} filetype:bitmap", "gsrnamespace": 6, "gsrlimit": 30}).get("query") or {}
                more = [usable(page) for page in sorted(q.get("pages", {}).values(), key=lambda x: x["index"])]
                found += [it for it in more if it and it["source"] not in {x["source"] for x in found}]
            except (OSError, ValueError) as e:
                problems[term].append(f"Volltextsuche: {e}")
        yield term, sorted(found, key=lambda it: not any(w in slug(it["title"]) for w in words))[:SHOWN], problems[term]


def contact_sheet(items, path):
    """Bogen mit nummerierten Vorschaubildern, damit das Foto vor der Auswahl wirklich angesehen wird."""
    w, h, cols = 400, 270, 3
    sheet = Image.new("RGB", (cols * w, -(-len(items) // cols) * h), "white")
    draw = ImageDraw.Draw(sheet)
    for n, it in enumerate(items):
        x, y = n % cols * w, n // cols * h
        try:
            im = ImageOps.contain(Image.open(io.BytesIO(fetch(it["thumb"]))).convert("RGB"), (w - 8, h - 8))
            sheet.paste(im, (x + 4, y + 4))
        except (OSError, urllib.error.URLError) as e:
            draw.text((x + 40, y + 100), f"nicht ladbar: {type(e).__name__}", fill="black")
        draw.rectangle((x + 4, y + 4, x + 34, y + 30), fill="#f2601f")
        draw.text((x + 14, y + 10), str(n + 1), fill="white")
    sheet.save(path, "JPEG", quality=80)


def read_index(folder):
    path = os.path.join(folder, "index.json")
    return json.load(open(path, encoding="utf-8")) if os.path.exists(path) else {}


def cmd_search(a):
    os.makedirs(a.out, exist_ok=True)
    store = os.path.join(a.out, "auswahl.json")
    known = json.load(open(store, encoding="utf-8")) if os.path.exists(store) else {}
    for term, items, problems in collect(list(dict.fromkeys(a.terms))):
        key = slug(term)
        print(f"## {term}  ({key})", flush=True)
        for x in problems:
            print(f"  nicht abrufbar: {x}", flush=True)
        if not items:
            print("  Suche gescheitert, später erneut versuchen" if problems else "  kein passendes freies Foto", flush=True)
            continue
        known[key] = items
        json.dump(known, open(store, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        sheet = os.path.join(a.out, f"auswahl_{key}.jpg")
        contact_sheet(items, sheet)
        for n, it in enumerate(items, 1):
            print(f"  {key}:{n}  {it['title'][:75]} | {it['width']}x{it['height']} | {it['license']} | {it['author'][:30]} | {it['taken'][:10]}", flush=True)
        print(f"  Kontaktbogen: {sheet}", flush=True)


def cmd_take(a):
    key, _, n = a.pick.rpartition(":")
    known = json.load(open(os.path.join(a.out, "auswahl.json"), encoding="utf-8"))
    it = known[key][int(n) - 1]
    folder = LIBRARY if a.library else a.out
    os.makedirs(folder, exist_ok=True)
    wanted = next((w for w in (1920, 1280, 960) if it["width"] > w), 0)   # feste Vorschaugrößen; Originale sind stärker begrenzt
    big = re.sub(r"/\d+px-", f"/{wanted}px-", it["thumb"]) if wanted and re.search(r"/\d+px-", it["thumb"]) else it["url"]
    im = ImageOps.exif_transpose(Image.open(io.BytesIO(fetch(big)))).convert("RGB")
    fx, fy = (float(v) for v in a.focus.split(","))
    w = min(im.width, im.height * SIZE[0] / SIZE[1]) / max(a.zoom, 1)
    h = w * SIZE[1] / SIZE[0]
    x, y = (im.width - w) * fx, (im.height - h) * fy
    im = im.resize(SIZE, Image.Resampling.LANCZOS, box=(x, y, x + w, y + h))
    name = slug(a.name)
    im.save(os.path.join(folder, f"{name}.jpg"), "JPEG", quality=QUALITY, optimize=True, progressive=False)   # ohne EXIF-Daten
    lock = os.open(folder, os.O_RDONLY)
    fcntl.flock(lock, fcntl.LOCK_EX)   # mehrere Aufrufe gleichzeitig dürfen sich nicht überschreiben
    index = read_index(folder)
    index[name] = {"file": f"{name}.jpg", "caption": a.caption, "symbol": a.symbol, "author": a.author or it["author"], "license": it["license"],
                   "license_url": it["license_url"], "source": it["source"], "taken": it["taken"], "tags": [t.strip() for t in a.tags.split(",") if t.strip()],
                   "checked": dt.date.today().isoformat()}
    with open(os.path.join(folder, "index.json"), "w", encoding="utf-8") as f:
        f.write(json.dumps(dict(sorted(index.items())), ensure_ascii=False, indent=1) + "\n")
    os.close(lock)
    print(f"{name}.jpg {os.path.getsize(os.path.join(folder, name + '.jpg')) // 1024} KB | {it['license']} | {index[name]['author']} | {it['source']}")


def cmd_list(a):
    for title, folder in (("Bibliothek (assets/fotos)", LIBRARY), (f"heute geholt ({a.out})", a.out)):
        index = read_index(folder)
        print(f"{title}: {len(index)} Fotos")
        for name, e in index.items():
            print(f"  {name:22} {'Symbolfoto: ' if e['symbol'] else ''}{e['caption']}" + (f"  [{', '.join(e['tags'])}]" if e.get("tags") else ""))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("search")
    s.add_argument("terms", nargs="+")
    t = sub.add_parser("take")
    t.add_argument("pick", help="<begriff>:<nummer> aus der Suche")
    t.add_argument("--name", required=True)
    t.add_argument("--caption", required=True, help="was auf dem Foto wirklich zu sehen ist")
    t.add_argument("--symbol", action="store_true")
    t.add_argument("--focus", default="0.5,0.5")
    t.add_argument("--zoom", type=float, default=1, help="1.5 zeigt nur zwei Drittel der Breite, Lage über --focus")
    t.add_argument("--author", default="", help="nur wenn die Angabe auf der Bildseite unleserlich verpackt ist")
    t.add_argument("--tags", default="")
    t.add_argument("--library", action="store_true")
    for x in (s, t, sub.add_parser("list")):
        x.add_argument("--out", default=os.path.join(ROOT, "out", "fotos"))
    a = ap.parse_args()
    {"search": cmd_search, "take": cmd_take, "list": cmd_list}[a.cmd](a)


if __name__ == "__main__":
    main()
