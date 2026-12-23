#!/usr/bin/env python3
"""Versand des Briefings: zuerst über Google (eigenes Gmail-Konto), Brevo als Reserve. Nie SMTP.

  python3 -I tools/send_mail.py --out out/ [--dry-run] [--wait 8] [--allow-second] [--way google|brevo]
  python3 -I tools/send_mail.py --out out/ --test        Testmail: anderer Betreff, zählt nicht als Briefing
  python3 -I tools/send_mail.py --check "<Kennung oder Message-Id>" [--wait 25] [--out out/]

Liest die Dateien von render_briefing.py und sendet NUR, wenn meta.json "qa_passed": true enthält und
kein "preview_only" gesetzt ist (Ausnahme: --test).

Google: Ein eigenes Apps Script (google/Code.gs) nimmt die Mail per HTTPS entgegen und schickt sie mit
eingebetteten Bildern an die dort fest eingetragene Adresse. Env: GOOGLE_MAIL_URL, GOOGLE_MAIL_KEY.
Fehlt eine davon, läuft alles über Brevo. Eine Zustellbestätigung gibt es bei Google nicht.
Brevo: Env BREVO_API_KEY (muss mit "xkeysib-" beginnen), BRIEFING_FROM, BRIEFING_FROM_NAME. Ohne
eingebettete Bilder, dafür mit Zustellprüfung über die Events-API (bis zu --wait Minuten).
Empfänger: BRIEFING_TO (Fallbacks in config/defaults.json; Nutzung im Abschlussbericht melden).
Schlüssel werden nie ausgegeben oder gespeichert.

NIE DOPPELT SENDEN: Brevo springt nur ein, wenn feststeht, dass Google die Mail nicht gesendet hat. Jede
Mail trägt eine Kennung, mit der das Skript Wiederholungen erkennt. Bleibt offen, ob die Mail hinausging,
endet das Programm mit Code 4 und "UNKLAR" – dann nicht erneut senden, sondern berichten.
Anhang: Nennt meta.json ein PDF, wird es mitgeschickt; fehlt es oder passt die Prüfsumme nicht, bricht der
Versand ab, denn die Mail verweist darauf.
Eine Mail pro Tag: Ging heute schon ein Briefing hinaus, wird nur noch ein Nachtrag (edition "nachtrag")
gesendet. --allow-second hebt das auf und ist nur für einen ausdrücklichen Wunsch des Nutzers gedacht.
Derselbe Betreff geht am selben Tag nie zweimal.
Exit-Codes: 0 gesendet, 1 Fehler, 3 noch keine Zustellbestätigung (--check), 4 unklar.
Ergebnis in out/send_result.json bzw. out/check_result.json.
"""
import argparse
import base64
import hashlib
import io
import json
import os
import re
import socket
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
CTX = ssl.create_default_context(cafile="/root/.ccr/ca-bundle.crt")
API = "https://api.brevo.com/v3"
MAX_ATTACHMENT = 5 * 1024 * 1024
GOOGLE_URL = re.compile(r"^https://script\.google\.com/(?:a/macros/[\w.-]+|macros)/s/[\w-]+/exec$")
GOOGLE_HTML_MAX = 200 * 1024
SUBJECT = r"^AI Social Pulse – (?:Dein KI-Briefing für den|Nachtrag zum KI-Briefing vom) "
FINAL_BAD = ("hardBounces", "softBounces", "blocked", "invalid", "error")


# ------------------------------------------------------------------ Google
def google_problem():
    """Warum Google gerade nicht nutzbar ist – oder None."""
    url, key = (os.environ.get(k, "").strip() for k in ("GOOGLE_MAIL_URL", "GOOGLE_MAIL_KEY"))
    if not url and not key:
        return "nicht eingerichtet (GOOGLE_MAIL_URL und GOOGLE_MAIL_KEY fehlen)"
    if not url or not key:
        return "unvollständig eingerichtet (GOOGLE_MAIL_URL oder GOOGLE_MAIL_KEY fehlt)"
    return None if GOOGLE_URL.match(url) else "GOOGLE_MAIL_URL ist keine Web-App-Adresse (muss auf /exec enden)"


