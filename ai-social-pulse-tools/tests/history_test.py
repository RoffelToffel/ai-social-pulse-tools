#!/usr/bin/env python3
"""Prüft Fensterregel, Nachtrag und Versandsperren ohne Netz und ohne echte Mails.

  python3 -I tests/history_test.py      Exit-Code 0 = alles bestanden
"""
import datetime as dt
import hashlib
import importlib.util
import os
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
UTC = dt.timezone.utc
sys.dont_write_bytecode = True
failed, passed = [], 0


def load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, "tools", name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


H, S = load("brevo_history"), load("send_brevo")


def check(name, got, want):
    global passed
    if got == want:
        passed += 1
    else:
        failed.append(f"{name}: erwartet {want!r}, erhalten {got!r}")


def utc(text):
    return dt.datetime.fromisoformat(text).replace(tzinfo=UTC)


def mail(uuid, day, sent, edition="briefing"):
    return {"uuid": uuid, "subject_date": dt.date.fromisoformat(day), "sent_utc": utc(sent), "subject": uuid, "edition": edition}


def head(end, zone="MEZ"):
    return f"<p>Fenster 01.01., 12:03 {zone} – {end} {zone} (erweitert auf 24,9 h) · Social-Stand 01.01., 12:30 MEZ</p>"


def plan(now, mails, bodies, full=False):
    r = H.plan_window(utc(now), mails, bodies.get, full)
    return r["edition"], r["window_start_utc"][:16], r["extended"], (r["base_briefing"] or {}).get("cutoff_source")


# Zeitfenster: Zeiten in UTC, Mailköpfe in deutscher Ortszeit
yesterday = [mail("a", "2026-12-21", "2026-12-21T11:38:27")]
check("Lücke bis zum letzten Redaktionsschluss geschlossen", plan("2026-12-22T11:55:54", yesterday, {"a": head("21.12., 12:03")}),
      ("briefing", "2026-12-21T11:03", True, "mail"))
check("gleiche Uhrzeit: 24 h, nicht erweitert", plan("2026-12-22T11:03:40", yesterday, {"a": head("21.12., 12:03")}),
      ("briefing", "2026-12-21T11:03", False, "mail"))
check("früherer Lauf: mindestens 24 h", plan("2026-12-22T09:00:00", yesterday, {"a": head("21.12., 12:03")}),
      ("briefing", "2026-12-21T09:00", False, "mail"))
check("Kopf nicht lesbar: Versandzeit", plan("2026-12-22T11:55:54", yesterday, {"a": "<p>kein Fenster</p>"}),
      ("briefing", "2026-12-21T11:38", True, "versandzeit"))
check("Mail nicht abrufbar: Versandzeit", plan("2026-12-22T11:55:54", yesterday, {}), ("briefing", "2026-12-21T11:38", True, "versandzeit"))
check("unplausibler Redaktionsschluss wird verworfen", plan("2026-12-22T11:55:54", yesterday, {"a": head("19.12., 12:03")}),
      ("briefing", "2026-12-21T11:38", True, "versandzeit"))
check("nie weiter zurück als 72 h", plan("2026-12-29T11:00:00", yesterday, {"a": head("21.12., 12:03")}), ("briefing", "2026-12-26T11:00", True, "mail"))
check("ohne Historie 24 h", plan("2026-12-22T11:00:00", [], {}), ("briefing", "2026-12-21T11:00", False, None))
check("Jahreswechsel", plan("2027-01-01T23:30:00", [mail("s", "2026-12-31", "2026-12-31T23:20:00")], {"s": head("31.12., 23:50")}),
      ("briefing", "2026-12-31T22:50", True, "mail"))
check("Sommerzeit", plan("2026-07-02T10:30:00", [mail("j", "2026-07-01", "2026-07-01T10:20:00")], {"j": head("01.07., 12:03", "MESZ")}),
      ("briefing", "2026-07-01T10:03", True, "mail"))

# Nachtrag
today = yesterday + [mail("b", "2026-12-22", "2026-12-22T11:39:43")]
bodies = {"a": head("21.12., 12:03"), "b": head("22.12., 12:03"), "c": head("22.12., 15:00"), "n": head("22.12., 18:00")}
check("zweiter Lauf wird Nachtrag ab Redaktionsschluss", plan("2026-12-22T14:00:00", today, bodies), ("nachtrag", "2026-12-22T11:03", False, "mail"))
check("--full erzwingt volles Briefing", plan("2026-12-22T14:00:00", today, bodies, True), ("briefing", "2026-12-21T11:03", True, "mail"))
later = today + [mail("c", "2026-12-22", "2026-12-22T14:20:00", "nachtrag")]
check("dritter Lauf schließt an den Nachtrag an", plan("2026-12-22T17:00:00", later, bodies), ("nachtrag", "2026-12-22T14:00", False, "mail"))
check("Tag nach spätem Nachtrag", plan("2026-12-23T18:30:00", today + [mail("n", "2026-12-22", "2026-12-22T17:20:00", "nachtrag")], bodies),
      ("briefing", "2026-12-22T17:00", True, "mail"))
r = H.plan_window(utc("2026-12-22T14:00:00"), today, bodies.get)
check("Nachtrag liefert Basis und Hinweis", (r["base_sent_utc"][:16], "keine Mail senden" in r["hinweis"]), ("2026-12-22T11:39", True))
match = lambda text: bool(H.SUBJ.match(text))
check("beide Betreffs erkannt", (match("AI Social Pulse – Dein KI-Briefing für den 22.12.2026: X"), match("AI Social Pulse – Nachtrag zum KI-Briefing vom 22.12.2026: X"),
                                 match("AI Social Pulse – Test")), (True, True, False))

# Versand
one = [("2026-12-22T12:39:43+01:00", "Briefing A")]
check("erste Mail des Tages erlaubt", S.second_mail_problem([], "Briefing A", "briefing"), None)
check("zweites volles Briefing gesperrt", "Nachtrag" in (S.second_mail_problem(one, "Briefing B", "briefing") or ""), True)
check("Nachtrag erlaubt", S.second_mail_problem(one, "Nachtrag B", "nachtrag"), None)
check("zweites Briefing auf Wunsch", S.second_mail_problem(one, "Briefing B", "briefing", True), None)
check("gleicher Betreff immer gesperrt", "NICHT erneut" in (S.second_mail_problem(one, "Briefing A", "nachtrag", True) or ""), True)
with tempfile.TemporaryDirectory() as folder:
    blob = b"%PDF-1.4 Test"
    open(os.path.join(folder, "a.pdf"), "wb").write(blob)
    info = {"file": "a.pdf", "sha256": hashlib.sha256(blob).hexdigest(), "bytes": len(blob)}
    check("Anhang geladen", S.load_attachment(folder, info)["name"], "a.pdf")
    check("ohne Anhang", S.load_attachment(folder, None), None)
    for name, broken in (("falsche Prüfsumme", {**info, "sha256": "0"}), ("fehlende Datei", {**info, "file": "b.pdf"})):
        try:
            S.load_attachment(folder, broken)
            check(f"{name} bricht ab", "gesendet", "Abbruch")
        except SystemExit:
            check(f"{name} bricht ab", "Abbruch", "Abbruch")

print(f"{passed} bestanden, {len(failed)} fehlgeschlagen")
for f in failed:
    print("FEHLER", f)
sys.exit(1 if failed else 0)
