#!/usr/bin/env python3
"""Prüft tools/render_briefing.py ohne Netz: Layout, Nachtrag, Anhang, QA-Regeln und Bilder.

  python3 -I tests/render_test.py      Exit-Code 0 = alles bestanden

Social-Zahlen werden aus den Platzhaltern der Beispiele erzeugt; geschrieben wird nur in einen
temporären Ordner.
"""
import copy
import datetime as dt
import hashlib
import html
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
PH = re.compile(r"\{(hn|hnp|hnrate|rd|gh|bs|x):([^}\s]+)\}")
NEW = json.load(open(os.path.join(ROOT, "examples", "briefing_2026-12-22.json"), encoding="utf-8"))
EXTRA = json.load(open(os.path.join(ROOT, "examples", "nachtrag_2026-12-22.json"), encoding="utf-8"))
OLD = json.load(open(os.path.join(ROOT, "examples", "briefing_2026-11-01.json"), encoding="utf-8"))
failed, passed = [], 0


def fake_social(data, age_minutes=0):
    fetched = dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=age_minutes)
    s = {"hn": {}, "reddit": {}, "github": {}, "bluesky": {}, "x": {}, "fetched_utc": fetched.isoformat()}
    for kind, key in PH.findall(json.dumps(data, ensure_ascii=False)):
        if kind.startswith("hn"):
            s["hn"][key] = {"score": 1234, "comments": 56, "time": 1797900000}
        elif kind == "rd":
            s["reddit"][key] = {"score": "1.2k", "comments": "7"}
        elif kind == "gh":
            s["github"][key] = {"stars": 12551, "forks": 3}
        else:
            s["bluesky" if kind == "bs" else "x"][key] = {"likes": 9, "reposts": 1}
    return s


def render(data, social=None, *options, pdf=False, files=None):
    """Rendert in einen temporären Ordner; ohne pdf=True bleibt Chromium aus dem Spiel (schneller)."""
    options += () if pdf else ("--no-pdf",)
    with tempfile.TemporaryDirectory() as t:
        path = lambda n: os.path.join(t, n)
        json.dump(data, open(path("b.json"), "w", encoding="utf-8"), ensure_ascii=False)
        json.dump(social or fake_social(data), open(path("s.json"), "w", encoding="utf-8"))
        r = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "tools", "render_briefing.py"), path("b.json"),
                            "--social", path("s.json"), "--out", t, *options], capture_output=True, text=True)
        read = lambda n: open(path(n), encoding="utf-8").read() if os.path.exists(path(n)) else ""
        if files is not None:
            files.update({n: open(path(n), "rb").read() for n in os.listdir(t)})
        return r.returncode, r.stdout + r.stderr, read("briefing.html"), json.loads(read("meta.json") or "{}")


def check(name, ok, info=""):
    global passed
    if ok:
        passed += 1
    else:
        failed.append(f"{name}: {info[-300:]}")


def rejects(name, change, message, social=None, base=NEW):
    data = copy.deepcopy(base)
    change(data)
    code, log, _, _ = render(data, social)
    check(name, code == 2 and message in log, f"Exit-Code {code}, {log}")


# Darstellung
code, log, page, meta = render(NEW)
check("neues Beispiel besteht die QA", code == 0 and meta.get("qa_passed") and not meta.get("preview_only"), log)
check("ohne Bildadressen keine Bilder", "<img" not in page)
check("kein Flexbox/Grid", not re.search(r"display\s*:\s*(flex|grid)", page))
names, targets = set(re.findall(r'name="(thema-\d+)"', page)), set(re.findall(r'href="#(thema-\d+)"', page))
check("Sprungziele vollständig", len(names) == len(NEW["cards"]) and targets == names)
check("Schrift mindestens 12 px", min(int(x) for x in re.findall(r"font-size:(\d+)px", page) if int(x) > 1) >= 12)
check("alle Platzhalter ersetzt", not PH.search(page))
files = {}
code, log, page, meta = render(NEW, files=files)
google = files["briefing_google.html"].decode()
cids = set(re.findall(r'src="cid:motiv-([\w-]+)"', google))
check("Google-Fassung: 8 eingebettete Bilder", google.count("<img") == 8 and cids == set(meta["inline_images"]) and "data:image" not in google)
check("Google-Fassung bleibt unter 200 KB", len(files["briefing_google.html"]) < 160 * 1024, str(len(files["briefing_google.html"])))
rules, body = google.split("</style>")[0], google.split("</style>")[1]
used = set(re.findall(r'class="(x\d+)', body))
check("Stilklassen vollständig und an erster Stelle", used and all(f".{c}{{" in rules for c in used) and not re.search(r'class="[^"x][^"]* x\d', body))
check("Regeln für das Handy stehen hinter den Stilklassen", rules.rindex(".x") < rules.index("@media"))
code, log, page, meta = render(NEW, None, "--embed-images")
check("Vorschau mit Bildern ist nicht versendbar", code == 0 and page.count("<img") == 8 and meta.get("preview_only") is True, log)
code, log, page, _ = render(OLD)
check("altes Beispiel ohne Layoutfelder", code == 0 and "Relevanz für P&amp;P-IT" in page, log)

# Redaktionsschluss: mail_history.py muss ihn im nächsten Lauf aus der fertigen Mail lesen können
spec = importlib.util.spec_from_file_location("mail_history", os.path.join(ROOT, "tools", "mail_history.py"))
sys.dont_write_bytecode = True
history = importlib.util.module_from_spec(spec)
spec.loader.exec_module(history)
for label, data in (("Briefing", NEW), ("Nachtrag", EXTRA), ("altes Beispiel", OLD)):
    end = dt.datetime.fromisoformat(data["now_utc"].replace("Z", "+00:00"))
    cut = history.cutoff_from_body(render(data)[2], end + dt.timedelta(minutes=30))
    check(f"Redaktionsschluss lesbar: {label}", cut == end.replace(second=0), str(cut))