class _KeepRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def google_request(action, data=None):
    """Ruft das Apps Script auf. Ergebnis: ("ok", Antwort), ("closed", Grund) oder ("unknown", Grund).

    "closed" heißt: Die Anfrage hat das Skript sicher nicht erreicht. Google führt das Skript beim POST aus und
    liefert die Antwort erst über eine zweite Adresse. Scheitert dieser zweite Abruf, lief das Skript trotzdem –
    deshalb werden beide Schritte getrennt und alles nach dem ersten ist "unknown"."""
    body = json.dumps({"schluessel": os.environ["GOOGLE_MAIL_KEY"].strip(), "aktion": action, **(data or {})}).encode("utf-8")
    req = urllib.request.Request(os.environ["GOOGLE_MAIL_URL"].strip(), data=body, method="POST", headers={
        "Content-Type": "application/json", "User-Agent": "AISocialPulseBriefing/1.0"})
    timeout = 120 if action == "senden" else 45
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=CTX), _KeepRedirect)
    try:
        with opener.open(req, timeout=timeout) as r:
            text = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        target = e.headers.get("Location", "") if e.code in (301, 302, 303, 307) else ""
        if urllib.parse.urlsplit(target).hostname == "accounts.google.com":
            return "closed", "Die Web-App verlangt eine Anmeldung (Zugriff muss auf „Jeder“ stehen)"
        if not target:
            return ("closed" if e.code in (401, 403, 404, 407) else "unknown"), f"HTTP {e.code}"
        try:
            with urllib.request.urlopen(target, context=CTX, timeout=60) as r:
                text = r.read().decode("utf-8", "replace")
        except (OSError, ValueError) as err:
            return "unknown", f"Antwort nicht abrufbar ({type(err).__name__})"
    except urllib.error.URLError as e:
        early = isinstance(e.reason, (ConnectionRefusedError, socket.gaierror, ssl.SSLCertVerificationError)) or "Tunnel connection failed" in str(e.reason)
        return ("closed" if early else "unknown"), str(e.reason)[:150]
    except OSError as e:
        return ("closed" if "Tunnel connection failed" in str(e) else "unknown"), f"{type(e).__name__}: {e}"[:150]
    try:
        answer = json.loads(text)
    except json.JSONDecodeError:
        return "unknown", "Antwort ist kein JSON"
    return ("ok", answer) if isinstance(answer, dict) else ("unknown", "Antwort unerwartet")


def send_google(message, call, sleep=None):
    """Sendet über Google. state: "sent", "not_sent" (sicher nicht gesendet) oder "unclear" (nicht erneut senden).

    Ein neuer Versuch mit derselben Kennung ist gefahrlos, das Skript erkennt Wiederholungen. Blieb ein Versuch
    ohne klare Antwort, wird die Kennung vor dem Wechsel zu Brevo im Skript gesperrt: Danach kann auch eine
    verspätet ankommende Anfrage die Mail nicht mehr auslösen."""
    pause = sleep or time.sleep
    doubtful, reason = False, ""
    for attempt in (1, 2):
        how, r = call("senden", message)
        reason = r.get("fehler", "") if how == "ok" else r
        print(f"Google, Versuch {attempt}: {'angenommen' if how == 'ok' and r.get('ok') else reason}")
        if how == "ok" and r.get("ok"):
            return {"state": "sent", "sent_utc": r.get("gesendet_utc"), "left_today": r.get("rest_heute")}
        if how == "closed" or (how == "ok" and r.get("gesendet") is False):
            break   # Zugang fehlt oder das Skript lehnt ab: Wiederholen hilft nicht
        doubtful = True
        pause(15)
    if not doubtful:
        return {"state": "not_sent", "reason": reason}
    for _ in range(3):
        how, r = call("sperren", {"kennung": message["kennung"], "betreff": message["betreff"]})
        if how == "ok" and r.get("ok"):
            return {"state": "sent", "sent_utc": r.get("gesendet_utc"), "left_today": None} if r.get("gesendet") else {"state": "not_sent", "reason": reason}
        if how == "ok" and r.get("unklar"):
            break
        pause(15)
    return {"state": "unclear", "reason": reason}


