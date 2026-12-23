#!/usr/bin/env python3
"""AI Social Pulse – Renderer mit integriertem QA-CHECK (getestet 01.11.2026).

  python3 -I tools/render_briefing.py out/briefing.json --social out/social.json --out out/
  Optionen:
    --preview        Social-Zahlen dürfen älter als 10 Minuten sein (nur Vorschau;
                     send_mail.py verweigert dann den Versand)
    --embed-images   Bildmotive aus assets/motive/ direkt ins HTML einbetten (nur Vorschau,
                     Outlook zeigt eingebettete Daten-URIs nicht an)
    --no-pdf         Kein Anhang: Aussortiertes und Methodik stehen vollständig in der Mail

Erzeugt out/briefing_google.html (mit eingebetteten Bildern, für den Versand über Gmail),
out/briefing.html (ohne eingebettete Bilder, für die Reserve Brevo), out/briefing.txt und
out/meta.json (Betreff, Preheader, QA-Ergebnis, Anhang). Exit-Code 0 = QA bestanden, 2 = QA-Fehler.
Sind Aussortiertes und Methodik lang, kommen sie vollständig in einen PDF-Anhang; in der Mail
bleiben die wichtigsten Einträge, alle Titel und das Vorgemerkte. Lässt sich das PDF nicht
erzeugen, steht alles in der Mail.
Schema, Mini-Markup ([Text](URL), **fett**, _kursiv_) und Platzhalter ({hn:ID}, {hnp:ID},
{hnrate:ID}, {rd:ID}, {gh:owner/repo}, {bs:handle/rkey}, {x:user/statusid}) sind in README.md
beschrieben.

Zeitfenster: window_start_utc bis now_utc (= JETZT aus Schritt 1, Redaktionsschluss).
Zeitstempel nach now_utc gehören ins nächste Briefing (QA-Fehler). Als „erweitert“ gilt
das Fenster nur, wenn window_extended gesetzt ist oder es mehr als 24 h + 6 min umfasst –
dieselbe Regel wie in mail_history.py.
"""
import argparse
import base64
import datetime as dt
import hashlib
import html
import json
import os
import re
import subprocess
import sys
from zoneinfo import ZoneInfo

UTC = dt.timezone.utc
BERLIN = ZoneInfo("Europe/Berlin")
BRAND = "AI Social Pulse"
SUBJECT_PREFIX = {"briefing": "AI Social Pulse – Dein KI-Briefing für den {date}",   # mail_history.py erkennt beide Betreffs
                  "nachtrag": "AI Social Pulse – Nachtrag zum KI-Briefing vom {date}"}
TOP_DROPPED = 5            # so viele aussortierte Einträge stehen mit Grund in der Mail, wenn es einen Anhang gibt
METHOD_WORDS_IN_MAIL = 150  # längere Methodik wandert in den Anhang
PHOTO_SIZE = (632, 300)     # Anzeigegröße; tools/photos.py speichert ein Drittel größer
PHOTO_MAX = 180 * 1024
PHOTO_LICENSE = re.compile(r"^(CC0( 1\.0)?|CC BY(-SA)? \d\.\d( [a-z]{2,3})?|Public domain|PD\b.*|No restrictions)$", re.I)
GOOGLE_HTML_MAX = 200 * 1024  # Grenze von Google Apps Script für den Mailtext (Bilder zählen dort als Anhang, bis 25 MB)
SUBJECT_MAX = 110
SOCIAL_MAX_AGE = dt.timedelta(minutes=10)
WINDOW_END_TOLERANCE = dt.timedelta(minutes=2)
EXTENDED_AFTER = dt.timedelta(hours=24, minutes=6)
FONT = "font-family:'Segoe UI',Arial,Helvetica,sans-serif;"
LEVELS = {"primary": ("✅", "Primärquelle"), "secondary": ("🟡", "Sekundärquelle"),
          "aggregator": ("🔶", "nur Aggregator")}
AMPEL = {"red": "🔴 überwiegend kritisch", "yellow": "🟡 gemischt", "green": "🟢 überwiegend positiv"}

PH = re.compile(r"\{(hn|hnp|hnrate|rd|gh|bs|x):([^}\s]+)\}")
LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")
BOLD = re.compile(r"\*\*(.+?)\*\*")
ITAL = re.compile(r"(?<![\w*])_(?!\s)(.+?)(?<!\s)_(?![\w*])")
QUOTE = re.compile(r"„([^“]{3,300})“|\"([^\"]{3,300})\"")
SPEECH = re.compile(r"\b(sagte|sagt|schrieb|schreibt|erklärte|erklärt|betonte|betont|meinte|meint|"
                    r"twitterte|postete|warnte|warnt)\b", re.I)
NAME = re.compile(r"\b[A-ZÄÖÜ][a-zäöüß]+(?:\s+[A-ZÄÖÜ][a-zäöüß]+)+\b")


# ------------------------------------------------------------------ helpers
class QA:
    def __init__(self):
        self.errors, self.warnings, self.quotes = [], [], []

    def err(self, m):
        if m not in self.errors:
            self.errors.append(m)

    def warn(self, m):
        if m not in self.warnings:
            self.warnings.append(m)


def parse_utc(s):
    d = dt.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    return d.astimezone(UTC) if d.tzinfo else d.replace(tzinfo=UTC)


def as_int(x):
    """Zahl aus API- oder DOM-Werten (int, "1048", "1.2k", None)."""
    m = re.fullmatch(r"\s*(-?\d+(?:\.\d+)?)\s*([kKmM]?)\s*", str(x if x is not None else 0).replace(",", ""))
    return int(float(m.group(1)) * {"k": 1000, "m": 1000000}.get(m.group(2).lower(), 1)) if m else 0


def de(x):
    """Deutsche Schreibweise: 12551 -> 12.551, 82.7 -> 82,7."""
    s = f"{x:,}" if isinstance(x, int) else f"{x:,.1f}"
    return s.replace(",", "\0").replace(".", ",").replace("\0", ".")


def fmt_dt(d):
    loc = d.astimezone(BERLIN)
    zone = "MESZ" if loc.utcoffset() == dt.timedelta(hours=2) else "MEZ"
    return f"{loc:%d.%m.}, {loc:%H:%M} {zone}"


def fmt_hours(h):
    return f"{h:.1f}".replace(".", ",")


def is_extended(data, now, start):
    flag = data.get("window_extended")
    if isinstance(flag, bool):
        return flag
    return (now - start) > EXTENDED_AFTER


def fmt_age(d, ref):
    h = (ref - d).total_seconds() / 3600
    if h < 1:
        return f"vor {max(int(h * 60), 1)} min"
    return f"vor {h:.0f} h" if h < 48 else f"vor {h / 24:.0f} Tagen"


class Ctx:
    def __init__(self, social, ref, qa, images=None):
        self.social, self.ref, self.qa, self.images = social, ref, qa, images or {}

    def _ph(self, m):
        kind, key = m.group(1), m.group(2)
        try:
            if kind.startswith("hn"):
                d = self.social["hn"][key]
                if kind == "hn":
                    return f"{de(as_int(d['score']))} Punkte / {de(as_int(d['comments']))} Kommentare"
                if kind == "hnp":
                    return f"{de(as_int(d['score']))} Punkte"
                hrs = max((self.ref - dt.datetime.fromtimestamp(d["time"], UTC)).total_seconds() / 3600, 0.5)
                return f"{de(round(d['score'] / hrs))} Punkte/h"
            if kind == "rd":
                d = self.social["reddit"][key]
                return f"{de(as_int(d['score']))} Punkte / {de(as_int(d['comments']))} Kommentare"
            if kind == "bs":
                d = self.social["bluesky"][key]
                return f"{de(as_int(d['likes']))} Likes / {de(as_int(d['reposts']))} Reposts"
            if kind == "x":
                d = self.social["x"][key]
                return f"{de(as_int(d['likes']))} Likes / {de(as_int(d['reposts']))} Reposts"
            d = self.social["github"][key]
            return f"{de(as_int(d['stars']))} Sterne, {de(as_int(d['forks']))} Forks"
        except (KeyError, TypeError):
            self.qa.err(f"Platzhalter {{{kind}:{key}}} ohne Social-Daten – refresh_social.py ausführen")
            return "n/a"

    def subst(self, s):
        return PH.sub(self._ph, s or "")


def a_tag(url, label):
    return (f'<a href="{html.escape(url, quote=True)}" style="color:#1a56db;text-decoration:underline;">'
            f'{html.escape(label)}</a>')


def _inline(t):
    t = html.escape(t, quote=False)
    return ITAL.sub(r"<i>\1</i>", BOLD.sub(r"<b>\1</b>", t))


def md_html(s, ctx):
    s = ctx.subst(s)
    out, pos = [], 0
    for m in LINK.finditer(s):
        out.append(_inline(s[pos:m.start()]))
        out.append(a_tag(m.group(2), m.group(1)))
        pos = m.end()
    out.append(_inline(s[pos:]))
    return "".join(out)


def md_text(s, ctx):
    s = LINK.sub(lambda m: f"{m.group(1)} ({m.group(2)})", ctx.subst(s))
    return ITAL.sub(r"\1", BOLD.sub(r"\1", s))