# Anhang
reasons, titles = [html.escape(d["reason"], quote=False) for d in NEW["dropped"]], [html.escape(d["title"].split(" (")[0], quote=False) for d in NEW["dropped"]]
code, log, page, meta = render(NEW)
check("ohne PDF steht alles in der Mail", meta.get("attachment") is None and all(r in page for r in reasons), log)
files = {}
code, log, page, meta = render(NEW, pdf=True, files=files)
info = meta.get("attachment") or {}
blob, sheet = files.get(info.get("file"), b""), files.get("anhang.html", b"").decode()
check("PDF erzeugt, Prüfsumme stimmt", code == 0 and blob.startswith(b"%PDF-") and hashlib.sha256(blob).hexdigest() == info.get("sha256"), log)
check("Dateiname nur ASCII", info.get("file", "ä").isascii())
check("Mail: Gründe nur für die ersten fünf", all(r in page for r in reasons[:5]) and not any(r in page for r in reasons[5:]))
check("Mail: alle Titel", all(t in page for t in titles))
check("Anhang: alle Gründe und Methodik", all(r in sheet for r in reasons) and "Privatsphäre und Zitate" in sheet)
check("Vorgemerktes steht in der Mail", "Vorgemerkt fürs nächste Briefing" in page and "Privatsphäre und Zitate" not in page)
old_style = copy.deepcopy(NEW)
old_style["method"].append("**Nach Redaktionsschluss erschienen (fürs nächste Briefing):** Testmeldung XYZ")
old_style.pop("next")
check("Vorgemerktes aus alter Methodik bleibt in der Mail", "Testmeldung XYZ" in render(old_style, pdf=True)[2])

# Nachtrag
code, log, page, meta = render(EXTRA)
check("Nachtrag besteht die QA", code == 0 and meta.get("edition") == "nachtrag" and "Nachtrag zum KI-Briefing vom 22.12.2026" in meta.get("subject", ""), log)
check("Nachtrag ohne leere Abschnitte", "Läuft noch" not in page and "aussortiert" not in page and "Keine." not in page)
rejects("Nachtrag ohne Neues", lambda d: d.update(cards=[], shorts=[], radar=[], actions=[]), "keine Mail senden", base=EXTRA)
rejects("Nachtrag ohne Bezug", lambda d: d.pop("base_sent_utc"), "base_sent_utc", base=EXTRA)
rejects("Nachtrag mit Meldung vor dem Fenster", lambda d: d["shorts"][0]["stamps"][0].update(utc="2026-12-22T07:00:00Z"), "vor Fensterbeginn", base=EXTRA)
rejects("unbekannte Ausgabe", lambda d: d.update(edition="extra"), "edition")

# QA-Regeln
rejects("Zeitstempel zu alt", lambda d: d["cards"][0]["stamps"][0].update(utc="2026-12-20T10:00:00Z"), "vor Fensterbeginn")
rejects("Zeitstempel nach Fensterende", lambda d: d["radar"][0]["stamps"][0].update(utc="2026-12-22T12:30:00Z"), "nach Fensterende")
rejects("doppelte Firma", lambda d: d["cards"][1].update(company=d["cards"][0]["company"]), "Mehr als eine Hauptkarte")
quote = "Max Mustermann sagte: „Das ist ein wörtliches Zitat hier“"
rejects("Personenzitat im Text", lambda d: d["cards"][0]["body"].append(quote), "Personenzitat")
rejects("Personenzitat in der Übersicht", lambda d: d["cards"][0].update(summary=quote), "Personenzitat")
rejects("nur Aggregator", lambda d: [s.update(level="aggregator") for s in d["cards"][0]["stamps"]], "nur über Aggregator")
rejects("dreimal Läuft noch", lambda d: d["running"].append(d["running"][0]), "mehr als 2 Einträge")
rejects("veraltete Social-Zahlen", lambda d: None, "älter als 10 Minuten", fake_social(NEW, 11))
rejects("falsche Relevanzstufe", lambda d: d["cards"][0].update(relevance_level="sehr hoch"), "relevance_level")
rejects("fünf Kennzahlen", lambda d: d["cards"][0]["facts"].append({"value": "1", "label": "x"}), "höchstens 4")
rejects("Diagramm ohne Quelle", lambda d: d["cards"][4]["chart"].pop("source"), "chart braucht")
rejects("Diagramm mit Text statt Zahl", lambda d: d["cards"][4]["chart"]["bars"][0].update(value="65"), "Zahl ab 0")
rejects("Diagramm-Maximum zu klein", lambda d: d["cards"][4]["chart"].update(max=60), "Maximum")
rejects("unbekanntes Bildmotiv", lambda d: d["cards"][0].update(image="pressefoto"), "Bildmotiv")
rejects("Aktion mit falscher Kartennummer", lambda d: d["actions"][0].update(card=9), "actions")
rejects("Thread mit falscher Angabe", lambda d: d["cards"][0]["social"]["threads"][0].update(ref="hn:1"), "threads braucht")
gap = fake_social(NEW)
gap["reddit"].pop("1yqg1fr")
rejects("Thread ohne Social-Daten", lambda d: None, "ohne Social-Daten", gap)

print(f"{passed} bestanden, {len(failed)} fehlgeschlagen")
for f in failed:
    print("FEHLER", f)
sys.exit(1 if failed else 0)