def picture(entry, jpeg):
    """Ein Bild für das Apps Script. Fassung 1 des Skripts kennzeichnet alles als PNG; Fotos (JPEG) werden dafür
    in ein echtes PNG mit begrenzter Farbpalette umgewandelt, denn ein falscher Typ könnte in Mailfiltern hängen bleiben."""
    blob = open(entry["path"], "rb").read()
    if blob.startswith(b"\xff\xd8") and not jpeg:
        try:
            from PIL import Image   # nur für diese Ausweichlösung nötig
            out = io.BytesIO()
            Image.open(io.BytesIO(blob)).convert("RGB").resize((632, 300), Image.Resampling.LANCZOS).quantize(160, kmeans=1).save(out, "PNG", optimize=True)
            blob = out.getvalue()
        except ImportError:   # lieber ein falsch gekennzeichnetes Foto als gar keine Mail
            print("Hinweis: Pillow fehlt, Fotos gehen als JPEG an das alte Google-Skript")
    kind = "jpeg" if blob.startswith(b"\xff\xd8") else "png"
    return {"cid": entry["cid"], "name": f"{entry['cid']}.{'jpg' if kind == 'jpeg' else 'png'}", "typ": f"image/{kind}", "daten": base64.b64encode(blob).decode()}


def google_message(meta, folder, to, subject, attachment, test=False, jpeg=False):
    read = lambda n: open(os.path.join(folder, n), encoding="utf-8").read()
    stamp = str(time.time()) if test else ""
    images = [picture(e, jpeg) for e in meta.get("inline_images", [])]
    return {
        "kennung": hashlib.sha256(f"{subject}|{meta['now_utc']}|{stamp}".encode("utf-8")).hexdigest()[:32], "empfaenger": to, "betreff": subject,
        "html": read("briefing_google.html"), "text": read("briefing.txt"), "ausgabe": meta.get("edition", "briefing"),
        "redaktionsschluss_utc": meta["now_utc"], "bilder": images, "test": test,
        "anhaenge": [{"name": attachment["name"], "daten": attachment["content"]}] if attachment else [],
    }


# ------------------------------------------------------------------ Brevo
def make_call(key):
    def call(method, path, data=None):
        req = urllib.request.Request(API + path, data=data, method=method, headers={
            "api-key": key, "Content-Type": "application/json", "Accept": "application/json",
            "User-Agent": "AISocialPulseBriefing/1.0"})
        try:
            with urllib.request.urlopen(req, context=CTX, timeout=60) as r:
                return r.status, r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", "replace")
        except Exception as e:  # Netzwerkfehler nicht als Absturz behandeln
            return None, f"{type(e).__name__}: {e}"
    return call


def credits(call):
    """Restkontingent laut /account (z.B. Free-Plan: 300 pro Tag). None, wenn nicht abrufbar."""
    st, body = call("GET", "/account")
    if st != 200:
        return None
    try:
        return [{k: p.get(k) for k in ("type", "credits", "creditsType")} for p in json.loads(body).get("plan", [])]
    except json.JSONDecodeError:
        return None


def mails_of(brevo, google, to, date):
    """Briefings und Nachträge zu diesem Datum aus beiden Historien, dazu die Quellen, die nicht antworteten."""
    pattern, found, silent = re.compile(SUBJECT + re.escape(date)), [], []
    if google:
        how, r = google("liste")
        if how == "ok" and r.get("ok"):
            found += [(m["gesendet_utc"], m["betreff"]) for m in r["mails"]]
        else:
            silent.append("Google")
    if brevo:
        st, body = brevo("GET", "/smtp/emails?" + urllib.parse.urlencode({"email": to, "limit": 50, "sort": "desc"}))
        if st == 200:
            found += [(e.get("date", ""), e.get("subject") or "") for e in json.loads(body).get("transactionalEmails", [])]
        else:
            silent.append("Brevo")
    return [x for x in found if pattern.match(x[1])], silent