# ------------------------------------------------------------------ QA
def qa_check(data, social, ref, qa, preview):
    for f in ("date", "now_utc", "window_start_utc", "tldr", "cards", "radar", "running", "dropped", "method"):
        if f not in data:
            qa.err(f"Pflichtfeld fehlt: {f}")
    if not re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", data.get("date", "")):
        qa.err("date muss TT.MM.JJJJ sein")
    edition = data.get("edition", "briefing")
    if edition not in SUBJECT_PREFIX:
        qa.err("edition muss briefing oder nachtrag sein")
    if edition == "nachtrag":
        if not data.get("base_sent_utc"):
            qa.err("Nachtrag ohne base_sent_utc (aus mail_history.py window übernehmen)")
        if not any(data.get(k) for k in ("cards", "shorts", "radar")):
            qa.err("Nachtrag ohne neue Meldung – keine Mail senden, nur im Abschlussbericht berichten")
    now, start = parse_utc(data["now_utc"]), parse_utc(data["window_start_utc"])
    if not (now - dt.timedelta(hours=72, minutes=5) <= start < now):
        qa.err("window_start_utc muss vor now_utc liegen und höchstens 72 h zurückreichen")

    def check_stamps(kind, item):
        name = f"{kind} „{(item.get('title') or item.get('text') or '?')[:50]}“"
        stamps = item.get("stamps") or []
        if not stamps:
            qa.err(f"{name}: keine Zeitstempel")
        for st in stamps:
            try:
                d = parse_utc(st["utc"])
            except (KeyError, ValueError):
                qa.err(f"{name}: Zeitstempel unlesbar")
                continue
            if not (start - dt.timedelta(minutes=1) <= d <= now + WINDOW_END_TOLERANCE):
                where = "nach Fensterende – gehört ins nächste Briefing" if d > now else "vor Fensterbeginn"
                qa.err(f"{name}: Zeitstempel {st['utc']} liegt außerhalb des Fensters ({where})")
            if not str(st.get("url", "")).startswith("http"):
                qa.err(f"{name}: Quellenlink fehlt")
            if st.get("level") not in LEVELS:
                qa.err(f"{name}: Belegstufe fehlt (primary/secondary/aggregator)")
            if not st.get("label"):
                qa.err(f"{name}: Quellen-Label fehlt")
        if stamps and not any(s.get("level") in ("primary", "secondary") for s in stamps):
            qa.err(f"{name}: Inhalt nur über Aggregator belegt – Primär- oder Sekundärquelle nötig")

    companies = {}
    for c in data.get("cards", []):
        check_stamps("Karte", c)
        t = (c.get("title") or "?")[:50]
        for f in ("title", "company", "relevance", "opinion"):
            if not c.get(f):
                qa.err(f"Karte „{t}“: Feld {f} fehlt")
        if not c.get("body"):
            qa.err(f"Karte „{t}“: body fehlt")
        if c.get("status") not in ("new", "update"):
            qa.err(f"Karte „{t}“: status muss new oder update sein")
        if c.get("status") == "update" and not c.get("update_ref"):
            qa.err(f"Karte „{t}“: update_ref fehlt")
        soc = c.get("social") or {}
        if not soc.get("items"):
            qa.err(f"Karte „{t}“: Social-Puls fehlt")
        if soc.get("ampel") not in AMPEL:
            qa.warn(f"Karte „{t}“: keine Stimmungs-Ampel (nur ok, wenn es keine Social-Resonanz gibt)")
        elif not soc.get("basis"):
            qa.err(f"Karte „{t}“: Ampel ohne Basis (wie viele Kommentare gelesen?)")
        key = (c.get("company") or "").strip().lower()
        companies[key] = companies.get(key, 0) + 1
    for k, n in companies.items():
        if k and n > 1:
            qa.err(f"Mehr als eine Hauptkarte für dasselbe Unternehmen: {k}")
    check_layout_fields(data, qa)
    for s in data.get("shorts", []):
        check_stamps("Kurzmeldung", s)
    for r in data.get("radar", []):
        check_stamps("Radar", r)
    if edition == "briefing" and not data.get("radar") and not data.get("radar_note"):
        qa.err("Radar leer und radar_note fehlt")
    if len(data.get("running", [])) > 2:
        qa.err("„Läuft noch“ hat mehr als 2 Einträge")
    for r in data.get("running", []):
        if not r.get("timeline"):
            qa.warn(f"Läuft noch „{r.get('title', '?')}“: Mini-Zeitleiste fehlt")
    if edition == "briefing" and not data.get("dropped"):
        qa.warn("Liste der aussortierten Themen ist leer")
    if edition == "briefing" and not next_items(data):
        qa.warn("next fehlt – Vorgemerktes steht dann nicht in der Mail, der nächste Lauf findet es nicht")

    fetched = social.get("fetched_utc")
    if not fetched:
        qa.err("social.json ohne fetched_utc")
    elif ref - parse_utc(fetched) > SOCIAL_MAX_AGE:
        msg = f"Social-Zahlen älter als 10 Minuten (Stand {fetched})"
        qa.warn(msg + " – nur Vorschau") if preview else qa.err(msg + " – refresh_social.py erneut ausführen")

    for s in iter_texts(data):
        for m in QUOTE.finditer(s):
            pre = s[max(0, m.start() - 90):m.start()]
            q = m.group(1) or m.group(2)
            if SPEECH.search(pre) and NAME.search(pre):
                qa.err(f"Mögliches wörtliches Personenzitat – sinngemäß wiedergeben: „{q[:60]}“")
            elif len(q.split()) >= 3 and q[:80] not in qa.quotes:  # kurze Begriffe nicht auflisten
                qa.quotes.append(q[:80])
        if "](" in LINK.sub("", s):
            qa.warn(f"Link-Markup nicht erkannt (nur http/https): {s[:60]}")


def check_layout_fields(data, qa):
    """Optionale Felder fürs Layout: fehlen sie, wird es schlichter; falsche Werte sind Fehler.
    Fehlerhafte Blöcke werden nach der Meldung entfernt, damit alle Fehler auf einmal gelistet werden."""
    cards = data.get("cards", [])
    if cards and not all(c.get("summary") for c in cards):
        qa.warn("Nicht jede Karte hat summary – statt der Übersichtstabelle erscheint die einfache TL;DR-Liste")
    elif cards and len(data.get("tldr", [])) > 4:
        qa.warn("tldr hat neben den summary-Feldern mehr als 4 Zeilen – Doppelungen mit der Übersicht prüfen")
    if cards and not data.get("actions") and data.get("edition") != "nachtrag":
        qa.warn("actions fehlt – der Kasten „Heute prüfen“ entfällt")
    for a in data.get("actions") or []:
        if not a.get("text") or not (a.get("card") is None or 1 <= a["card"] <= len(cards)):
            qa.err(f"actions: Text fehlt oder Kartennummer passt nicht ({str(a)[:60]})")
    for c in cards:
        t = (c.get("short") or c.get("title") or "?")[:50]
        if c.get("relevance_level") not in (None, "hoch", "mittel", "gering"):
            qa.err(f"Karte „{t}“: relevance_level muss hoch, mittel oder gering sein")
        if len(c.get("short") or "") > 60:
            qa.warn(f"Karte „{t}“: short ist länger als 60 Zeichen")
        threads = (c.get("social") or {}).get("threads") or []
        if any(not re.fullmatch(r"\{(hn|rd):[^}\s]+\}", th.get("ref", "")) or not th.get("label") for th in threads):
            qa.err(f"Karte „{t}“: threads braucht label und ref als {{hn:ID}} oder {{rd:ID}}")
            c["social"]["threads"] = []
        facts = c.get("facts") or []
        if len(facts) > 4 or any(not f.get("value") or not f.get("label") for f in facts):
            qa.err(f"Karte „{t}“: facts braucht höchstens 4 Einträge mit value und label")
            facts = c["facts"] = []
        for f in facts:
            if len(str(f.get("value", ""))) > 11:
                qa.warn(f"Karte „{t}“: Kennzahl „{f['value']}“ ist zu lang für eine Kachel (max. 11 Zeichen)")
        ch = c.get("chart")
        if ch:
            bars, before = ch.get("bars") or [], len(qa.errors)
            if not ch.get("title") or not ch.get("source") or not 2 <= len(bars) <= 7:
                qa.err(f"Karte „{t}“: chart braucht title, source und 2 bis 7 Balken")
            elif any(not isinstance(b.get("value"), (int, float)) or b["value"] < 0 or not b.get("label") for b in bars):
                qa.err(f"Karte „{t}“: chart-Balken brauchen label und eine Zahl ab 0")
            elif max(b["value"] for b in bars) <= 0 or (ch.get("max") and ch["max"] < max(b["value"] for b in bars)):
                qa.err(f"Karte „{t}“: chart-Maximum passt nicht zu den Werten")
            if len(qa.errors) > before:
                c["chart"] = None


def check_images(html_out, ctx, qa):
    """Bilder nur aus config/images.json und den Foto-Verzeichnissen, mit Alternativtext und Maßen – das Layout trägt auch ohne sie."""
    allowed = {html.escape(m["src"], quote=True) for k in ("motive", "fotos") for m in (ctx.images.get(k) or {}).values() if m.get("src")}
    for tag in re.findall(r"<img\b[^>]*>", html_out, re.I):
        src = re.search(r'src="([^"]*)"', tag)
        if not src or src.group(1) not in allowed:
            qa.err("HTML enthält ein Bild, das weder Motiv noch geprüftes Foto ist")
        if not re.search(r'alt="[^"]+"', tag) or not re.search(r'width="\d+" height="\d+"', tag):
            qa.err("Bild ohne Alternativtext oder ohne feste Maße")


def load_images(root, mode, today=None):
    """Bildquellen für Motive und Fotos. mode: "cid" = in der Mail eingebettet, "url" = nur Adressen aus images.json
    (Reserve Brevo, ohne Fotos), "data" = Vorschau. today = Ordner mit den heute geholten Fotos."""
    path = os.path.join(root, "config", "images.json")
    cfg = json.load(open(path, encoding="utf-8")) if os.path.exists(path) else {"motive": {}}
    data_uri = lambda p, kind: f"data:image/{kind};base64," + base64.b64encode(open(p, "rb").read()).decode()
    for key, m in cfg.get("motive", {}).items():
        m["path"] = os.path.join(root, "assets", "motive", f"{key}.png")
        if mode == "url":
            m["src"] = m["url"] if str(m.get("url", "")).startswith("https://") else ""
        elif os.path.exists(m["path"]):
            m["src"] = f"cid:motiv-{key}" if mode == "cid" else data_uri(m["path"], "png")
    cfg["fotos"] = {}
    for folder in (os.path.join(root, "assets", "fotos"), today):   # heute Geholtes geht vor
        index = os.path.join(folder or "", "index.json")
        for key, f in (json.load(open(index, encoding="utf-8")) if folder and os.path.exists(index) else {}).items():
            f["path"] = os.path.join(folder, os.path.basename(f["file"]))
            f["src"] = "" if mode == "url" or not os.path.exists(f["path"]) else f"cid:foto-{key}" if mode == "cid" else data_uri(f["path"], "jpeg")
            cfg["fotos"][key] = f
    return cfg


