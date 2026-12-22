#!/usr/bin/env python3
"""Versand-Historie aus dem Archiv des Google-Skripts und von Brevo (getestet 01.11., 02.11. und 22.12.2026).

Beide Quellen werden zusammengeführt, denn die Mails der letzten Tage können über verschiedene Wege gegangen
sein. Antwortet eine nicht, zählt die andere; "hinweise" nennt den Ausfall.

  python3 -I tools/mail_history.py window [--now <unix>] [--full]
      JSON mit Ausgabeart, Fensterstart und -ende (UTC), Fensterlänge und den Mails, auf die
      sich das Fenster stützt. now_utc, window_start_utc, extended (als window_extended),
      edition und base_sent_utc direkt ins Briefing-JSON übernehmen.
      Ging heute schon eine Mail hinaus, ist edition "nachtrag": Das Fenster beginnt dann bei
      ihrem Redaktionsschluss, und die neue Mail bringt nur, was seither dazukam. --full
      erzwingt trotzdem ein volles Briefing (nur auf ausdrücklichen Wunsch).
  python3 -I tools/mail_history.py content <uuid> --out out/prev_briefing.html
      Speichert den Inhalt einer versendeten Mail (Brevo: HTML, Google-Archiv: Text).
  python3 -I tools/mail_history.py recent [--days 7] --out-dir out/hist
      Lädt alle Ausgaben (Briefing und Nachträge) von heute und den letzten N Tagen. Je Tag
      eine Textdatei <JJJJ-MM-TT>.txt mit allen Ausgaben; gibt einen Index aus.

Regel: Fensterstart = früherer Zeitpunkt aus (JETZT − 24 h) und dem Redaktionsschluss der
letzten Mail eines früheren Tages, aber nie weiter zurück als JETZT − 72 h. Der
Redaktionsschluss ist das Fensterende im Kopf jener Mail, nicht ihre Versandzeit: Was während
der Recherche erschien, fiele sonst zwischen zwei Briefings durch. Ist er nicht lesbar, gilt
die Versandzeit (cutoff_source "versandzeit"). Fensterende = JETZT. Erweitert ist das Fenster,
wenn es mehr als 24 h + 6 min umfasst (dieselbe Regel wie in render_briefing.py).
Env: GOOGLE_MAIL_URL und GOOGLE_MAIL_KEY und/oder BREVO_API_KEY, dazu BRIEFING_TO (Fallback:
config/defaults.json). Schlüssel werden nie ausgegeben oder gespeichert.
"""
import argparse
import datetime as dt
import html as htmllib
import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from zoneinfo import ZoneInfo

UTC = dt.timezone.utc
BERLIN = ZoneInfo("Europe/Berlin")
CTX = ssl.create_default_context(cafile="/root/.ccr/ca-bundle.crt")
ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
SUBJ = re.compile(r"^AI Social Pulse – (Dein KI-Briefing für den|Nachtrag zum KI-Briefing vom) (\d{2})\.(\d{2})\.(\d{4})")
# Kopfzeile der Mail, geschrieben von render_briefing.py: „Fenster 21.12., 12:03 MEZ – 22.12., 12:03 MEZ“
WINDOW_LINE = re.compile(r"Fenster \d{2}\.\d{2}\., \d{2}:\d{2} MES?Z – (\d{2})\.(\d{2})\., (\d{2}):(\d{2}) (MESZ|MEZ)")
EXTENDED_AFTER = dt.timedelta(hours=24, minutes=6)
BLOCK = {"p", "div", "tr", "li", "h1", "h2", "h3", "h4", "td", "br", "table"}


