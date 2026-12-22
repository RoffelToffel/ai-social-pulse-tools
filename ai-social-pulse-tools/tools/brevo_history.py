#!/usr/bin/env python3
"""Versand-Historie über die Brevo-API (getestet 01.11., 02.11. und 22.12.2026).

  python3 -I tools/brevo_history.py window [--now <unix>] [--full]
      JSON mit Ausgabeart, Fensterstart und -ende (UTC), Fensterlänge und den Mails, auf die
      sich das Fenster stützt. now_utc, window_start_utc, extended (als window_extended),
      edition und base_sent_utc direkt ins Briefing-JSON übernehmen.
      Ging heute schon eine Mail hinaus, ist edition "nachtrag": Das Fenster beginnt dann bei
      ihrem Redaktionsschluss, und die neue Mail bringt nur, was seither dazukam. --full
      erzwingt trotzdem ein volles Briefing (nur auf ausdrücklichen Wunsch).
  python3 -I tools/brevo_history.py content <uuid> --out out/prev_briefing.html
      Speichert den HTML-Body eines versendeten Briefings (für den Abgleich).
  python3 -I tools/brevo_history.py recent [--days 7] --out-dir out/hist
      Lädt alle Ausgaben (Briefing und Nachträge) von heute und den letzten N Tagen. Je Tag
      eine Textdatei <JJJJ-MM-TT>.txt mit allen Ausgaben, dazu das HTML je Ausgabe
      (<JJJJ-MM-TT>.html, _2.html …); gibt einen Index aus.

Regel: Fensterstart = früherer Zeitpunkt aus (JETZT − 24 h) und dem Redaktionsschluss der
letzten Mail eines früheren Tages, aber nie weiter zurück als JETZT − 72 h. Der
Redaktionsschluss ist das Fensterende im Kopf jener Mail, nicht ihre Versandzeit: Was während
der Recherche erschien, fiele sonst zwischen zwei Briefings durch. Ist er nicht lesbar, gilt
die Versandzeit (cutoff_source "versandzeit"). Fensterende = JETZT. Erweitert ist das Fenster,
wenn es mehr als 24 h + 6 min umfasst (dieselbe Regel wie in render_briefing.py).
Env: BREVO_API_KEY (Pflicht), BRIEFING_TO (Fallback: config/defaults.json).
Der API-Key wird nie ausgegeben oder gespeichert.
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


def list_briefings(key, to):
    st, d = api("/smtp/emails?" + urllib.parse.urlencode({"email": to, "limit": 50, "sort": "desc"}), key)
    out = []
    if st == 200:
        for e in d.get("transactionalEmails", []):
            m = SUBJ.match(e.get("subject") or "")
            if m:
                out.append({"subject_date": dt.date(int(m.group(4)), int(m.group(3)), int(m.group(2))),
                            "edition": "nachtrag" if m.group(1).startswith("Nachtrag") else "briefing",
                            "sent_utc": dt.datetime.fromisoformat(e["date"]).astimezone(UTC),
                            "uuid": e.get("uuid"), "subject": e.get("subject")})
    return st, d, out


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
    """Ausgabeart und Zeitfenster bestimmen. fetch_body(uuid) liefert das HTML einer Mail oder None."""
    today = now.astimezone(BERLIN).date()
    last = lambda items: max(items, key=lambda b: b["sent_utc"], default=None)
    same_day = sorted((b for b in briefings if b["subject_date"] == today and b["sent_utc"] <= now), key=lambda b: b["sent_utc"])
    follow_up = bool(same_day) and not full
    base = last(same_day) if follow_up else last(b for b in briefings if b["subject_date"] < today)
    start, cut, source = now - dt.timedelta(hours=24), None, None
    if base:
        cut = cutoff_from_body(fetch_body(base["uuid"]) or "", base["sent_utc"])
        cut, source = (cut, "mail") if cut else (base["sent_utc"], "versandzeit")
        start = max(cut if follow_up else min(start, cut), now - dt.timedelta(hours=72))
    ser = lambda b: {"edition": b.get("edition", "briefing"), "sent_utc": b["sent_utc"].isoformat(), "subject": b["subject"], "uuid": b["uuid"]}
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
    out = {"now_utc": now.isoformat(), "today_berlin": now.astimezone(BERLIN).date().isoformat(), "source": "brevo"}
    st, d, briefings = list_briefings(key, to)
    if st != 200:
        out.update(source="fallback-24h", error=f"HTTP {st}: {d.get('error', '')}")
    out.update(plan_window(now, briefings, lambda uuid: mail_body(uuid, key), a.full))
    print(json.dumps(out, ensure_ascii=False, indent=1))


def mail_body(uuid, key):
    st, d = api("/smtp/emails/" + urllib.parse.quote(uuid, safe=""), key)
    return d.get("body") or "" if st == 200 else None


def cmd_content(a, key):
    st, d = api("/smtp/emails/" + urllib.parse.quote(a.uuid, safe=""), key)
    if st != 200:
        sys.exit(f"HTTP {st}: {d.get('error', '')}")
    with open(a.out, "w", encoding="utf-8") as fh:
        fh.write(d.get("body") or "")
    print(json.dumps({"subject": d.get("subject"), "date": d.get("date"), "body_chars": len(d.get("body") or ""),
                      "events": [e.get("name") for e in d.get("events", [])], "saved": a.out},
                     ensure_ascii=False, indent=1))


def cmd_recent(a, key, to):
    today = dt.datetime.now(UTC).astimezone(BERLIN).date()
    st, d, briefings = list_briefings(key, to)
    if st != 200:
        sys.exit(f"HTTP {st}: {d.get('error', '')}")
    days = {}
    for b in sorted(briefings, key=lambda b: b["sent_utc"]):   # alle Ausgaben, damit ein Nachtrag das Briefing nicht verdeckt
        if today - dt.timedelta(days=a.days) <= b["subject_date"] <= today:
            days.setdefault(b["subject_date"], []).append(b)
    os.makedirs(a.out_dir, exist_ok=True)
    index = []
    for day in sorted(days, reverse=True):
        base, texts = os.path.join(a.out_dir, day.isoformat()), []
        for n, b in enumerate(days[day], 1):
            entry = {"date": day.isoformat(), "edition": b["edition"], "sent_utc": b["sent_utc"].isoformat(), "subject": b["subject"], "uuid": b["uuid"]}
            body = mail_body(b["uuid"], key)
            if body is None:
                index.append({**entry, "error": "Inhalt nicht abrufbar"})
                continue
            open(f"{base}{'' if n == 1 else f'_{n}'}.html", "w", encoding="utf-8").write(body)
            text = html_to_text(body)
            texts.append(f"##### {b['sent_utc'].astimezone(BERLIN):%d.%m.%Y, %H:%M} Uhr: {b['subject']}\n{text}")
            index.append({**entry, "same_day": day == today, "text": base + ".txt", "chars": len(text)})
        if texts:
            open(base + ".txt", "w", encoding="utf-8").write("\n\n".join(texts))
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
    if not key:
        sys.exit("BREVO_API_KEY fehlt")
    to = os.environ.get("BRIEFING_TO", "").strip() or defaults()["fallback"]["BRIEFING_TO"]
    if a.cmd == "window":
        cmd_window(a, key, to)
    elif a.cmd == "recent":
        cmd_recent(a, key, to)
    else:
        cmd_content(a, key)


if __name__ == "__main__":
    main()