def check_photos(data, ctx, qa):
    """Fotos brauchen eine freie Lizenz, einen Urheber und eine Quelle; jedes erscheint höchstens einmal."""
    used = [(c.get("short") or c.get("title") or "?", c.get("photo")) for c in data.get("cards", [])] + [("Radar", data.get("radar_photo"))]
    keys = [k for _, k in used if k]
    for name, key in used:
        if not key:
            continue
        f = ctx.images["fotos"].get(key)
        if not f or not os.path.exists(f["path"]):
            qa.err(f"{name[:40]}: Foto „{key}“ nicht gefunden – tools/photos.py list zeigt die vorhandenen")
            continue
        if not PHOTO_LICENSE.match(f.get("license", "")) or not str(f.get("source", "")).startswith("https://"):
            qa.err(f"Foto „{key}“: Lizenz oder Quelle fehlt oder ist nicht zulässig ({f.get('license')})")
        if f.get("license", "").upper().startswith("CC BY") and (not f.get("author") or f["author"] == "unbekannt" or not str(f.get("license_url", "")).startswith("https://")):
            qa.err(f"Foto „{key}“: Urheber oder Lizenzlink fehlt")
        if not f.get("caption") or len(f["caption"]) > 90:
            qa.err(f"Foto „{key}“: Bildunterschrift fehlt oder ist länger als 90 Zeichen")
        if os.path.getsize(f["path"]) > PHOTO_MAX:
            qa.err(f"Foto „{key}“ ist größer als {PHOTO_MAX // 1024} KB – mit tools/photos.py zuschneiden")
        if keys.count(key) > 1:
            qa.err(f"Foto „{key}“ kommt mehrfach vor")
    bare = [n for n, k in used[:-1] if not k]
    if bare and data.get("edition") != "nachtrag":
        qa.warn(f"Ohne Foto: {', '.join(n[:40] for n in bare)} – passendes Foto suchen (tools/photos.py), sonst bleibt das gezeichnete Motiv")


def compact_styles(page):
    """Wiederholte style-Angaben als Klassen in den Kopf auslagern; das halbiert den Mailtext fast.
    Klassenregeln versteht auch das klassische Outlook. Die Stilklasse steht immer an erster Stelle, die
    übrigen Klassen gelten nur für schmale Bildschirme."""
    head, end, body = page.partition("</style>")
    tag = re.compile(r"<(?:p|td|table|a|span|div)\b[^>]*>")
    attr = lambda name, t: re.search(rf' {name}=(?:"([^"]*)"|(\w+))', t)

    def parts(t):
        st, cl = attr("style", t), attr("class", t)
        classes = ((cl.group(1) or cl.group(2)) if cl else "").split()
        props = dict(x.split(":", 1) for x in (st.group(1) if st else "").split(";") if ":" in x)
        if "h" in classes:   # Überschriftenschrift gleich mit in die Stilklasse
            classes.remove("h")
            props["font-family"] = HEAD.split(":", 1)[1].rstrip(";")
        return ";".join(f"{k.strip()}:{v.strip()}" for k, v in props.items()), classes

    counts = {}
    for t in tag.findall(body):
        style, _ = parts(t)
        if style:
            counts[style] = counts.get(style, 0) + 1
    names = {style: f"x{n}" for n, style in enumerate((k for k, v in sorted(counts.items(), key=lambda kv: -kv[1] * len(kv[0])) if v > 1), 1)}

    def swap(m):
        t = m.group(0)
        style, classes = parts(t)
        for name in ("style", "class"):
            found = attr(name, t)
            t = t.replace(found.group(0), "", 1) if found else t
        classes = ([names[style]] if style in names else []) + classes
        extra = (f' class="{" ".join(classes)}"' if classes else "") + (f' style="{style}"' if style and style not in names else "")
        return t[:-1] + extra + ">"

    rules = "".join(f".{name}{{{style}}}\n" for style, name in names.items())
    first, media, rest = head.partition("@media")   # Regeln für schmale Bildschirme müssen danach kommen
    return re.sub(r"\n\s+", "\n", first + rules + media + rest + end + tag.sub(swap, body))


NEXT_HINT = re.compile(r"nächste[sn]?\s+Briefing", re.I)


def next_items(data):
    """Vorgemerktes fürs nächste Briefing: Feld next, sonst passende Methodik-Absätze (alte Fassung)."""
    return data.get("next") or [m for m in data.get("method", []) if NEXT_HINT.search(m[:160])]


def next_text(data):
    items = data.get("next")
    return ["**Vorgemerkt fürs nächste Briefing:** " + " · ".join(items)] if items else next_items(data)


def method_rest(data):
    """Methodik ohne das Vorgemerkte (das steht immer in der Mail)."""
    return [m for m in data.get("method", []) if data.get("next") or m not in next_items(data)]


def wants_attachment(data):
    words = sum(len(LINK.sub(r"\1", m).split()) for m in method_rest(data))
    return len(data.get("dropped", [])) > TOP_DROPPED or words > METHOD_WORDS_IN_MAIL


def count_text(data):
    names = (("cards", "Thema", "Themen"), ("shorts", "Kurzmeldung", "Kurzmeldungen"),
             ("radar", "Meldung aus der Logistik", "Meldungen aus der Logistik"))
    parts = [f"{len(data[k])} {one if len(data[k]) == 1 else many}" for k, one, many in names if data.get(k)]
    return ", ".join(parts[:-1]) + " und " + parts[-1] if len(parts) > 1 else "".join(parts)


def rel_text(rel):
    return " ".join(f"({i}) {x}" for i, x in enumerate(rel, 1)) if isinstance(rel, list) else rel or ""


def iter_texts(data):
    yield from data.get("tldr", [])
    yield data.get("preheader", "")
    yield data.get("notice") or ""
    yield from [a.get("text", "") for a in data.get("actions") or []]
    for c in data.get("cards", []):
        yield from [c.get("title", ""), c.get("trigger_note", ""), rel_text(c.get("relevance")), c.get("opinion", "")]
        yield from [c.get("short") or "", c.get("summary") or ""]
        yield from [f"{f.get('value', '')} {f.get('label', '')}" for f in c.get("facts") or []]
        yield from [t.get("event", "") for t in c.get("timeline") or []]
        yield from [(c.get("chart") or {}).get("title") or "", (c.get("chart") or {}).get("source") or ""]
        yield from c.get("body", [])
        yield from (c.get("social") or {}).get("items", [])
    for s in data.get("shorts", []) + data.get("radar", []):
        yield from [s.get("text", ""), s.get("social") or "", s.get("relevance") or ""]
    for r in data.get("running", []):
        yield from [r.get("title", ""), r.get("trigger", ""), r.get("text", ""), r.get("social", "")]
        yield from [t.get("event", "") for t in r.get("timeline", [])]
    for d in data.get("dropped", []):
        yield from [d.get("title", ""), d.get("reason", "")]
    yield from data.get("method", [])
    yield from data.get("next") or []


# ------------------------------------------------------------------ HTML
# Farben mit fester Bedeutung: Orange = Social-Puls, Blau = Relevanz für P&P-IT, Tinte = Fakten.
INK, TEXT, MUTED, LINE, PAGE, SOFT = "#12283c", "#26384a", "#566879", "#d3dce4", "#e4eaf0", "#f2f5f8"
BLUE, BLUE_BG = "#1d5fa8", "#e9f1fa"
PULSE, PULSE_BG, PULSE_INK = "#f2601f", "#fff3ec", "#8f370b"
HEAD = "font-family:Bahnschrift,'DIN Alternate','Segoe UI',Arial,sans-serif;"
MOOD = {"red": ("#cf2f2f", "überwiegend kritisch"), "yellow": ("#dc9a00", "gemischt"), "green": ("#1b8f3a", "überwiegend positiv")}
RELEVANCE = {"hoch": 3, "mittel": 2, "gering": 1}
TAGE = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")
MONATE = ("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember")


def p(txt, size=15, color=TEXT, margin="0 0 12px 0", extra="", head=False):
    """Absatz; head=True setzt ihn in der Überschriftenschrift (Klasse h im <style>)."""
    return (f'<p{" class=h" if head else ""} style="margin:{margin};font-size:{size}px;line-height:1.55;color:{color};{extra}">'
            f"{txt}</p>")


def tbl(rows, style="", cls="", width="100%"):
    c = f' class="{cls}"' if cls else ""
    return (f'<table role="presentation" width="{width}" cellpadding="0" cellspacing="0" border="0"{c} '
            f'style="border-collapse:collapse;{style}">{rows}</table>')


def td(inner, style="", width="", bg="", cls="", valign="top", head=False):
    cls = " ".join(x for x in (cls, "h" if head else "") if x)
    a = (f' width="{width}"' if width else "") + (f' bgcolor="{bg}"' if bg else "") + (f' class="{cls}"' if cls else "")
    return f'<td{a} valign="{valign}" style="{f"background-color:{bg};" if bg else ""}{style}">{inner}</td>'


def hbar(share, color, height=10):
    """Waagerechter Balken aus Tabellenzellen: braucht kein Bild und kein CSS, das Outlook nicht kennt."""
    w = min(max(round(share * 100), 1), 100)
    thin = f"height:{height}px;font-size:1px;line-height:1px;mso-line-height-rule:exactly;"
    rest = f'<td width="{100 - w}%" style="{thin}">&nbsp;</td>' if w < 100 else ""
    return tbl(f'<tr><td width="{w}%" height="{height}" bgcolor="{color}" style="background-color:{color};{thin}'
               f'border-radius:0 4px 4px 0;">&nbsp;</td>{rest}</tr>')