class _Text(HTMLParser):
    """HTML -> Text mit Zeilenumbrüchen an Blockelementen (ohne Regex-Tag-Stripping)."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        elif tag in BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self.skip:
            self.skip -= 1
        elif tag in BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def html_to_text(s):
    p = _Text()
    p.feed(s or "")
    lines = (" ".join(htmllib.unescape(l).split()) for l in "".join(p.parts).splitlines())
    return "\n".join(l for l in lines if l)


def entry(subject, sent, uuid, source, cutoff=None):
    """Einheitlicher Eintrag, None bei fremden Betreffs."""
    m = SUBJ.match(subject or "")
    if not m:
        return None
    return {"subject_date": dt.date(int(m.group(4)), int(m.group(3)), int(m.group(2))), "edition": "nachtrag" if m.group(1).startswith("Nachtrag") else "briefing",
            "sent_utc": dt.datetime.fromisoformat(sent.replace("Z", "+00:00")).astimezone(UTC), "uuid": uuid, "subject": subject, "source": source,
            "cutoff_utc": dt.datetime.fromisoformat(cutoff.replace("Z", "+00:00")).astimezone(UTC) if cutoff else None}


def list_briefings(key, to):
    """Alle bekannten Ausgaben aus beiden Quellen und Hinweise auf Ausfälle."""
    out, notes = [], []
    if google_ready():
        r = google("liste")
        if r.get("ok"):
            out += [entry(m["betreff"], m["gesendet_utc"], m["kennung"], "google", m.get("redaktionsschluss_utc")) for m in r["mails"]]
        else:
            notes.append(f"Google-Archiv nicht abrufbar: {r.get('fehler')}")
    if key:
        st, d = api("/smtp/emails?" + urllib.parse.urlencode({"email": to, "limit": 50, "sort": "desc"}), key)
        if st == 200:
            out += [entry(e.get("subject"), e["date"], e.get("uuid"), "brevo") for e in d.get("transactionalEmails", [])]
        else:
            notes.append(f"Brevo-Historie nicht abrufbar: HTTP {st} {d.get('error', '')}")
    return [e for e in out if e], notes


def google_ready():
    return bool(os.environ.get("GOOGLE_MAIL_URL", "").strip() and os.environ.get("GOOGLE_MAIL_KEY", "").strip())


def google(action, data=None):
    """Lesender Aufruf des Apps Scripts (google/Code.gs); bei Fehlern {"ok": False, "fehler": …}."""
    body = json.dumps({"schluessel": os.environ["GOOGLE_MAIL_KEY"].strip(), "aktion": action, **(data or {})}).encode("utf-8")
    req = urllib.request.Request(os.environ["GOOGLE_MAIL_URL"].strip(), data=body, headers={
        "Content-Type": "application/json", "User-Agent": "AISocialPulseBriefing/1.0"})
    try:
        with urllib.request.urlopen(req, context=CTX, timeout=90) as r:   # folgt der Weiterleitung zur Antwort
            answer = json.loads(r.read())
            return answer if isinstance(answer, dict) else {"ok": False, "fehler": "Antwort unerwartet"}
    except json.JSONDecodeError:
        return {"ok": False, "fehler": "Antwort ist kein JSON (Zugriff der Web-App auf „Jeder“ gestellt?)"}
    except (OSError, ValueError) as e:
        return {"ok": False, "fehler": f"{type(e).__name__}: {e}"[:150]}


def fetch(e, key):
    """Inhalt einer Ausgabe: HTML von Brevo, Text aus dem Google-Archiv, None bei Fehlern."""
    if e["source"] == "google":
        return (google("texte", {"kennungen": [e["uuid"]]}).get("texte") or {}).get(e["uuid"])
    return mail_body(e["uuid"], key)


def defaults():
    with open(os.path.join(ROOT, "config", "defaults.json"), encoding="utf-8") as fh:
        return json.load(fh)


def api(path, key):
    req = urllib.request.Request("https://api.brevo.com/v3" + path, headers={
        "api-key": key, "Accept": "application/json", "User-Agent": "AISocialPulseBriefing/1.0"})
    try:
        with urllib.request.urlopen(req, context=CTX, timeout=60) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, {"error": e.read().decode("utf-8", "replace")[:300]}


def cutoff_from_body(body, sent):
    """Redaktionsschluss (Fensterende) aus dem Kopf einer versendeten Mail, sonst None."""
    m = WINDOW_LINE.search(html_to_text(body))
    if not m:
        return None
    day, month, hour, minute = (int(x) for x in m.groups()[:4])
    zone = dt.timezone(dt.timedelta(hours=2 if m.group(5) == "MESZ" else 1))
    year = sent.year - 1 if month == 12 and sent.month == 1 else sent.year
    try:
        cut = dt.datetime(year, month, day, hour, minute, tzinfo=zone).astimezone(UTC)
    except ValueError:
        return None
    # Plausibel ist nur ein Redaktionsschluss kurz vor dem Versand
    return cut if dt.timedelta(minutes=-2) <= sent - cut <= dt.timedelta(hours=12) else None


def plan_window(now, briefings, fetch_body, full=False):
    """Ausgabeart und Zeitfenster bestimmen. fetch_body(eintrag) liefert den Inhalt einer Mail oder None."""
    today = now.astimezone(BERLIN).date()
    last = lambda items: max(items, key=lambda b: b["sent_utc"], default=None)
    same_day = sorted((b for b in briefings if b["subject_date"] == today and b["sent_utc"] <= now), key=lambda b: b["sent_utc"])
    follow_up = bool(same_day) and not full
    base = last(same_day) if follow_up else last(b for b in briefings if b["subject_date"] < today)
    start, cut, source = now - dt.timedelta(hours=24), None, None
    if base:
        cut, source = base.get("cutoff_utc"), "archiv"   # das Google-Archiv kennt den Redaktionsschluss genau
        if not cut:
            cut, source = cutoff_from_body(fetch_body(base) or "", base["sent_utc"]), "mail"
        if not cut:
            cut, source = base["sent_utc"], "versandzeit"
        start = max(cut if follow_up else min(start, cut), now - dt.timedelta(hours=72))
    ser = lambda b: {"edition": b.get("edition", "briefing"), "sent_utc": b["sent_utc"].isoformat(), "subject": b["subject"], "uuid": b["uuid"], "source": b.get("source", "brevo")}
    out = {
        "edition": "nachtrag" if follow_up else "briefing",
        "base_briefing": {**ser(base), "cutoff_utc": cut.isoformat(), "cutoff_source": source} if base else None,
        "same_day_briefings": [ser(b) for b in same_day],
        "window_start_utc": start.isoformat(),
        "window_start_unix": int(start.timestamp()),
        "window_end_utc": now.isoformat(),  # Fensterende = JETZT (Redaktionsschluss)
        "window_hours": round((now - start).total_seconds() / 3600, 2),
        "extended": not follow_up and (now - start) > EXTENDED_AFTER,  # -> window_extended im Briefing-JSON
    }
    if follow_up:
        out["base_sent_utc"] = base["sent_utc"].isoformat()
        out["hinweis"] = (f"Heute ging um {base['sent_utc'].astimezone(BERLIN):%H:%M} Uhr schon eine Mail hinaus. Diesen Lauf als Nachtrag bauen "
                          "(edition und base_sent_utc übernehmen): nur Meldungen aus diesem Fenster, die dort noch nicht standen. Passiert nichts "
                          "das Frische-Gate, keine Mail senden und das im Abschlussbericht sagen.")
    return out


def cmd_window(a, key, to):
    now = dt.datetime.fromtimestamp(a.now or time.time(), UTC)
    out = {"now_utc": now.isoformat(), "today_berlin": now.astimezone(BERLIN).date().isoformat()}
    briefings, notes = list_briefings(key, to)
    if notes:
        out["hinweise"] = notes + ([] if briefings else ["Keine Historie: 24-h-Fenster, kein Abgleich – im Methodik-Block vermerken"])
    out.update(plan_window(now, briefings, lambda e: fetch(e, key), a.full))
    print(json.dumps(out, ensure_ascii=False, indent=1))


def mail_body(uuid, key):
    st, d = api("/smtp/emails/" + urllib.parse.quote(uuid, safe=""), key)
    return d.get("body") or "" if st == 200 else None


def cmd_content(a, key):
    source = "google" if re.fullmatch(r"[0-9a-f]{32}", a.uuid) else "brevo"
    body = fetch({"source": source, "uuid": a.uuid}, key)
    if body is None:
        sys.exit("Inhalt nicht abrufbar")
    with open(a.out, "w", encoding="utf-8") as fh:
        fh.write(body)
    print(json.dumps({"source": source, "chars": len(body), "saved": a.out}, ensure_ascii=False))


def cmd_recent(a, key, to):
    today = dt.datetime.now(UTC).astimezone(BERLIN).date()
    briefings, notes = list_briefings(key, to)
    if notes and not briefings:
        sys.exit("; ".join(notes))
    days = {}
    for b in sorted(briefings, key=lambda b: b["sent_utc"]):   # alle Ausgaben, damit ein Nachtrag das Briefing nicht verdeckt
        if today - dt.timedelta(days=a.days) <= b["subject_date"] <= today:
            days.setdefault(b["subject_date"], []).append(b)
    os.makedirs(a.out_dir, exist_ok=True)
    index = []
    for day in sorted(days, reverse=True):
        base, texts = os.path.join(a.out_dir, day.isoformat()), []
        for b in days[day]:
            item = {"date": day.isoformat(), "edition": b["edition"], "sent_utc": b["sent_utc"].isoformat(), "subject": b["subject"], "uuid": b["uuid"], "source": b["source"]}
            body = fetch(b, key)
            if body is None:
                index.append({**item, "error": "Inhalt nicht abrufbar"})
                continue
            text = body if b["source"] == "google" else html_to_text(body)
            texts.append(f"##### {b['sent_utc'].astimezone(BERLIN):%d.%m.%Y, %H:%M} Uhr: {b['subject']}\n{text}")
            index.append({**item, "same_day": day == today, "text": base + ".txt", "chars": len(text)})
        if texts:
            open(base + ".txt", "w", encoding="utf-8").write("\n\n".join(texts))
    for note in notes:
        index.append({"hinweis": note})
    print(json.dumps(index, ensure_ascii=False, indent=1))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("window")
    w.add_argument("--now", type=int)
    w.add_argument("--full", action="store_true", help="volles Briefing, auch wenn heute schon eine Mail ging")
    c = sub.add_parser("content")
    c.add_argument("uuid")
    c.add_argument("--out", required=True)
    r = sub.add_parser("recent")
    r.add_argument("--days", type=int, default=7)
    r.add_argument("--out-dir", required=True)
    a = ap.parse_args()
    key = os.environ.get("BREVO_API_KEY", "").strip()
    if not key and not google_ready():
        sys.exit("Weder GOOGLE_MAIL_URL/GOOGLE_MAIL_KEY noch BREVO_API_KEY sind gesetzt")
    to = os.environ.get("BRIEFING_TO", "").strip() or defaults()["fallback"]["BRIEFING_TO"]
    if a.cmd == "window":
        cmd_window(a, key, to)
    elif a.cmd == "recent":
        cmd_recent(a, key, to)
    else:
        cmd_content(a, key)


if __name__ == "__main__":
    main()