def second_mail_problem(sent, subject, edition, allow_second=False):
    """Warum diese Mail heute nicht (noch einmal) hinausgehen darf – oder None."""
    if any(s == subject for _, s in sent):
        return "Eine Mail mit genau diesem Betreff ging heute schon hinaus. NICHT erneut senden."
    if sent and edition != "nachtrag" and not allow_second:
        return ("Heute ging schon ein Briefing hinaus. Diesen Lauf als Nachtrag bauen (mail_history.py window liefert edition, "
                "base_sent_utc und Fenster) oder keine Mail senden, wenn es nichts Neues gibt.")
    return None


def load_attachment(folder, info):
    """Anhang für die Brevo-API aus meta.json; beendet das Programm, wenn Datei und Prüfsumme nicht passen."""
    if not info:
        return None
    path = os.path.join(folder, os.path.basename(info["file"]))
    blob = open(path, "rb").read() if os.path.exists(path) else b""
    if hashlib.sha256(blob).hexdigest() != info["sha256"] or not blob.startswith(b"%PDF-"):
        sys.exit(f"ABBRUCH: Anhang {info['file']} fehlt oder passt nicht zum gerenderten Briefing – render_briefing.py erneut ausführen.")
    if len(blob) > MAX_ATTACHMENT:
        sys.exit(f"ABBRUCH: Anhang {info['file']} ist größer als 5 MB.")
    return {"name": info["file"], "content": base64.b64encode(blob).decode()}