def split_lead(text):
    """„**Zwischentitel.** Rest“ -> (Zwischentitel, Rest); ohne fetten Anfang -> (None, Text)."""
    m = re.match(r"\*\*(.+?)\*\*\s*(.*)$", text or "", re.S)
    if not m:
        return None, text or ""
    lead = m.group(1).strip().rstrip(":")
    return (lead if re.search(r"\d\.$", lead) else lead.rstrip(".")), m.group(2)   # „21.12.“ behält den Punkt


def split_points(rel):
    """Relevanz als Liste oder als Text mit (1) … (2) … -> (Einleitung, [Punkte])."""
    if isinstance(rel, list):
        return "", rel
    parts = re.split(r"\s*\(\d\)\s+", rel or "")
    return (parts[0], parts[1:]) if len(parts) > 2 else (rel or "", [])


def comments_of(card, ctx):
    """Summe der Kommentare in allen verlinkten HN- und Reddit-Threads einer Karte (None = keine Threads)."""
    soc = card.get("social") or {}
    refs = {(k[:2], i) for t in soc.get("items", []) for k, i in PH.findall(t) if k in ("hn", "hnp", "hnrate", "rd")}
    refs |= {(k[:2], i) for t in soc.get("threads") or [] for k, i in PH.findall(t.get("ref", "")) if k in ("hn", "rd")}
    vals = [as_int((ctx.social.get("hn" if k == "hn" else "reddit") or {}).get(i, {}).get("comments")) for k, i in refs]
    return sum(vals) if vals else None


def relevance_html(level):
    n = RELEVANCE.get(level)
    if not n:
        return ""
    boxes = "".join(f'<span style="color:{BLUE if i < n else "#c2ced9"};">&#9632;</span>' for i in range(3))
    return (f'<span style="font-size:13px;letter-spacing:2px;" aria-hidden="true">{boxes}</span>'
            f'<span style="color:{INK};"> P&amp;P-Relevanz {level}</span>')


def mood_html(ampel):
    if ampel not in MOOD:
        return ""
    color, label = MOOD[ampel]
    return f'<span style="color:{color};font-size:14px;" aria-hidden="true">&#9679;</span> {label}'


def status_html(c):
    if c.get("status") == "update":
        return f'🔄 Update (zuerst am {html.escape(c.get("update_ref", "?"))})'
    return "🆕 Neu"


def sources_html(stamps, ctx, size=12):
    rows = ""
    for st in sorted(stamps, key=lambda x: parse_utc(x["utc"])):
        icon, name = LEVELS.get(st.get("level"), ("?", "?"))
        lock = " 🔒" if st.get("paywall") else ""
        cell = f"padding:2px 10px 2px 0;font-size:{size}px;line-height:1.45;color:{MUTED};"
        rows += (f'<tr>{td(fmt_dt(parse_utc(st["utc"])), cell + "white-space:nowrap;", "122")}'
                 f'{td(a_tag(st["url"], st["label"]) + lock, cell)}{td(f'{icon}<span class="lvl">&nbsp;{name}</span>', cell + "white-space:nowrap;", "112", cls="lv")}</tr>')
    return tbl(rows)


def stamps_html(stamps, ctx):
    parts = []
    for st in stamps:
        icon, name = LEVELS.get(st.get("level"), ("?", "?"))
        lock = " 🔒" if st.get("paywall") else ""
        parts.append(f'{fmt_dt(parse_utc(st["utc"]))} · {a_tag(st["url"], st["label"])}{lock} <span title="{name}">{icon}</span>')
    return p("<br>".join(parts), 12, MUTED, "0 0 6px 0")


def logo_html():
    bars = "".join(td(tbl(f'<tr><td height="{h}" bgcolor="{PULSE}" style="background-color:{PULSE};height:{h}px;font-size:1px;line-height:1px;'
                          f'mso-line-height-rule:exactly;">&nbsp;</td></tr>', width="4"), "padding:0 2px 0 0;", "6", valign="bottom") for h in (6, 13, 18, 9))
    return tbl(f'<tr>{td(tbl(f"<tr>{bars}</tr>", width="24"), "", "34", valign="bottom")}'
               f'{td(BRAND, "font-size:16px;line-height:18px;font-weight:bold;color:#ffffff;", valign="bottom", head=True)}</tr>', "margin:0 0 16px 0;")


