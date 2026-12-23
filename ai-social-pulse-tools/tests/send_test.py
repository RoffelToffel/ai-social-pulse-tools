#!/usr/bin/env python3
"""Prüft tools/send_mail.py ohne Netz: Google zuerst, Brevo als Reserve, nie doppelt.

  python3 -I tests/send_test.py      Exit-Code 0 = alles bestanden
"""
import base64
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import random
import sys
import tempfile
import urllib.error

from PIL import Image

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location("send_mail", os.path.join(ROOT, "tools", "send_mail.py"))
S = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S)
failed, passed = [], 0


def check(name, got, want=True):
    global passed
    if got == want:
        passed += 1
    else:
        failed.append(f"{name}: erwartet {want!r}, erhalten {got!r}")


def quiet(fn, *args):
    out, code = io.StringIO(), 0
    with contextlib.redirect_stdout(out):
        try:
            result = fn(*args)
        except SystemExit as e:
            result, code = None, e.code
    return result, code, out.getvalue()


# ---------------------------------------------------------------- Antworten von Google richtig deuten
class Answer(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def http(code, location=""):
    return urllib.error.HTTPError("https://script.google.com/x", code, "", {"Location": location} if location else {}, None)


def classify(first, second=None):
    def give(x):
        if isinstance(x, Exception):
            raise x
        return Answer(x.encode("utf-8"))
    S.urllib.request.build_opener = lambda *a: type("O", (), {"open": lambda self, req, timeout: give(first)})()
    S.urllib.request.urlopen = lambda *a, **k: give(second)
    return S.google_request("status")[0]


os.environ.update(GOOGLE_MAIL_URL="https://script.google.com/macros/s/abc-123/exec", GOOGLE_MAIL_KEY="k")
real = S.urllib.request.build_opener, S.urllib.request.urlopen
echo = "https://script.googleusercontent.com/macros/echo?x"
for name, first, second, want in (
        ("Antwort über Weiterleitung", http(302, echo), '{"ok": true}', "ok"),
        ("Antwort nicht abrufbar: Skript lief trotzdem", http(302, echo), http(403), "unknown"),
        ("Anmeldung verlangt", http(302, "https://accounts.google.com/ServiceLogin"), None, "closed"),
        ("falsche Adresse", http(404), None, "closed"),
        ("Serverfehler", http(500), None, "unknown"),
        ("Fehlerseite statt JSON", "<html>Fehler</html>", None, "unknown"),
        ("keine Verbindung", urllib.error.URLError(ConnectionRefusedError()), None, "closed"),
        ("Proxy sperrt die Adresse", urllib.error.URLError(OSError("Tunnel connection failed: 403 Forbidden")), None, "closed"),
        ("Zeitüberschreitung", urllib.error.URLError(TimeoutError()), None, "unknown"),
        ("Verbindung bricht ab", ConnectionResetError(), None, "unknown")):
    check(name, classify(first, second), want)
S.urllib.request.build_opener, S.urllib.request.urlopen = real


# ---------------------------------------------------------------- Zufällige Störungen: nie mehr als eine Mail
class Script:
    """Verhält sich wie google/Code.gs, das Netz davor ist unzuverlässig."""
    def __init__(self, rnd):
        self.rnd, self.status, self.mails, self.late, self.refuse = rnd, {}, 0, [], rnd.random() < .15

    def run(self, action, k):
        st = self.status.get(k, "")
        if action == "sperren":
            if st == "wird gesendet":
                return {"ok": False, "unklar": True}
            if st == "gesendet":
                return {"ok": True, "gesendet": True, "gesendet_utc": "t"}
            self.status[k] = "gesperrt"
            return {"ok": True, "gesendet": False}
        if st == "gesperrt" or self.refuse:
            return {"ok": False, "gesendet": False, "fehler": "abgelehnt"}
        if st == "gesendet":
            return {"ok": True, "doppelt": True, "gesendet_utc": "t"}
        if st == "wird gesendet":
            return {"ok": False, "unklar": True}
        dice = self.rnd.random()
        if dice < .08:   # Abbruch mitten im Versand, Mail vielleicht schon draußen
            self.status[k] = "wird gesendet"
            self.mails += self.rnd.random() < .5
            return {"ok": False, "unklar": True}
        if dice < .16:
            return {"ok": False, "gesendet": False, "fehler": "Grenze"}
        self.status[k], self.mails = "gesendet", self.mails + 1
        return {"ok": True, "gesendet_utc": "t", "rest_heute": 9}

    def call(self, action, data):
        while self.late and self.rnd.random() < .4:
            self.run(*self.late.pop(0))
        k, dice = data["kennung"], self.rnd.random()
        if dice < .45:
            return "ok", self.run(action, k)
        if dice < .6:
            return "closed", "nie angekommen"
        if dice < .75:
            self.run(action, k)
            return "unknown", "Antwort verloren"
        if dice < .9:
            self.late.append((action, k))
            return "unknown", "kommt später an"
        return "unknown", "verloren"

    def settle(self):
        for x in self.late:
            self.run(*x)


rnd, states, worst = random.Random(20261222), {}, 0
for _ in range(20000):
    g = Script(rnd)
    result, _, _ = quiet(S.send_google, {"kennung": "a", "betreff": "b"}, g.call, lambda s: None)
    brevo = 1 if result["state"] == "not_sent" else 0
    g.settle()   # verspätete Anfragen treffen jetzt noch ein
    states[result["state"]] = states.get(result["state"], 0) + 1
    worst = max(worst, g.mails + brevo)
    if result["state"] == "sent" and g.mails != 1:
        worst = 99
check("20.000 gestörte Läufe: höchstens eine Mail", worst, 1)
check("alle drei Ausgänge kommen vor", set(states) == {"sent", "not_sent", "unclear"})


# ---------------------------------------------------------------- Ganzer Ablauf mit vorgetäuschten Diensten
def flow(google, *options, sent=(), size=1000, preview=False, env=True):
    calls = {"brevo": 0, "google": []}

    def fake_google(action, data=None):
        calls["google"].append(action)
        if action == "liste":
            return "ok", {"ok": True, "mails": [{"gesendet_utc": "2026-12-22T11:00:00Z", "betreff": b} for b in sent]}
        if action == "senden":
            calls["message"] = data
        return google(action)

    def fake_brevo(key):
        def call(method, path, data=None):
            if method == "POST":
                calls["brevo"] += 1
                calls["payload"] = json.loads(data)
                return 201, '{"messageId": "<1>"}'
            return (200, '{"events": [{"event": "delivered"}]}') if "events" in path else (200, '{"transactionalEmails": [], "plan": []}')
        return call

    with tempfile.TemporaryDirectory() as t:
        pdf = b"%PDF-1.4"
        for n, text in (("briefing.html", "ohne Bilder"), ("briefing_google.html", "x" * size), ("briefing.txt", "Text")):
            open(os.path.join(t, n), "w", encoding="utf-8").write(text)
        open(os.path.join(t, "a.pdf"), "wb").write(pdf)
        Image.effect_noise((948, 450), 60).convert("RGB").save(os.path.join(t, "foto.jpg"), "JPEG")
        json.dump({"qa_passed": True, "preview_only": preview, "subject": "AI Social Pulse – Dein KI-Briefing für den 22.12.2026: X", "date": "22.12.2026",
                   "now_utc": "2026-12-22T11:55:54Z", "edition": "briefing", "inline_images": [{"cid": "motiv-chip", "path": os.path.join(ROOT, "assets", "motive", "chip.png")},
                                                                                                 {"cid": "foto-x", "path": os.path.join(t, "foto.jpg")}],
                   "attachment": {"file": "a.pdf", "sha256": hashlib.sha256(pdf).hexdigest(), "bytes": 8}}, open(os.path.join(t, "meta.json"), "w"))
        os.environ.update(BREVO_API_KEY="xkeysib-test", BRIEFING_FROM="a@example.org", BRIEFING_FROM_NAME="AI Social Pulse", BRIEFING_TO="b@example.org")
        for k, v in (("GOOGLE_MAIL_URL", "https://script.google.com/macros/s/abc/exec"), ("GOOGLE_MAIL_KEY", "k")):
            os.environ[k] = v if env else ""
        S.google_request, S.make_call, S.time.sleep = fake_google, fake_brevo, lambda s: None
        sys.argv = ["send_mail.py", "--out", t, *options]
        _, code, text = quiet(S.main)
        path = os.path.join(t, "send_result.json")
        calls.update(code=code, text=text, result=json.load(open(path)) if os.path.exists(path) else {})
    return calls


yes = lambda action: ("ok", {"ok": True, "gesendet_utc": "2026-12-22T12:00:00Z", "rest_heute": 99})
no = lambda action: ("ok", {"ok": False, "gesendet": False, "fehler": "Schlüssel falsch"})
lost = lambda action: ("unknown", "Zeitüberschreitung")
r = flow(yes)
check("Google sendet, Brevo bleibt still", (r["brevo"], r["code"], r["result"]["way"]), (0, 0, "google"))
check("Bild und PDF gehen mit", (r["message"]["bilder"][0]["cid"], r["message"]["anhaenge"][0]["name"], r["message"]["empfaenger"]), ("motiv-chip", "a.pdf", "b@example.org"))
kinds = lambda r: [(b["name"], b["typ"], base64.b64decode(b["daten"])[:4]) for b in r["message"]["bilder"]]
png, jpg = b"\x89PNG", b"\xff\xd8\xff\xe0"
check("altes Google-Skript: Foto als echtes PNG", kinds(r), [("motiv-chip.png", "image/png", png), ("foto-x.png", "image/png", png)])
r = flow(lambda action: ("ok", {**yes(action)[1], "version": 2}))
check("neues Google-Skript: Foto als JPEG", kinds(r), [("motiv-chip.png", "image/png", png), ("foto-x.jpg", "image/jpeg", jpg)])
r = flow(no)
check("Google lehnt ab: Brevo übernimmt einmal", (r["brevo"], r["code"], r["result"]["way"]), (1, 0, "brevo"))
check("Reserve nutzt die Fassung ohne Bilder", (r["payload"]["htmlContent"], r["payload"]["attachment"][0]["name"]), ("ohne Bilder", "a.pdf"))
r = flow(lost)
check("unklar: niemand sendet, Code 4", (r["brevo"], r["code"], "NICHT erneut senden" in r["text"]), (0, 4, True))
check("ohne Einrichtung wie bisher über Brevo", (lambda x: (x["brevo"], x["google"]))(flow(yes, env=False)), (1, []))
check("zu großer Mailtext: Brevo", (lambda x: (x["brevo"], "senden" in x["google"]))(flow(yes, size=210 * 1024)), (1, False))
check("nur Google: keine Reserve", (lambda x: (x["brevo"], x["code"]))(flow(no, "--way", "google")), (0, 1))
check("nur Brevo", (lambda x: (x["brevo"], "senden" in x["google"]))(flow(yes, "--way", "brevo")), (1, False))
check("Trockenlauf sendet nichts", (lambda x: (x["brevo"], "senden" in x["google"], "bereit" in x["text"]))(flow(yes, "--dry-run")), (0, False, True))
today = ["AI Social Pulse – Dein KI-Briefing für den 22.12.2026: Y"]
check("zweites Briefing gesperrt", (lambda x: (x["brevo"], "senden" in x["google"], "Nachtrag" in str(x["code"])))(flow(yes, sent=today)), (0, False, True))
check("zweites Briefing auf Wunsch", flow(yes, "--allow-second", sent=today)["code"], 0)
check("Vorschau wird nicht versendet", "ABBRUCH" in str(flow(yes, preview=True)["code"]))
r = flow(yes, "--test", preview=True, sent=today)
check("Testmail mit eigenem Betreff", (r["code"], r["message"]["test"], r["message"]["betreff"].startswith("AI Social Pulse – Test:")), (0, True, True))

# ---------------------------------------------------------------- Sperren und Anhang
one = [("2026-12-22T12:39:43+01:00", "Briefing A")]
check("Nachtrag erlaubt", S.second_mail_problem(one, "Nachtrag B", "nachtrag"), None)
check("gleicher Betreff immer gesperrt", "NICHT erneut" in (S.second_mail_problem(one, "Briefing A", "nachtrag", True) or ""))
with tempfile.TemporaryDirectory() as folder:
    open(os.path.join(folder, "a.pdf"), "wb").write(b"%PDF-1.4")
    good = {"file": "a.pdf", "sha256": hashlib.sha256(b"%PDF-1.4").hexdigest(), "bytes": 8}
    check("Anhang geladen", S.load_attachment(folder, good)["name"], "a.pdf")
    check("falsche Prüfsumme bricht ab", "ABBRUCH" in str(quiet(S.load_attachment, folder, {**good, "sha256": "0"})[1]))
    check("fehlende Datei bricht ab", "ABBRUCH" in str(quiet(S.load_attachment, folder, {**good, "file": "b.pdf"})[1]))

print(f"{passed} bestanden, {len(failed)} fehlgeschlagen; Ausgänge der Simulation: {states}")
for f in failed:
    print("FEHLER", f)
sys.exit(1 if failed else 0)