def wait_for_delivery(call, message_id, minutes, result_path, result):
    """Pollt die Events-API, bis 'delivered' oder ein Fehler-Event kommt oder die Zeit abläuft."""
    q = urllib.parse.quote(message_id, safe="")
    deadline = time.time() + minutes * 60
    start, i = time.time(), 0
    while True:
        st, ev = call("GET", f"/smtp/statistics/events?limit=20&messageId={q}")
        try:
            events = json.loads(ev).get("events", []) if st == 200 else []
        except json.JSONDecodeError:
            events = []
        names = [e.get("event") for e in events]
        i += 1
        print(f"Event-Check {i} (+{(time.time() - start) / 60:.1f} min): HTTP {st}, Events {names}")
        result.update(events=events, delivered="delivered" in names, checks=i,
                      last_check_utc=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
        if result_path:
            json.dump(result, open(result_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        if result["delivered"] or any(n in FINAL_BAD for n in names) or time.time() >= deadline:
            break
        time.sleep(10 if time.time() - start < 120 else 60)
    if result["delivered"]:
        print("== Zustellung: DELIVERED")
    else:
        print("== Zustellung: noch kein 'delivered'-Event. NICHT erneut senden – später mit "
              f"--check \"{message_id}\" weiterprüfen (die Events-API kann deutlich hinterherhängen).")
    for e in result["events"]:
        print("   ", {k: e.get(k) for k in ("event", "date", "email", "reason")})
    return result


def save(folder, name, result):
    if folder:
        json.dump(result, open(os.path.join(folder, name), "w", encoding="utf-8"), ensure_ascii=False, indent=1)


def send_brevo(call, cfg, subject, folder, attachment, minutes, fallbacks):
    read = lambda n: open(os.path.join(folder, n), encoding="utf-8").read()
    plans = credits(call)
    print(f"Brevo-Kontingent: {plans if plans is not None else 'nicht abrufbar'}")
    if plans and any(p.get("creditsType") == "sendLimit" and p.get("credits") == 0 for p in plans):
        sys.exit("ABBRUCH: Tageskontingent von Brevo erschöpft – nicht senden, im Abschlussbericht melden.")
    message = {
        "sender": {"email": cfg["BRIEFING_FROM"], "name": cfg["BRIEFING_FROM_NAME"]}, "to": [{"email": cfg["BRIEFING_TO"]}],
        "subject": subject, "htmlContent": read("briefing.html"), "textContent": read("briefing.txt"),
    }
    if attachment:
        message["attachment"] = [attachment]
    payload = json.dumps(message).encode("utf-8")
    status, body, message_id = None, "", None
    for attempt in range(1, 5):
        status, body = call("POST", "/smtp/email", payload)
        print(f"Brevo, Versuch {attempt}: HTTP {status} {body[:300]}")
        if status == 201:
            message_id = json.loads(body).get("messageId")
            break
        transient = status == 429 or (status is not None and status >= 500) or (
            status == 401 and ("ip" in body.lower() or "unrecognised" in body.lower()))
        if not transient or attempt == 4:
            print(f"DAUERHAFTER FEHLER: HTTP {status}: {body}")
            sys.exit(1)
        time.sleep(15)
    print(f"== Akzeptiert von Brevo: HTTP {status}, Message-Id {message_id}")
    result = {"way": "brevo", "status": status, "messageId": message_id, "subject": subject,
              "to": cfg["BRIEFING_TO"], "fallbacks": fallbacks, "events": [], "delivered": False}
    save(folder, "send_result.json", result)
    wait_for_delivery(call, message_id, minutes, os.path.join(folder, "send_result.json"), result)


def check(a, brevo):
    if re.fullmatch(r"[0-9a-f]{32}", a.check):
        if google_problem():
            sys.exit(f"ABBRUCH: Google ist {google_problem()}.")
        how, r = google_request("status", {"kennung": a.check})
        print(f"Google: {r}")
        save(a.out, "check_result.json", {"way": "google", "answer": r})
        sys.exit(0 if how == "ok" and r.get("status") == "gesendet" else 3)
    if not brevo:
        sys.exit("ABBRUCH: BREVO_API_KEY fehlt oder beginnt nicht mit 'xkeysib-'.")
    path = os.path.join(a.out, "check_result.json") if a.out else None
    r = wait_for_delivery(brevo, a.check, a.wait, path, {"way": "brevo", "messageId": a.check, "events": [], "delivered": False})
    sys.exit(0 if r["delivered"] else 3)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", help="Ausgabeordner von render_briefing.py (für den Versand Pflicht)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--wait", type=float, default=8.0, help="Minuten für die Zustellprüfung bei Brevo (Standard 8)")
    ap.add_argument("--allow-second", action="store_true", help="zweites volles Briefing am selben Tag erlauben (nur auf ausdrücklichen Wunsch)")
    ap.add_argument("--way", choices=("google", "brevo"), help="nur diesen Weg nutzen, ohne Reserve")
    ap.add_argument("--test", action="store_true", help="Testmail mit eigenem Betreff, zählt nicht als Briefing")
    ap.add_argument("--check", metavar="KENNUNG", help="nur eine bereits gesendete Mail prüfen")
    a = ap.parse_args()

    key = os.environ.get("BREVO_API_KEY", "").strip()
    brevo = make_call(key) if key.startswith("xkeysib-") else None   # "xsmtpsib-" wäre ein SMTP-Key und gäbe 401
    if a.check:
        check(a, brevo)
    if not a.out:
        sys.exit("ABBRUCH: --out fehlt (Ordner von render_briefing.py).")
    defaults = json.load(open(os.path.join(ROOT, "config", "defaults.json"), encoding="utf-8"))
    meta = json.load(open(os.path.join(a.out, "meta.json"), encoding="utf-8"))
    if not meta.get("qa_passed") or (meta.get("preview_only") and not a.test):
        sys.exit("ABBRUCH: QA nicht bestanden oder Vorschau-Rendering – kein Versand. "
                 f"Fehler: {meta.get('errors')}")
    attachment = load_attachment(a.out, meta.get("attachment"))

    cfg, used_fallback = {}, []
    for k, fb in defaults["fallback"].items():
        cfg[k] = os.environ.get(k, "").strip() or fb
        if not os.environ.get(k, "").strip():
            used_fallback.append(k)
    brand = defaults["brand"]
    subject = meta["subject"]
    if a.test:
        subject = f"{brand} – Test: neues Layout" + (f", {meta['subject'].split(': ', 1)[1]}" if ": " in meta["subject"] else "")
    if cfg["BRIEFING_FROM_NAME"] != brand or not subject.startswith(brand):
        sys.exit(f"ABBRUCH: Absendername ({cfg['BRIEFING_FROM_NAME']!r}) und Betreff tragen nicht dieselbe Marke ({brand!r}).")

    problem = google_problem()
    size = os.path.getsize(os.path.join(a.out, "briefing_google.html"))
    if not problem and size > GOOGLE_HTML_MAX:
        problem = f"nicht möglich: Mailtext {size // 1024} KB, Google erlaubt 200 KB"
    use_google = a.way != "brevo" and not problem
    if a.way == "google" and problem:
        sys.exit(f"ABBRUCH: Google ist {problem}.")
    if not use_google and not brevo:
        sys.exit("ABBRUCH: Google ist " + (problem or "abgewählt") + ", und BREVO_API_KEY fehlt oder beginnt nicht mit 'xkeysib-'.")

    print("== Versandparameter ==")
    print("Weg       : " + ("Google" + (", Brevo als Reserve" if brevo and not a.way else "") if use_google else f"Brevo (Google {problem or 'abgewählt'})"))
    print(f"Absender  : {cfg['BRIEFING_FROM_NAME']} <{'Gmail-Konto des Skripts' if use_google else cfg['BRIEFING_FROM']}>")
    print(f"Empfänger : {cfg['BRIEFING_TO']}")
    print(f"Betreff   : {subject}")
    print(f"Fallbacks : {', '.join(used_fallback) if used_fallback else 'keine (alle Variablen gesetzt)'}")
    print(f"Mailtext  : {size // 1024} KB, eingebettete Bilder: {len(meta.get('inline_images', [])) if use_google else 0}")
    print(f"Anhang    : {attachment['name'] + ' (' + str(meta['attachment']['bytes'] // 1024) + ' KB)' if attachment else 'keiner'}")
    if not a.test:
        sent, silent = mails_of(brevo, google_request if not google_problem() else None, cfg["BRIEFING_TO"], meta["date"])
        print(f"Heute schon versendet: {len(sent)}" + (f" (Historie nicht abrufbar: {', '.join(silent)})" if silent else ""))
        second = second_mail_problem(sent, subject, meta.get("edition", "briefing"), a.allow_second)
        if second:
            sys.exit("ABBRUCH: " + second)
    if a.dry_run:
        if use_google:
            how, r = google_request("status")
            print("Google-Skript: " + (f"bereit, heute noch {r.get('rest_heute')} Mails möglich" if how == "ok" and r.get("ok") else f"antwortet nicht wie erwartet ({r})"))
        print("DRY-RUN: nichts gesendet.")
        return

    if use_google:
        how, r = google_request("status")   # Kann das Skript Fotos als JPEG? (Fassung 2)
        jpeg = how == "ok" and int(r.get("version") or 1) >= 2
        message = google_message(meta, a.out, cfg["BRIEFING_TO"], subject, attachment, a.test, jpeg)
        weight = sum(len(b["daten"]) for b in message["bilder"]) // 1024
        print(f"Bilder    : {len(message['bilder'])}, {weight} KB" + ("" if jpeg else " (Google-Skript in Fassung 1, Fotos als PNG; google/Code.gs aktualisieren macht die Mail kleiner)"))
        r = send_google(message, google_request)
        result = {"way": "google", "id": message["kennung"], "subject": subject, "to": cfg["BRIEFING_TO"], "fallbacks": used_fallback, **r}
        save(a.out, "send_result.json", result)
        if r["state"] == "sent":
            print(f"== Von Google angenommen: {r['sent_utc']}, Kennung {message['kennung']}, heute noch {r['left_today']} Mails möglich")
            print("   Eine Zustellbestätigung gibt es hier nicht. Käme die Mail zurück, läge die Meldung im Gmail-Posteingang des Absenders.")
            return
        if r["state"] == "unclear":
            print(f"== UNKLAR ({r['reason']}): Es steht nicht fest, ob die Mail hinausging. NICHT erneut senden, auch nicht über Brevo. "
                  f"Später prüfen: --check {message['kennung']}; im Gmail-Ordner „Gesendet“ nachsehen.")
            sys.exit(4)
        print(f"== Google hat nicht gesendet ({r['reason']})")
        if a.way == "google" or not brevo:
            sys.exit(1)
        print("   Ich nehme die Reserve Brevo (ohne eingebettete Bilder).")
    send_brevo(brevo, cfg, subject, a.out, attachment, a.wait, used_fallback)


if __name__ == "__main__":
    main()