def pulse_html(data, start, now):
    """Kopfgrafik: geprüfte Belege je Stunde im Zeitfenster."""
    times = [parse_utc(s["utc"]) for k in ("cards", "shorts", "radar") for it in data.get(k, []) for s in it.get("stamps", [])]
    first = start.replace(minute=0, second=0, microsecond=0)
    hours = int((now - first).total_seconds() // 3600) + 1
    if hours < 8:   # kurzer Nachtrag: zu wenige Balken für eine Aussage
        return ""
    step = 1 if hours <= 30 else 2 if hours <= 54 else 3
    counts = [0] * ((hours + step - 1) // step)
    for t in times:
        i = int((t - first).total_seconds() // 3600) // step
        if 0 <= i < len(counts):
            counts[i] += 1
    top, cells = max(counts + [1]), ""
    for n in counts:
        h, color = (max(round(56 * n / top), 6), PULSE) if n else (3, "#34526c")
        cells += td(tbl(f'<tr><td height="{h}" bgcolor="{color}" style="background-color:{color};height:{h}px;font-size:1px;'
                        f'line-height:1px;mso-line-height-rule:exactly;">&nbsp;</td></tr>', width="60%"), valign="bottom")
    label = f"font-size:12px;line-height:1.4;color:#b9cbdb;padding-top:6px;"
    unit = "nach Stunde" if step == 1 else f"in Abschnitten von {step} Stunden"
    zone = lambda d: f"{d.astimezone(BERLIN):%d.%m., %H Uhr}"
    return tbl(f"<tr>{cells}</tr>") + tbl(
        f'<tr>{td(zone(first), label)}{td(f"{len(times)} geprüfte Belege, {unit}", label + "text-align:center;")}'
        f'{td(zone(now), label + "text-align:right;")}</tr>')


def overview_html(data, ctx):
    cards = data["cards"]
    totals = [comments_of(c, ctx) for c in cards]
    top = max([t for t in totals if t] + [1])
    rows = ""
    for i, (c, n) in enumerate(zip(cards, totals), 1):
        f = ctx.images.get("fotos", {}).get(c.get("photo") or "") or {}
        side = p(relevance_html(c.get("relevance_level")), 12, MUTED, f"{8 if f.get('src') else 2}px 0 6px 0") if c.get("relevance_level") else ""
        if n:
            side += hbar(n / top, PULSE, 8) + p(f"{de(n)} Kommentare", 12, MUTED, "3px 0 2px 0")
        else:
            side += p("ohne Diskussion", 12, MUTED, "0 0 2px 0")
        side += p(mood_html((c.get("social") or {}).get("ampel")), 12, MUTED, "0") if (c.get("social") or {}).get("ampel") in MOOD else ""
        if f.get("src"):   # dieselbe Bilddatei wie in der Karte, macht die Mail nicht schwerer
            side = (f'<a href="#thema-{i}"><img class="thumb" src="{html.escape(f["src"], quote=True)}" width="168" height="80" alt="{html.escape(f["caption"], quote=True)}" '
                    f'style="display:block;width:168px;height:80px;border:0;background-color:{INK};color:#ffffff;font-size:12px;"></a><div class="beside">{side}</div>')
        title = f'<a href="#thema-{i}" style="color:{INK};text-decoration:none;">{md_html(c.get("short") or c["title"], ctx)} <span style="color:{BLUE};">&#8250;</span></a>'
        rule = f"border-top:1px solid {LINE};" if i > 1 else ""
        rows += (f'<tr>{td(str(i), f"{rule}padding:14px 0 14px 0;font-size:24px;line-height:1.05;font-weight:bold;color:{INK};", "34", head=True)}'
                 f'{td(tbl("<tr>" + td(p(title, 16, INK, "0 0 3px 0", "font-weight:bold;line-height:1.3;") + p(md_html(c["summary"], ctx), 14, TEXT, "0"), "padding:0 18px 0 0;", cls="st") + td(side, "", "168", cls="st side") + "</tr>"), f"{rule}padding:13px 0 14px 0;")}</tr>')
    more = "".join(p(md_html(t, ctx), 14, TEXT, "10px 0 0 0") for t in data.get("tldr", []))
    key = (f'<span style="color:{BLUE};">&#9632;</span> Relevanz für P&amp;P-IT, meine Einschätzung &nbsp; '
           f'<span style="color:{PULSE};">&#9632;</span> Kommentare in den verlinkten Threads')
    return p(key, 12, MUTED, "0 0 6px 0") + tbl(rows) + (f'<div style="border-top:1px solid {LINE};font-size:1px;line-height:1px;">&nbsp;</div>{more}' if more else "")


def tldr_html(data, ctx):
    if data.get("cards") and all(c.get("summary") for c in data["cards"]):
        return overview_html(data, ctx)
    return "".join(p(md_html(t, ctx), 14, TEXT, "0 0 9px 0") for t in data["tldr"])


def actions_html(data, ctx):
    acts = data.get("actions") or []
    if not acts:
        return ""
    rows = ""
    for a in acts:
        ref = f' <a href="#thema-{a["card"]}" style="color:{BLUE};">Thema {a["card"]}</a>' if a.get("card") else ""
        rows += (f'<tr>{td("&#9744;", f"font-size:18px;line-height:1.2;color:{BLUE};padding:5px 0;", "30")}'
                 f'{td(md_html(a["text"], ctx) + ref, f"padding:6px 0;font-size:14px;line-height:1.5;color:{TEXT};")}</tr>')
    return tbl("<tr>" + td(p("Heute prüfen, falls ihr die Produkte einsetzt", 18, INK, "0 0 6px 0", "font-weight:bold;", head=True) + tbl(rows),
                           "padding:18px 20px;", bg=BLUE_BG) + "</tr>", "margin:22px 0 0 0;")


def facts_html(facts, ctx):
    w = 100 // max(len(facts), 1)
    cells = "".join(td(p(md_html(f["value"], ctx), 25, INK, "0", "font-weight:bold;line-height:1.15;", head=True)
                       + p(md_html(f["label"], ctx), 12, MUTED, "3px 0 0 0", "line-height:1.4;"),
                       f"padding:12px 12px 12px 0;border-top:2px solid {INK};border-bottom:1px solid {LINE};", f"{w}%", cls="fact") for f in facts)
    return tbl(f"<tr>{cells}</tr>", "margin:4px 0 18px 0;")


def chart_html(ch, ctx):
    top = ch.get("max") or max(b["value"] for b in ch["bars"])
    rows = ""
    for b in ch["bars"]:
        strong = "font-weight:bold;" if b.get("highlight") else ""
        t = f"font-size:13px;line-height:1.35;color:{INK if b.get('highlight') else TEXT};{strong}"
        rows += (f'<tr>{td(html.escape(b["label"]), t + "padding:5px 12px 5px 0;", "30%", valign="middle")}'
                 f'{td(hbar(b["value"] / top, INK if b.get("highlight") else "#aebfcd", 14), "padding:5px 0;", valign="middle")}'
                 f'{td(de(b["value"]) + html.escape(ch.get("unit", "")), t + "padding:5px 0 5px 10px;text-align:right;white-space:nowrap;", "58", valign="middle")}</tr>')
    return tbl("<tr>" + td(p(md_html(ch["title"], ctx), 14, INK, "0 0 6px 0", "font-weight:bold;") + tbl(rows)
                           + p(md_html(ch.get("source", ""), ctx), 12, MUTED, "8px 0 0 0"), "padding:16px 18px;", bg=SOFT) + "</tr>", "margin:4px 0 18px 0;")


def timeline_html(steps, ctx, bg_line=LINE):
    rows = "".join(f'<tr>{td(html.escape(t["date"]), f"padding:0 12px 9px 0;font-size:13px;line-height:1.45;font-weight:bold;color:{INK};white-space:nowrap;", "74")}'
                   f'{td(md_html(t["event"], ctx), f"border-left:2px solid {bg_line};padding:0 0 9px 14px;font-size:13px;line-height:1.45;color:{TEXT};")}</tr>' for t in steps)
    return tbl(rows, "margin:4px 0 14px 0;")


def threads_html(soc, ctx):
    rows, vals = "", []
    for t in soc.get("threads") or []:
        kind, key = PH.fullmatch(t["ref"]).groups()
        d = (ctx.social.get("hn" if kind == "hn" else "reddit") or {}).get(key)
        if d is None:
            ctx.qa.err(f"Thread {t['ref']} ohne Social-Daten – refresh_social.py ausführen")
            continue
        url = f"https://news.ycombinator.com/item?id={key}" if kind == "hn" else f"https://www.reddit.com/comments/{key}/"
        rate = ctx.subst(f"{{hnrate:{key}}}") if kind == "hn" else ""
        vals.append((as_int(d.get("comments")), a_tag(url, t["label"]), f"{de(as_int(d.get('score')))} Punkte" + (f", {rate}" if rate else "")))
    if not vals:
        return ""
    if len(vals) == 1:   # ein einzelner Balken hätte keinen Vergleichswert
        n, link, sub = vals[0]
        return p(f"{link}: {de(n)} Kommentare, {sub}", 13, INK, "10px 0 0 0")
    top = max([v[0] for v in vals] + [1])
    small = f"font-size:12px;line-height:1.35;color:{MUTED};"
    for n, link, sub in sorted(vals, key=lambda v: -v[0]):
        rows += (f'<tr>{td(p(link, 13, INK, "0", "line-height:1.35;") + p(sub, 12, MUTED, "1px 0 0 0", "line-height:1.35;"), "padding:3px 14px 3px 0;", "46%", valign="middle")}'
                 f'{td(hbar(n / top, PULSE, 12) if n else "", "padding:5px 0;", valign="middle")}'
                 f'{td(de(n), f"padding:5px 0 5px 10px;text-align:right;font-size:13px;color:{INK};", "44", valign="middle")}</tr>')
    head = f'<tr>{td("Thread", small)}{td("", small)}{td("Kommentare", small + "text-align:right;white-space:nowrap;", "44")}</tr>'
    return tbl(head + rows, "margin:8px 0 12px 0;")


def motif_html(key, ctx):
    m = (ctx.images.get("motive") or {}).get(key or "") or {}
    if not m.get("src"):
        return ""
    w, h = ctx.images["width"], ctx.images["height"]
    return tbl("<tr>" + td(f'<img src="{html.escape(m["src"], quote=True)}" width="{w}" height="{h}" alt="{html.escape(m["alt"], quote=True)}" '
                           f'style="display:block;width:100%;max-width:{w}px;height:auto;border:0;color:#ffffff;font-size:13px;">', bg=INK) + "</tr>")


def picture_html(photo, motif, ctx):
    """Foto mit Bildunterschrift und Nachweis, sonst das gezeichnete Motiv, sonst nichts."""
    f = ctx.images.get("fotos", {}).get(photo or "") or {}
    if not f.get("src"):
        return motif_html(motif, ctx)
    w, h = PHOTO_SIZE
    link = lambda url, text: f'<a href="{html.escape(url, quote=True)}" style="color:{MUTED};">{html.escape(text)}</a>'
    author = link(f["source"], f["author"] if f.get("author") and f["author"] != "unbekannt" else "Wikimedia Commons")
    licence = link(f["license_url"], f["license"]) if str(f.get("license_url", "")).startswith("https://") else html.escape("gemeinfrei" if f["license"].lower().startswith(("public", "pd")) else f["license"])
    return tbl("<tr>" + td(f'<img src="{html.escape(f["src"], quote=True)}" width="{w}" height="{h}" alt="{html.escape(f["caption"], quote=True)}" '
                           f'style="display:block;width:100%;max-width:{w}px;height:auto;border:0;color:#ffffff;font-size:13px;">', bg=INK) + "</tr><tr>"
               + td(f'{"Symbolfoto" if f.get("symbol") else "Foto"}: {html.escape(f["caption"])} · {author}, {licence}, Ausschnitt',
                    f"padding:6px 0 0 0;font-size:12px;line-height:1.4;color:{MUTED};") + "</tr>")


def card_html(c, i, ctx):
    soc = c.get("social") or {}
    image = picture_html(c.get("photo"), c.get("image"), ctx)
    small = f"font-size:13px;line-height:1.4;color:{MUTED};"
    kicker = " · ".join(x for x in (f'<b style="color:{INK};">{html.escape(c["category"])}</b>' if c.get("category") else "", status_html(c)) if x)
    head = tbl(f'<tr>{td(str(i), f"font-size:44px;line-height:1;font-weight:bold;color:{INK};", "52", valign="middle", head=True)}'
               f'{td(kicker + ("<br>" + relevance_html(c["relevance_level"]) if c.get("relevance_level") else ""), small, valign="middle")}</tr>',
               f"margin:{'14px' if image else '0'} 0 8px 0;")
    times = sorted(parse_utc(s["utc"]) for s in c["stamps"])
    span = fmt_dt(times[0]) if len(times) == 1 else f"{fmt_dt(times[0])} bis {fmt_dt(times[-1])}"
    dates = p(f"📅 {span} · {len(times)} {'Quelle' if len(times) == 1 else 'Quellen'} am Ende des Themas", 12, MUTED, "0 0 12px 0")
    note = tbl("<tr>" + td(p(md_html(c["trigger_note"], ctx), 13, TEXT, "0"), f"border-left:3px solid #c9a227;padding:2px 0 2px 12px;") + "</tr>",
               "margin:0 0 16px 0;") if c.get("trigger_note") else ""
    body = ""
    for x in c.get("body", []):
        sub, rest = split_lead(x)
        body += (p(md_html(sub, ctx), 16, INK, "16px 0 3px 0", "font-weight:bold;line-height:1.35;", head=True) if sub else "") + (p(md_html(rest, ctx)) if rest else "")
    mood = mood_html(soc.get("ampel"))
    social = tbl("<tr>" + td(
        tbl(f'<tr>{td("Social-Puls", f"font-size:17px;font-weight:bold;color:{PULSE_INK};", head=True)}{td(mood, f"text-align:right;font-size:13px;color:{INK};")}</tr>')
        + (p("Basis: " + md_html(soc["basis"], ctx), 12, MUTED, "2px 0 0 0") if soc.get("basis") else "") + threads_html(soc, ctx)
        + "".join(p(md_html(x, ctx), 14, TEXT, "10px 0 0 0") for x in soc.get("items", [])), "padding:16px 18px;", bg=PULSE_BG) + "</tr>", "margin:20px 0 0 0;")
    intro, points = split_points(c["relevance"])
    rel = (p(md_html(intro, ctx), 14, TEXT, "0 0 4px 0") if intro.strip() else "") + tbl("".join(
        f'<tr>{td(str(n), f"padding:5px 0;font-size:16px;line-height:1.3;font-weight:bold;color:{BLUE};", "24", head=True)}'
        f'{td(md_html(x, ctx), f"padding:5px 0;font-size:14px;line-height:1.55;color:{TEXT};")}</tr>' for n, x in enumerate(points, 1)))
    rel = tbl("<tr>" + td(p(f'Relevanz für P&amp;P-IT <span style="font-size:12px;font-weight:normal;color:{MUTED};">Einordnung</span>', 17, BLUE,
                            "0 0 4px 0", "font-weight:bold;", head=True) + rel, "padding:16px 18px;", bg=BLUE_BG) + "</tr>", "margin:12px 0 0 0;")
    opinion = tbl("<tr>" + td(p("Meine Meinung", 17, INK, "0 0 3px 0", "font-weight:bold;", head=True) + p(md_html(c["opinion"], ctx), 15, TEXT, "0"),
                              f"border-left:4px solid {INK};padding:2px 0 2px 16px;") + "</tr>", "margin:20px 0 18px 0;")
    return (f'<a name="thema-{i}" id="thema-{i}"></a>'
            + tbl("<tr>" + td(image + head + p(md_html(c["title"], ctx), 23, INK, "0 0 8px 0", "font-weight:bold;line-height:1.25;", head=True) + dates
                              + (facts_html(c["facts"], ctx) if c.get("facts") else "") + note
                              + (timeline_html(c["timeline"], ctx) if c.get("timeline") else "") + body
                              + (chart_html(c["chart"], ctx) if c.get("chart") else "") + social + rel + opinion
                              + p("Quellen und Zeitstempel", 13, INK, "0 0 2px 0", "font-weight:bold;") + sources_html(c["stamps"], ctx),
                              "" if image else f"border-top:5px solid {INK};padding-top:14px;") + "</tr>", "margin:0 0 44px 0;"))


def entry_html(it, ctx):
    title, rest = split_lead(it["text"])
    rest, _, hint = rest.partition(" Relevant für P&P-IT: ")
    hint = it.get("relevance") or hint
    soc = "💬 " + md_html(it["social"], ctx) if it.get("social") else "📰 ohne Social-Echo"
    head = f'{html.escape(it.get("emoji", ""))} {md_html(title, ctx)}' if title else html.escape(it.get("emoji", ""))
    rel = ""
    if hint:
        rel = p(f'<b style="color:{BLUE};">Für P&amp;P:</b> ' + md_html(hint, ctx), 13, TEXT, "0 0 8px 0")
    return (p(head, 16, INK, "0 0 4px 0", "font-weight:bold;line-height:1.3;", head=True) + p(md_html(rest, ctx), 14, TEXT, "0 0 8px 0") + rel
            + stamps_html(it["stamps"], ctx) + p(soc, 12, MUTED, "0"))


def shorts_html(items, ctx):
    rows, style = "", f"border-top:2px solid {INK};padding:12px 0 22px 0;"
    for k in range(0, len(items), 2):
        pair = items[k:k + 2]
        right = td(entry_html(pair[1], ctx), style, "48%", cls="st") if len(pair) > 1 else td("&nbsp;", "", "48%", cls="gut")
        rows += f'<tr>{td(entry_html(pair[0], ctx), style, "48%", cls="st")}{td("&nbsp;", "font-size:1px;", "4%", cls="gut")}{right}</tr>'
    return tbl(rows)


def radar_html(items, ctx):
    return "".join(tbl("<tr>" + td(entry_html(r, ctx), f"border-left:4px solid {BLUE};padding:2px 0 2px 16px;") + "</tr>", "margin:0 0 24px 0;") for r in items)


def running_html(r, ctx):
    return tbl("<tr>" + td(p(md_html(r["title"], ctx), 17, INK, "0 0 4px 0", "font-weight:bold;line-height:1.3;", head=True)
                           + p("Auslöser: " + md_html(r.get("trigger", ""), ctx), 12, MUTED, "0 0 10px 0") + timeline_html(r.get("timeline", []), ctx, "#b8c6d2")
                           + p(md_html(r.get("text", ""), ctx), 14, TEXT, "0 0 8px 0") + p("💬 " + md_html(r.get("social", ""), ctx), 12, MUTED, "0"),
                           "padding:18px 20px;", bg=SOFT) + "</tr>", "margin:0 0 14px 0;")


def dropped_html(items, ctx):
    cell = f"border-top:1px solid {LINE};padding:7px 0;font-size:12px;line-height:1.5;"
    return tbl("".join(f'<tr>{td(md_html(d["title"], ctx), cell + f"color:{INK};padding-right:18px;", "46%", cls="st")}'
                       f'{td(md_html(d["reason"], ctx), cell + f"color:{MUTED};", cls="st nob")}</tr>' for d in items))


def section(txt, note=""):
    return p(txt, 27, INK, "40px 0 4px 0", "font-weight:bold;line-height:1.2;", head=True) + p(note, 13, MUTED, "0 0 18px 0")


def reading_minutes(data):
    keys = ("title", "summary", "body", "relevance", "opinion", "social", "text", "trigger_note")
    flat = lambda v: " ".join(map(flat, v.values() if isinstance(v, dict) else v)) if isinstance(v, (list, dict)) else str(v or "")
    words = sum(len(LINK.sub(r"\1", flat(it.get(k))).split()) for s in ("cards", "shorts", "radar", "running") for it in data.get(s, []) for k in keys)
    return max(round(words / 220), 1)


def dropped_section(data, ctx, attachment):
    items = data.get("dropped", [])
    title = "🚫 Vom Frische-Gate aussortiert"
    if not attachment:
        return section(title, f"{len(items)} Einträge mit Grund") + dropped_html(items, ctx)
    rest = items[TOP_DROPPED:]
    more = p("<b>Außerdem aussortiert:</b> " + " · ".join(md_html(d["title"], ctx) for d in rest), 12, MUTED, "12px 0 0 0") if rest else ""
    note = f"Die wichtigsten {TOP_DROPPED} von {len(items)}, alle mit Grund im Anhang" if rest else f"{len(items)} Einträge mit Grund"
    return section(title, note) + dropped_html(items[:TOP_DROPPED], ctx) + more


def method_section(data, ctx, meta, attachment):
    lines = [html.escape(m) for m in meta["method_auto"]] + [md_html(m, ctx) for m in next_text(data)]
    if attachment:
        lines.append(f"<b>Im Anhang ({html.escape(attachment)}):</b> Abgleich mit den letzten Briefings, Besonderheiten bei Zeitstempeln, nicht "
                     "erreichbare Quellen und alle aussortierten Themen mit Grund.")
    else:
        lines += [md_html(m, ctx) for m in method_rest(data)]
    return section("🔬 Methodik") + "".join(p(m, 12, MUTED, "0 0 8px 0") for m in lines)


def appendix_html(data, ctx, meta):
    """Druckvorlage für den PDF-Anhang (nur Chromium, deshalb ohne Rücksicht auf Mailprogramme)."""
    rows = "".join(f'<tr><td class="n">{n}</td><td class="t">{md_html(d["title"], ctx)}</td><td>{md_html(d["reason"], ctx)}</td></tr>'
                   for n, d in enumerate(data.get("dropped", []), 1))
    method = ""
    for m in meta["method_auto"] + method_rest(data) + next_text(data):
        lead, rest = split_lead(m)
        if not lead:
            lead, _, rest = m.partition(": ")
        method += f"<dt>{md_html(lead, ctx)}</dt><dd>{md_html(rest, ctx)}</dd>"
    return f"""<!DOCTYPE html>
<html lang="de"><head><meta charset="utf-8"><title>{BRAND}: Anhang zum Briefing vom {html.escape(data['date'])}</title>
<style>
* {{ box-sizing: border-box; }}
body {{ margin: 0; font: 9.5pt/1.5 'Segoe UI', Inter, Arial, sans-serif; color: {TEXT}; -webkit-print-color-adjust: exact; print-color-adjust: exact; }}
header {{ background: {INK}; color: #fff; padding: 7mm 8mm; margin-bottom: 8mm; }}
header b {{ font-size: 10pt; }} header b::before {{ content: ""; display: inline-block; width: 3mm; height: 3mm; margin-right: 2mm; background: {PULSE}; }}
h1 {{ font-size: 20pt; line-height: 1.2; margin: 3mm 0 1mm; }} header p {{ margin: 0; color: #d5e1ec; }}
h2 {{ font-size: 14pt; line-height: 1.25; color: {INK}; margin: 0 0 1mm; break-after: avoid; }} h2 + p {{ margin: 0 0 4mm; color: {MUTED}; break-after: avoid; }}
table {{ width: 100%; border-collapse: collapse; margin-bottom: 9mm; }} thead {{ display: table-header-group; }}
th {{ text-align: left; font-size: 8.5pt; color: {MUTED}; padding: 0 0 1.5mm; border-bottom: 0.5mm solid {INK}; }}
td {{ vertical-align: top; padding: 2mm 0; border-bottom: 0.2mm solid {LINE}; }} tr {{ break-inside: avoid; }}
.n {{ width: 8mm; font-weight: bold; color: {INK}; }} .t {{ width: 74mm; padding-right: 6mm; color: {INK}; font-weight: 600; }}
dl {{ display: grid; grid-template-columns: 50mm 1fr; margin: 0; }}
dt, dd {{ margin: 0; padding: 2.2mm 0; border-top: 0.2mm solid {LINE}; }} dt {{ padding-right: 6mm; font-weight: 600; color: {INK}; }}
a {{ color: {BLUE}; }}
</style></head><body>
<header><b>{BRAND}</b><h1>Anhang zum Briefing vom {html.escape(data['date'])}</h1><p>Alle aussortierten Themen mit Grund und die vollständige Methodik</p></header>
<h2>Vom Frische-Gate aussortiert</h2><p>{len(data.get('dropped', []))} Themen, die es nicht ins Briefing geschafft haben</p>
<table><thead><tr><th></th><th>Thema</th><th>Grund</th></tr></thead><tbody>{rows}</tbody></table>
<h2>Methodik</h2><p>Wie dieses Briefing entstanden ist und wo seine Grenzen liegen</p>
<dl>{method}</dl>
</body></html>"""


def build_html(data, ctx, meta, attachment=None):
    now, start = parse_utc(data["now_utc"]), parse_utc(data["window_start_utc"])
    hours = (now - start).total_seconds() / 3600
    extended = is_extended(data, now, start)
    follow_up = data.get("edition") == "nachtrag"
    # mail_history.py liest den Redaktionsschluss im nächsten Lauf aus dieser Zeile („Fenster … – …“)
    window = f"Fenster {fmt_dt(start)} – {fmt_dt(now)}" + (f" (erweitert auf {fmt_hours(hours)} h)" if extended else "")
    day = dt.datetime.strptime(data["date"], "%d.%m.%Y")
    long_date = f"{day.day}. {MONATE[day.month - 1]} {day.year}"
    minutes = reading_minutes(data)
    if follow_up:
        base = parse_utc(data["base_sent_utc"]).astimezone(BERLIN) if data.get("base_sent_utc") else None
        headline = f"Nachtrag, {long_date}"
        counts = f"{count_text(data)}, neu seit {f'der Mail von {base:%H:%M} Uhr' if base else 'der letzten Mail'}. Lesezeit etwa {minutes} {'Minute' if minutes == 1 else 'Minuten'}."
    else:
        headline = f"{TAGE[day.weekday()]}, {long_date}"
        counts = f"{count_text(data)}. Überblick in 2, alles in etwa {minutes} Minuten."
    disclosure = ("Offenlegung: Recherche und Text stammen von Claude, einem KI-Modell von Anthropic. Bei Anthropic-Themen besteht ein "
                  "möglicher Interessenkonflikt; die Einordnung dort ist bewusst nüchtern gehalten und folgt denselben Maßstäben wie "
                  "bei Wettbewerbern.")
    parts = []
    if data.get("cards") or data.get("tldr"):
        parts += [p("📌 TL;DR: die Lage auf einen Blick" if not follow_up else "📌 TL;DR: was neu ist", 27, INK, "24px 0 6px 0",
                    "font-weight:bold;line-height:1.2;", head=True), tldr_html(data, ctx)]
    parts += [actions_html(data, ctx), p(disclosure, 12, MUTED, "18px 0 0 0")]
    # Im Nachtrag entfallen leere Abschnitte, im Briefing steht dort ausdrücklich, dass es nichts gab
    if data.get("cards") or not follow_up:
        since = f"Seit {fmt_dt(start)}" if extended or follow_up else "Aus den letzten 24 Stunden"
        parts += [section("🟢 Frisch", f"{since}, sortiert nach Relevanz für P&amp;P-IT"), *(card_html(c, i, ctx) for i, c in enumerate(data["cards"], 1))]
    if data.get("shorts") or not follow_up:
        parts += [section("📰 Kurz notiert"), shorts_html(data["shorts"], ctx) if data.get("shorts") else p("Keine weiteren Kurzmeldungen.", 14, MUTED)]
    if data.get("radar") or data.get("radar_note") or not follow_up:
        image = picture_html(data.get("radar_photo"), data.get("radar_image"), ctx) if data.get("radar") else ""
        parts += [section("📦 Logistik- &amp; DHL-Radar"), image + ('<div style="font-size:18px;line-height:18px;">&nbsp;</div>' if image else ""),
                  radar_html(data.get("radar", []), ctx), p(md_html(data["radar_note"], ctx), 14, TEXT) if data.get("radar_note") else ""]
    if data.get("running") or not follow_up:
        parts += [section("🗓️ Läuft noch", "Ältere Themen, die weiter wichtig sind"),
                  "".join(running_html(r, ctx) for r in data.get("running", [])) or p("Keine.", 14, MUTED)]
    if data.get("dropped") or not follow_up:
        parts.append(dropped_section(data, ctx, attachment))
    parts.append(method_section(data, ctx, meta, attachment))
    content = "\n".join(x for x in parts if x)
    notice = tbl("<tr>" + td(p(md_html(data["notice"], ctx), 13, TEXT, "0"), "padding:10px 24px;", bg="#fdf3d3", cls="px") + "</tr>") if data.get("notice") else ""
    pre = html.escape(meta["preheader"]) + "&zwnj;&nbsp;" * 90
    return f"""<!DOCTYPE html>
<html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light"><meta name="supported-color-schemes" content="light">
<title>{BRAND} – {html.escape(data['date'])}</title>
<style>
:root {{ color-scheme: light; supported-color-schemes: light; }}
table {{ mso-table-lspace: 0pt; mso-table-rspace: 0pt; }}
td, p {{ {FONT} }}
.h {{ {HEAD} }}
@media only screen and (max-width: 700px) {{
  .container {{ width: 100% !important; }}
  .px {{ padding-left: 16px !important; padding-right: 16px !important; }}
  .st {{ display: block !important; width: 100% !important; box-sizing: border-box !important; padding-right: 0 !important; }}
  .side {{ padding-top: 8px !important; max-width: 340px !important; }}
  .thumb {{ float: left !important; width: 126px !important; height: 60px !important; margin: 4px 14px 0 0 !important; }}
  .beside {{ overflow: hidden !important; }}
  .nob {{ border-top: 0 !important; padding-top: 0 !important; }}
  .gut, .lvl {{ display: none !important; }}
  .lv {{ width: 20px !important; }}
  .fact {{ display: inline-block !important; width: 49% !important; box-sizing: border-box !important; vertical-align: top !important; border-bottom: 0 !important; }}
}}
</style></head>
<body style="margin:0;padding:0;background-color:{PAGE};">
<div style="display:none;max-height:0;overflow:hidden;mso-hide:all;font-size:1px;line-height:1px;color:{PAGE};opacity:0;">{pre}</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" bgcolor="{PAGE}" style="background-color:{PAGE};">
<tr><td align="center" style="{FONT}">
<table role="presentation" class="container" width="680" cellpadding="0" cellspacing="0" border="0" style="width:680px;border-collapse:collapse;">
 <tr><td class="px" bgcolor="{INK}" style="background-color:{INK};padding:26px 24px 22px 24px;">
  {logo_html()}
  {p(headline, 32, "#ffffff", "0 0 4px 0", "font-weight:bold;line-height:1.2;", head=True)}
  {p(counts, 15, "#d5e1ec", "0 0 22px 0")}
  {pulse_html(data, start, now)}
  {p(f"{window} · Social-Stand {meta['social_stand']}", 12, "#b9cbdb", "14px 0 0 0")}
 </td></tr>
 <tr><td bgcolor="#ffffff" style="background-color:#ffffff;">{notice}</td></tr>
 <tr><td class="px" bgcolor="#ffffff" style="background-color:#ffffff;padding:4px 24px 30px 24px;">
  {content}
 </td></tr>
 <tr><td class="px" bgcolor="{INK}" style="background-color:{INK};padding:18px 24px;">
  {p(f"{BRAND} · erstellt am {meta['rendered_local']}. Belegstufen: ✅ Primärquelle, 🟡 Sekundärquelle, 🔶 nur Aggregator, 🔒 Paywall oder Sperre. Zitate nur sinngemäß, Meinungen gekennzeichnet.", 12, "#b9cbdb", "0")}
 </td></tr>
</table>
</td></tr></table>
</body></html>"""


# ------------------------------------------------------------------ TEXT
def stamps_text(stamps, ctx):
    out = []
    for st in stamps:
        d = parse_utc(st["utc"])
        icon, name = LEVELS.get(st.get("level"), ("?", "?"))
        lock = " [Paywall]" if st.get("paywall") else ""
        out.append(f"{fmt_dt(d)} ({fmt_age(d, ctx.ref)}) · {st['label']}{lock} {icon} {name}: {st['url']}")
    return "   " + " | ".join(out)


def build_text(data, ctx, meta, attachment=None):
    follow_up = data.get("edition") == "nachtrag"
    now, start = parse_utc(data["now_utc"]), parse_utc(data["window_start_utc"])
    T = lambda s: md_text(s, ctx)
    ext = f" (erweitert auf {fmt_hours((now - start).total_seconds() / 3600)} h)" if is_extended(data, now, start) else ""
    L = [f"{BRAND.upper()} – {'Nachtrag zum KI-Briefing vom' if follow_up else 'Dein KI-Briefing für den'} {data['date']}",
         f"Fenster {fmt_dt(start)} – {fmt_dt(now)}{ext} · Social-Stand {meta['social_stand']}", "", "TL;DR"]
    if data["cards"] and all(c.get("summary") for c in data["cards"]):
        for i, c in enumerate(data["cards"], 1):
            level = f" [P&P-Relevanz {c['relevance_level']}]" if c.get("relevance_level") else ""
            L.append(f"{i}. {T(c.get('short') or c['title'])}{level}: {T(c['summary'])}")
    L += [f"- {T(t)}" for t in data["tldr"]]
    if data.get("notice"):
        L += ["", "Hinweis: " + T(data["notice"])]
    if data.get("actions"):
        L += ["", "HEUTE PRÜFEN, FALLS IHR DIE PRODUKTE EINSETZT"]
        L += [f"[ ] {T(a['text'])}" + (f" (Thema {a['card']})" if a.get("card") else "") for a in data["actions"]]
    L += ["", "Offenlegung: Recherche und Text stammen von Claude (Anthropic). Bei Anthropic-Themen besteht ein "
              "möglicher Interessenkonflikt."]
    if data["cards"] or not follow_up:   # im Nachtrag entfallen leere Abschnitte
        L += ["", "=== FRISCH ==="]
    for c in data["cards"]:
        tag = "NEU" if c.get("status") == "new" else f"UPDATE (zuerst im Briefing vom {c.get('update_ref', '?')})"
        L += ["", f"{c.get('emoji', '')} {T(c['title'])}  [{tag}]", stamps_text(c["stamps"], ctx)]
        if c.get("trigger_note"):
            L.append("   Hinweis: " + T(c["trigger_note"]))
        if c.get("facts"):
            L.append("Kennzahlen: " + " | ".join(f"{T(f['value'])} {T(f['label'])}" for f in c["facts"]))
        L += [f"   {t['date']} -> {T(t['event'])}" for t in c.get("timeline") or []]
        L += [T(x) for x in c.get("body", []) if x]
        if c.get("chart"):
            ch = c["chart"]
            L.append(f"{T(ch['title'])}: " + ", ".join(f"{b['label']} {de(b['value'])}{ch.get('unit', '')}" for b in ch["bars"]) + f". {T(ch['source'])}")
        soc = c.get("social") or {}
        L.append("Social-Puls:" + (f" {AMPEL[soc['ampel']]} · Basis: {T(soc.get('basis', ''))}" if soc.get("ampel") in AMPEL else ""))
        for t in soc.get("threads") or []:
            L.append(f" - {t['label']}: {ctx.subst(t['ref'])}")
        L += [f" - {T(x)}" for x in soc.get("items", [])]
        L += [f"Relevanz für P&P-IT (Einordnung): {T(rel_text(c['relevance']))}", f"Meine Meinung: {T(c['opinion'])}"]
    if data.get("shorts") or not follow_up:
        L += ["", "Kurz notiert:"]
    for s in data.get("shorts", []):
        L += [f" {s.get('emoji', '')} {T(s['text'])}", stamps_text(s["stamps"], ctx),
              "    Social: " + (T(s["social"]) if s.get("social") else "ohne Social-Echo")]
    if data.get("radar") or data.get("radar_note") or not follow_up:
        L += ["", "=== LOGISTIK- & DHL-RADAR ==="]
    for r in data.get("radar", []):
        L += [f" {r.get('emoji', '')} {T(r['text'])}", stamps_text(r["stamps"], ctx)]
        if r.get("relevance"):
            L.append("    Relevanz: " + T(r["relevance"]))
        L.append("    Social: " + (T(r["social"]) if r.get("social") else "ohne Social-Echo"))
    if data.get("radar_note"):
        L.append(" " + T(data["radar_note"]))
    if data.get("running") or not follow_up:
        L += ["", "=== LÄUFT NOCH (älter) ==="]
    for r in data.get("running", []):
        L += ["", T(r["title"]), "   Auslöser: " + T(r.get("trigger", ""))]
        L += [f"   {t['date']} -> {T(t['event'])}" for t in r.get("timeline", [])]
        L += [T(r.get("text", "")), "Social: " + T(r.get("social", ""))]
    dropped = data.get("dropped", [])
    if dropped or not follow_up:
        L += ["", "=== VOM FRISCHE-GATE AUSSORTIERT ==="]
        L += [f" x {T(d['title'])}: {T(d['reason'])}" for d in (dropped[:TOP_DROPPED] if attachment else dropped)]
        if attachment and dropped[TOP_DROPPED:]:
            L.append(" Außerdem aussortiert (Gründe im Anhang): " + " · ".join(T(d["title"]) for d in dropped[TOP_DROPPED:]))
    L += ["", "=== METHODIK ==="] + [f" - {m}" for m in meta["method_auto"]]
    L += [f" - {T(m)}" for m in next_text(data) + ([] if attachment else method_rest(data))]
    if attachment:
        L.append(f" - Im Anhang ({attachment}): Abgleich, Besonderheiten bei Zeitstempeln, nicht erreichbare Quellen und alle aussortierten Themen mit Grund.")
    L += ["", "Belegstufen: ✅ Primärquelle · 🟡 Sekundärquelle · 🔶 nur Aggregator · [Paywall] = Paywall/Sperre"]
    return "\n".join(L)


# ------------------------------------------------------------------ Anhang
def make_appendix(data, ctx, meta, out, root):
    """PDF mit allen aussortierten Themen und der Methodik. None, wenn es nicht gelingt – dann steht alles in der Mail."""
    day = dt.datetime.strptime(data["date"], "%d.%m.%Y")
    # nur ASCII im Namen: Brevo kodiert Umlaute in Dateinamen nicht richtig
    name = f"AI-Social-Pulse_Anhang_{day:%Y-%m-%d}{'_Nachtrag' if data.get('edition') == 'nachtrag' else ''}.pdf"
    src, pdf = os.path.join(out, "anhang.html"), os.path.join(out, name)
    open(src, "w", encoding="utf-8").write(appendix_html(data, ctx, meta))
    if os.path.exists(pdf):
        os.remove(pdf)
    blob, problem = b"", ""
    try:
        r = subprocess.run(["node", os.path.join(root, "tools", "browser", "pdf.js"), src, pdf,
                            f"{BRAND}, Anhang zum Briefing vom {data['date']}"], capture_output=True, text=True, timeout=60)
        blob = open(pdf, "rb").read() if r.returncode == 0 and os.path.exists(pdf) else b""
        problem = (r.stderr or "keine Datei erzeugt").strip()[-200:]
    except (OSError, subprocess.TimeoutExpired) as e:
        problem = type(e).__name__
    if not blob.startswith(b"%PDF-"):
        ctx.qa.warn(f"PDF-Anhang nicht erzeugt ({problem}) – Aussortiertes und Methodik stehen vollständig in der Mail")
        return None
    return {"file": name, "sha256": hashlib.sha256(blob).hexdigest(), "bytes": len(blob)}


# ------------------------------------------------------------------ main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("briefing")
    ap.add_argument("--social", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--preview", action="store_true")
    ap.add_argument("--embed-images", action="store_true")
    ap.add_argument("--no-pdf", action="store_true")
    a = ap.parse_args()
    data = json.load(open(a.briefing, encoding="utf-8"))
    social = json.load(open(a.social, encoding="utf-8"))
    ref = dt.datetime.now(UTC)
    qa = QA()
    preview = a.preview or a.embed_images
    qa_check(data, social, ref, qa, preview)
    root = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
    today = os.path.join(os.path.dirname(os.path.abspath(a.briefing)), "fotos")   # von tools/photos.py take
    ctx = Ctx(social, ref, qa, load_images(root, "data" if a.embed_images else "url", today))
    check_photos(data, ctx, qa)
    for key in [c.get("image") for c in data.get("cards", [])] + [data.get("radar_image")]:
        if key and key not in (ctx.images.get("motive") or {}):
            qa.err(f"Bildmotiv „{key}“ steht nicht in config/images.json")

    topics = [t for t in data.get("subject_topics", []) if t]
    edition = data.get("edition", "briefing")
    subject = SUBJECT_PREFIX.get(edition, SUBJECT_PREFIX["briefing"]).format(date=data["date"]) + (": " + ", ".join(topics) if topics else "")
    if not topics:
        qa.warn("subject_topics leer – Betreff ohne Top-Themen")
    if len(subject) > SUBJECT_MAX:
        qa.warn(f"Betreff länger als {SUBJECT_MAX} Zeichen ({len(subject)})")
    fetched = parse_utc(social["fetched_utc"]) if social.get("fetched_utc") else ref
    now, start = parse_utc(data["now_utc"]), parse_utc(data["window_start_utc"])
    sources = [name for key, name in (("hn", "HN-API"), ("reddit", "Reddit-DOM"), ("github", "GitHub"),
                                      ("bluesky", "Bluesky-API"), ("x", "X über fxtwitter")) if social.get(key)]
    ext_note = " – erweitert, damit es an den Redaktionsschluss der letzten Mail anschließt" if is_extended(data, now, start) else ""
    auto_method = [f"Fenster: {fmt_dt(start)} bis {fmt_dt(now)} ({fmt_hours((now - start).total_seconds() / 3600)} h"
                   f"{ext_note}). Alle Zeiten in deutscher Ortszeit.",
                   f"Social-Zahlen ({', '.join(sources) or 'keine Platzhalter'}): Stand {fmt_dt(fetched)}, unmittelbar "
                   f"vor dem Versand aufgefrischt. Stimmungsbilder beruhen auf tatsächlich gelesenen Kommentaren."]
    meta = {
        "subject": subject,
        "preheader": md_text(data.get("preheader") or (data["tldr"][0] if data.get("tldr") else ""), ctx)[:180],
        "social_stand": fmt_dt(fetched),
        "rendered_local": fmt_dt(ref),
        "method_auto": auto_method,
    }
    os.makedirs(a.out, exist_ok=True)
    attachment = make_appendix(data, ctx, meta, a.out, root) if wants_attachment(data) and not a.no_pdf and not qa.errors else None
    html_out = compact_styles(build_html(data, ctx, meta, attachment and attachment["file"]))
    inline = Ctx(social, ref, qa, load_images(root, "cid", today))
    google_out = compact_styles(build_html(data, inline, meta, attachment and attachment["file"]))
    check_images(google_out, inline, qa)
    pictures = [{"cid": m["src"][4:], "path": os.path.abspath(m["path"])} for k in ("fotos", "motive") for m in inline.images[k].values()
                if m.get("src") and f'src="{m["src"]}"' in google_out]
    if len(google_out.encode("utf-8")) > GOOGLE_HTML_MAX:
        qa.warn(f"Mailtext mit {len(google_out.encode('utf-8')) // 1024} KB zu groß für Google (200 KB) – der Versand nimmt dann Brevo, ohne Bilder")
    text_out = build_text(data, ctx, meta, attachment and attachment["file"])
    if re.search(r"display\s*:\s*(flex|grid)", html_out, re.I):
        qa.err("HTML enthält Flexbox/Grid")
    check_images(html_out, ctx, qa)

    open(os.path.join(a.out, "briefing.html"), "w", encoding="utf-8").write(html_out)
    open(os.path.join(a.out, "briefing_google.html"), "w", encoding="utf-8").write(google_out)
    open(os.path.join(a.out, "briefing.txt"), "w", encoding="utf-8").write(text_out)
    result = {
        "subject": subject, "preheader": meta["preheader"], "date": data["date"], "edition": edition, "attachment": attachment,
        "now_utc": data["now_utc"], "window_start_utc": data["window_start_utc"],
        "rendered_utc": ref.isoformat(), "social_fetched_utc": social.get("fetched_utc"),
        "qa_passed": not qa.errors, "preview_only": bool(preview),
        "errors": qa.errors, "warnings": qa.warnings, "quotes_for_review": qa.quotes,
        "html_chars": len(html_out), "text_chars": len(text_out), "inline_images": pictures,
    }
    json.dump(result, open(os.path.join(a.out, "meta.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"Betreff: {subject}")
    print(f"HTML {len(html_out.encode('utf-8')) // 1024} KB, Text {len(text_out.encode('utf-8')) // 1024} KB, {len(pictures)} Bilder eingebettet -> {a.out}")
    if attachment:
        print(f"Anhang: {attachment['file']} ({attachment['bytes'] // 1024} KB)")
    for w in qa.warnings:
        print("WARNUNG:", w)
    for q in qa.quotes:
        print("Zitat prüfen (kein Personenzitat?):", q)
    if qa.errors:
        for e in qa.errors:
            print("QA-FEHLER:", e)
        sys.exit(2)
    print("QA bestanden" + (" (Vorschau – Versand gesperrt)" if preview else ""))


if __name__ == "__main__":
    main()
