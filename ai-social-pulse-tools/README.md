# AI Social Pulse – Werkzeuge

Getestete Helfer für die tägliche Routine „AI Social Pulse“ (Stand 01.11. und 02.11.2026).
Die Routine findet dieses Repo im Arbeitsverzeichnis, liest diese Datei und nutzt die
Skripte, statt sie in jedem Lauf neu zu bauen. Der Routine-Prompt liegt in `PROMPT.md`.

## Einbindung (einmalig)

1. Privates GitHub-Repo anlegen, z. B. `ai-social-pulse-tools`, und den Inhalt dieses
   Ordners hochladen (ohne `out/` und `.runtime/`, die stehen in `.gitignore`).
2. Das Repo in der Cloud-Umgebung der Routine als Quelle hinzufügen, damit es bei jedem
   Lauf geklont wird: https://code.claude.com/docs/en/claude-code-on-the-web
3. Den Prompt aus `PROMPT.md` in die Routine übernehmen. `PROMPT.md` ist die maßgebliche
   Fassung: Änderungen dort vornehmen und danach in die Routine kopieren, damit beide nicht
   auseinanderlaufen. Veränderliche Angaben (welche Quelle gerade gesperrt ist) stehen hier
   im Abschnitt „Quellenstatus“ und in `config/`.
4. Environment-Variablen: `GOOGLE_MAIL_URL` und `GOOGLE_MAIL_KEY` für den Versand über Gmail
   (Einrichtung: `google/ANLEITUNG.md`), `BREVO_API_KEY` und `BRIEFING_FROM` für die Reserve, dazu
   `BRIEFING_FROM_NAME` und `BRIEFING_TO`. Schlüssel gehören nie ins Repo.

## Ablauf eines Laufs

```bash
cd <repo>
bash setup.sh                                    # Playwright, Chromium, SPKI-Pin, JETZT
python3 -I tools/mail_history.py window         # JETZT, Fenster und Ausgabeart: briefing oder nachtrag
python3 -I tools/mail_history.py recent --days 7 --out-dir out/hist   # Abgleich: alle Mails der letzten 7 Tage und von heute

# Entdecken
python3 -I tools/feeds.py --now <JETZT> --since <START> --out out/news.json \
    --file config/feeds_international.txt --file config/feeds_dach.txt \
    --file config/feeds_logistik.txt --file config/feeds_security.txt
python3 -I tools/feeds.py --now <JETZT> --since <START> --out out/discovery.json --file config/discovery_gnews.txt
python3 -I tools/techmeme_links.py               # Original-URLs – Datum in der URL prüfen!
python3 -I tools/hn.py search <START> 20 AI OpenAI Anthropic Claude Gemini DeepSeek LLM
for sub in $(grep -v '^#' config/subreddits.txt); do   # Reddit nur im Browser (RSS: HTTP 404), zusammen rund 1 min
  node tools/browser/browse.js reddit "https://www.reddit.com/r/$sub/top/?t=day" > out/reddit_${sub}_top.json &   # stärkste Posts der letzten 24 h
  node tools/browser/browse.js reddit "https://www.reddit.com/r/$sub/new/" > out/reddit_${sub}_new.json &         # neueste, höchstens rund 50
  wait; sleep 3
done                                             # nicht gefiltert: Feld created (UTC) gegen das Fenster prüfen

# Verifizieren
node tools/browser/batchmeta.js out/verify_urls.txt out/verify.json 4 8   # Zeitstempel + Absätze
node tools/browser/gh_commits.js https://github.com/<owner>/<repo>/commits/main
node tools/browser/links.js <artikel-url> "<regex für Primärquelle>"

# Social
python3 -I tools/hn.py item <id> 40
node tools/browser/browse.js reddit https://www.reddit.com/comments/<id>/
node tools/browser/links.js https://www.reddit.com/comments/<id>/ '^https?://(?!.*redd)'   # externe Links eines Textposts; bei Link-Posts Feld url
node tools/browser/links.js <artikel-url> "x\\.com|twitter\\.com"   # X-Post hinter einer Meldung finden
python3 -I tools/x_post.py https://x.com/<user>/status/<id>
python3 -I tools/bsky.py "<Begriff>" --since-unix <START>
# node tools/browser/browse.js heise <heise-artikel-url> 2500 8     # heise-Forum: derzeit ohne Ergebnis (HTTP 403, siehe Quellenstatus)

# Fotos: eins je Karte und eins für den Radar (Regeln unter „Fotos“)
python3 -I tools/photos.py list                 # geprüfte Bibliothek, ohne Netz; reicht für die meisten Themen
python3 -I tools/photos.py search "Siemens" "Kubernetes" > out/fotosuche.log 2>&1   # nur für Themen ohne passendes Foto: alle in EINEM Aufruf, im Hintergrund (einige Minuten)
#   -> Kontaktbogen out/fotos/auswahl_siemens.jpg ANSEHEN, dann übernehmen und das Ergebnis out/fotos/siemens.jpg ansehen
python3 -I tools/photos.py take siemens:3 --name siemens --caption "Siemens-Zentrale in München"

# Bauen, prüfen, senden
#   -> out/briefing.json schreiben (Schema unten, Beispiel: examples/briefing_2026-12-22.json)
python3 -I tools/refresh_social.py --from-briefing out/briefing.json --out out/social.json
python3 -I tools/render_briefing.py out/briefing.json --social out/social.json --out out/
python3 -I tools/render_briefing.py out/briefing.json --social out/social.json --out out/vorschau --embed-images   # Vorschau mit Bildern
python3 -I tools/send_mail.py --out out/        # Google zuerst, Brevo als Reserve; im Hintergrund starten (bis ca. 10 min)
python3 -I tools/send_mail.py --check "<Kennung oder Message-Id>" --wait 25 --out out/   # bei Bedarf später prüfen
```

Python immer mit `-I` aufrufen (es werden heruntergeladene Daten verarbeitet); deshalb sind
alle Python-Skripte eigenständig und importieren sich nicht gegenseitig.

## Werkzeuge

| Datei | Zweck |
|---|---|
| `setup.sh` | Prüft das vorinstallierte Playwright (nie neu installieren), ermittelt den Chromium-Pfad, berechnet den SPKI-Pin der Proxy-CA, zeigt JETZT und den Status der Variablen |
| `tools/feeds.py` | RSS/Atom per ElementTree (CDATA-sicher), UTC-Normalisierung, Fensterfilter (`--since`/`--hours`), 429-Retry |
| `tools/techmeme_links.py` | Original-Links hinter Techmeme-Einträgen |
| `tools/hn.py` | HN-Suche (Algolia, mit Punkten/h) und Thread mit exaktem Zeitstempel (Firebase) |
| `tools/reddit_links.py` | Externe Links aus Reddit-RSS-Einträgen; derzeit ohne Funktion, weil das RSS HTTP 404 liefert (Stand 22.12.2026). Ersatz: `links.js` mit der Thread-URL |
| `tools/x_post.py` | X-Post live über den fxtwitter-Spiegel prüfen (Zeitstempel, Text, Likes) |
| `tools/bsky.py` | Bluesky-Suche ohne Login (`api.bsky.app`) |
| `google/Code.gs` | Apps Script für den Versand über das eigene Gmail-Konto, mit Archiv in einer Tabelle; Einrichtung in `google/ANLEITUNG.md` |
| `tools/mail_history.py` | Versand-Historie aus Google-Archiv und Brevo: `window` (Fenster ab dem letzten Redaktionsschluss, erkennt Nachträge), `content` (Inhalt eines Briefings), `recent` (alle Mails der letzten N Tage und von heute für den Abgleich) |
| `tools/refresh_social.py` | Holt alle Social-Zahlen zu den Platzhaltern im Briefing-JSON (HN, Reddit, GitHub, Bluesky, X) |
| `tools/render_briefing.py` | Briefing-JSON → Outlook-HTML + Plaintext + PDF-Anhang + `meta.json`, inklusive QA-CHECK |
| `tools/send_mail.py` | Versand über Google mit eingebetteten Bildern, Brevo als Reserve; Sperre gegen Zweitmails und Doppelversand, `--dry-run`, `--test`, `--check` |
| `tools/send_brevo.py`, `tools/brevo_history.py` | Alte Namen, rufen `send_mail.py` und `mail_history.py` auf |
| `tools/photos.py` | Echte Fotos aus Wikimedia Commons: `list`, `search` (Kontaktbogen je Thema), `take` (Zuschnitt mit Urheber, Lizenz und Quelle); lässt nur freie Lizenzen zu |
| `assets/fotos/` | Bibliothek geprüfter Fotos für wiederkehrende Themen, Nachweise in `index.json` |
| `tools/shrink_images.py` | Verkleinert neue gezeichnete Motive auf rund ein Fünftel |
| `tools/browser/pdf.js` | Druckt den Anhang als A4-PDF; `render_briefing.py` ruft es selbst auf |
| `tools/browser/*.js` | Playwright-Helfer (`browse.js` mit den Modi text, html, meta, reddit und heise, letzterer derzeit ohne Ergebnis; `batchmeta.js`; `gh_commits.js`; `links.js`), gemeinsamer Start in `common.js`; `meta` und `batchmeta` fallen bei Seiten ohne `<p>`-Absätze auf den Text des Artikel-Containers zurück (Feld `parasSource`) |
| `tools/browser/motive.js` | Zeichnet die Bildmotive nach `assets/motive/` (SVG im Code, PNG in doppelter Auflösung) |
| `tests/*.py` | `render_test.py` prüft Renderer, Nachtrag, Anhang und QA-Regeln, `history_test.py` Fensterregel und Historie, `send_test.py` den Versand mit 20.000 simulierten Störungen (`python3 -I tests/…`), `photos_test.py` Lizenzprüfung, Zuschnitt und Fotobibliothek, `google_script_test.js` das Apps Script (`node tests/…`); alle ohne Netz |
| `config/*` | Feed-Listen (international, DACH, Logistik, Security), Google-News-Abfragen, Subreddits, Fallback-Adressen, gezeichnete Motive (`images.json`) |

## Briefing-JSON

```jsonc
{
  "date": "01.11.2026",                      // TT.MM.JJJJ (deutsches Datum)
  "now_utc": "2026-11-01T10:32:14Z",          // JETZT aus Schritt 1 = Fensterende (Redaktionsschluss)
  "window_start_utc": "2026-10-31T10:32:14Z", // aus mail_history.py window
  "window_extended": false,                   // optional: "extended" aus mail_history.py window
  "edition": "briefing",                      // aus mail_history.py window: briefing | nachtrag
  "base_sent_utc": "…Z",                      // nur im Nachtrag, ebenfalls aus window
  "subject_topics": ["DeepSeek-Agent", "KI-Infostealer"],   // Betreff ≤ ca. 110 Zeichen
  "preheader": "Vorschauzeile …",
  "notice": "…",                              // optional: Hinweis direkt unter dem Kopf
  "tldr": ["📰 **Kurz:** …", "📦 **Radar:** …", "🗓️ **Läuft noch:** …"],   // Themen stehen in cards[].summary
  "actions": [{"text": "**Entra ID:** …", "card": 1}],   // „Heute prüfen“, 3 bis 5 Punkte, card = Nummer der Karte
  "radar_photo": "bpost",                     // Foto über dem Radar, Schlüssel aus tools/photos.py list
  "radar_image": "logistik",                  // Ersatz ohne Foto: gezeichnetes Motiv aus config/images.json
  "cards": [{                                 // Hauptkarten, max. eine pro Unternehmen
    "status": "new",                          // oder "update" + "update_ref": "31.10."
    "emoji": "🐋", "title": "…", "company": "DeepSeek",
    "stamps": [{"utc": "…Z", "url": "…", "label": "GitHub-Commit",
                "level": "primary", "paywall": false}],   // primary | secondary | aggregator
    "short": "Ivanti schaltet seine ITSM-Cloud ab",   // Layout: Kurztitel für die Übersicht, max. 60 Zeichen
    "summary": "…",                           // Layout: 1 bis 2 Sätze für die Übersicht
    "category": "Sicherheit",                 // Layout: Rubrik über dem Titel
    "relevance_level": "hoch",                // Layout: hoch | mittel | gering
    "photo": "sap",                           // Layout: Foto, Schlüssel aus tools/photos.py list; jedes nur einmal je Mail
    "image": "zugang",                        // Ersatz ohne Foto: gezeichnetes Motiv aus config/images.json
    "facts": [{"value": "12.551", "label": "Hosts weltweit …"}],        // Layout: 2 bis 4 Kennzahlen, value max. 11 Zeichen
    "timeline": [{"date": "17.12.", "event": "…"}],                     // optional: Ablauf in Stichpunkten
    "chart": {"title": "…", "unit": " %", "max": 100, "source": "…",    // optional: Balkenvergleich, 2 bis 7 Werte
              "bars": [{"label": "…", "value": 82.7, "highlight": true}]},
    "trigger_note": "…",                      // optional: älterer Auslöser mit Datum
    "body": ["**Zwischentitel.** Text …"],    // fetter Anfang wird zur Zwischenüberschrift
    "social": {"ampel": "red|yellow|green|null", "basis": "ca. 40 von 131 Kommentaren gelesen",
               "threads": [{"ref": "{hn:ID}", "label": "Hacker News: …"}],   // Layout: Balken, nur {hn:ID} und {rd:ID}
               "items": ["…"]},               // Stimmung in Worten; Zahlen aus threads nicht wiederholen
    "relevance": "(1) … (2) …",               // Relevanz für P&P-IT, Text mit Nummern oder Liste
    "opinion": "🧭 Meine Meinung"
  }],
  "shorts": [{"emoji": "…", "company": "…", "text": "…", "stamps": [ … ], "social": "…" | null}],
  "radar": [{"emoji": "…", "company": "…", "text": "…", "stamps": [ … ], "relevance": "…", "social": null}],
  "radar_note": "…",                          // Pflicht, wenn radar leer ist
  "running": [{"title": "…", "trigger": "…", "timeline": [{"date": "26.10.", "event": "…"}],
               "text": "…", "social": "…"}],  // max. 2
  "dropped": [{"title": "…", "reason": "…"}], // vollständig, die 5 wichtigsten zuerst (nur sie stehen mit Grund in der Mail)
  "next": ["BSI-Bewertung zur Wallet d-you"], // Vorgemerktes: nach Redaktionsschluss erschienen oder erwartet; bleibt immer in der Mail
  "method": ["**Abgleich:** …"]               // Fenster und Social-Stand ergänzt der Renderer
}
```

Die mit „Layout“ markierten Felder, `actions` und die Aufteilung von `tldr` sind technisch optional,
im täglichen Lauf aber **immer zu füllen**: Ohne sie rendert das Briefing schlicht (wie das alte
Beispiel `examples/briefing_2026-11-01.json`) und der Renderer warnt. Kennzahlen, Diagramme und
Zeitleisten enthalten nur Werte, die auch in der Karte belegt sind; jedes Diagramm nennt seine Quelle.

**Mini-Markup** in allen Texten: `[Text](https://url)`, `**fett**`, `_kursiv_`. Alles andere
wird escaped, rohes HTML ist nicht vorgesehen.

**Platzhalter** für Social-Zahlen, die `refresh_social.py` kurz vor dem Versand auffrischt:
`{hn:ID}` → „365 Punkte / 209 Kommentare“, `{hnp:ID}` → „365 Punkte“, `{hnrate:ID}` →
„24 Punkte/h“, `{rd:ID}` → Reddit-Punkte/Kommentare, `{gh:owner/repo}` → Sterne/Forks,
`{bs:handle/rkey}` → „91 Likes / 27 Reposts“ (Bluesky; `rkey` ist der letzte Teil der
Post-URL), `{x:user/statusid}` → „1106 Likes / 461 Reposts“ (X über fxtwitter).
Platzhalter funktionieren in allen Texten, auch in der TL;DR. Zahlen ohne Platzhalter (etwa
aus Medienberichten) frischt niemand auf – dann den Stand im Methodik-Block nennen.

Zeitstempel werden immer in UTC angegeben; der Renderer zeigt deutsche Ortszeit (MEZ/MESZ
automatisch), das Alter zum Versandzeitpunkt, die Belegstufe (✅ 🟡 🔶) und 🔒 bei Paywall.

## Layout und Bilder

Farben haben eine feste Bedeutung: Orange = Social-Puls, Blau = Relevanz für P&P-IT, dunkle Tinte =
Fakten. Balken, Pulsleiste und Kennzahlen bestehen aus Tabellenzellen und Text, damit sie auch im
klassischen Outlook und bei blockierten Bildern erscheinen. Die Pulsleiste im Kopf zählt die geprüften
Belege je Stunde, der Social-Balken in der Übersicht die Kommentare aller verlinkten HN- und
Reddit-Threads einer Karte.

Bilder sind eine Zugabe, das Layout trägt auch ohne sie. Der Renderer schreibt zwei Fassungen:
`briefing_google.html` mit Bildern, die Google in die Mail einbettet (Outlook muss nichts nachladen), und
`briefing.html` für die Reserve Brevo. Deren API kann keine Bilder einbetten (Stand 22.12.2026), dort fehlen Fotos
samt Bildunterschrift. Wiederholte Stilangaben lagert `compact_styles` in Klassen aus: Google erlaubt höchstens
200 KB Mailtext, das Layout braucht rund 140 KB; eingebettete Bilder zählen dort nicht mit.

### Fotos

Jede Karte trägt ein echtes Foto mit Bildunterschrift und Nachweis, dasselbe Bild erscheint klein in der Übersicht.
Für die meisten Themen reicht die Bibliothek (`tools/photos.py list`). Sonst mit `search` und `take` eins holen: Das
landet in `out/fotos/` und gilt nur für diesen Lauf. Findet sich nichts Passendes, `photo` weglassen; dann erscheint
das gezeichnete Motiv aus `image`.

- **Nur freie Lizenzen:** gemeinfrei, CC0, CC BY und CC BY-SA. Nie Presse- oder Artikelfotos übernehmen, auch nicht
  mit Quellenangabe. Den Nachweis (Urheber, Lizenz, Quelle, „Ausschnitt“) setzt der Renderer; er ist Pflicht.
- **Jedes Foto vor der Übernahme ansehen**, Kontaktbogen und fertigen Zuschnitt. Die Suche findet auch Unsinn, zu
  „Wafer“ etwa Süßwaffeln.
- **Die Bildunterschrift nennt nur, was zu sehen ist**, höchstens 90 Zeichen. Zeigt das Foto nicht den Gegenstand der
  Meldung selbst, `--symbol` setzen, dann steht „Symbolfoto“ davor. Nie den Eindruck erwecken, das Bild zeige das
  Ereignis.
- **Personen** nur, wenn sie öffentlich auftreten und zum Thema gehören; Namen ausschließlich aus der
  Bildbeschreibung, nie nach dem Gesicht. Keine Privatpersonen im Mittelpunkt.
- **DHL-Motive** nur zu Meldungen über DHL Group, nicht als Schmuck: Das Briefing darf nicht nach einer offiziellen
  Veröffentlichung des Konzerns aussehen.
- **Bibliothek erweitern:** dasselbe `take` mit `--library`, danach `tests/photos_test.py` und committen. Lohnt sich für
  Themen, die wiederkommen.

Gezeichnete Motive in `tools/browser/motive.js` ergänzen, mit `tools/shrink_images.py` verkleinern und mit
Alternativtext in `config/images.json` eintragen.

## Versandwege

`send_mail.py` nimmt Google, sobald `GOOGLE_MAIL_URL` und `GOOGLE_MAIL_KEY` gesetzt sind, sonst Brevo.
Brevo springt außerdem ein, wenn Google sicher nicht gesendet hat: Skript nicht erreichbar oder falsch
bereitgestellt, Schlüssel falsch, Tagesgrenze erreicht, Mailtext über 200 KB.

Doppelte Mails sind ausgeschlossen: Jede Mail trägt eine Kennung, an der das Skript Wiederholungen erkennt.
Bleibt eine Antwort aus, sperrt `send_mail.py` diese Kennung im Skript, bevor es zu Brevo wechselt. Gelingt auch
das nicht, endet es mit Code 4 und „UNKLAR“. Dann **nicht** erneut senden, auch nicht über Brevo, sondern im
Abschlussbericht melden und später mit `--check <Kennung>` prüfen.

Google bestätigt nur die Annahme, nicht die Zustellung. Im Abschlussbericht heißt das „von Google angenommen“.
Eine Testmail (`--test`, auch mit Vorschau-Rendering) hat einen eigenen Betreff und zählt nicht als Briefing:

```bash
python3 -I tools/refresh_social.py --from-briefing examples/briefing_2026-12-22.json --out out/social_test.json
python3 -I tools/render_briefing.py examples/briefing_2026-12-22.json --social out/social_test.json --out out/test --preview
python3 -I tools/send_mail.py --out out/test --test --dry-run    # prüft auch, ob das Google-Skript antwortet
python3 -I tools/send_mail.py --out out/test --test
```

## Anhang

Hat ein Briefing mehr als 5 aussortierte Themen oder eine lange Methodik, erzeugt
`render_briefing.py` daraus `AI-Social-Pulse_Anhang_<Datum>.pdf`, und `send_mail.py` hängt es an.
Der Anhang ist vollständig. In der Mail bleiben: die 5 wichtigsten aussortierten Themen mit Grund,
die Titel aller übrigen, Fenster, Social-Stand und das Vorgemerkte (`next`). Titel und Vorgemerktes
müssen dort bleiben, weil der nächste Lauf nur den Mailtext nachlesen kann, nicht den Anhang.
Lässt sich das PDF nicht erzeugen, steht alles in der Mail und der Renderer warnt. Fehlt das PDF
beim Versand oder passt seine Prüfsumme nicht, bricht `send_mail.py` ab.

## Nachtrag statt Zweitmail

Ging heute schon eine Mail hinaus, meldet `mail_history.py window` die Ausgabe `nachtrag`:
- Das Fenster beginnt beim Redaktionsschluss der letzten Mail von heute.
- Aufgenommen wird nur, was dort noch nicht stand oder sich seither geändert hat. Karten, Kurzes und
  Radar folgen denselben Regeln, leere Abschnitte entfallen. Muster: `examples/nachtrag_2026-12-22.json`
  (aus geprüften Meldungen zusammengestellt, so nicht verschickt).
- Passiert nichts das Frische-Gate, geht **keine** Mail hinaus; das steht dann im Abschlussbericht.
- Ein zweites volles Briefing sperrt `send_mail.py`. Nur wenn es ausdrücklich gewünscht ist:
  `mail_history.py window --full` und `send_mail.py --allow-second`.

## Zeitfenster

Fensterstart = früherer Zeitpunkt aus (JETZT − 24 h) und dem Redaktionsschluss der letzten Mail
eines früheren Tages, nie weiter zurück als JETZT − 72 h. Den Redaktionsschluss liest
`mail_history.py` aus dem Google-Archiv oder aus dem Kopf jener Mail („Fenster … – …“); ist er nicht
lesbar, gilt die Versandzeit (`cutoff_source: versandzeit`, dann im Methodik-Block nennen). So fällt nichts durch, was
zwischen Redaktionsschluss und Versand erschien. Fensterende = JETZT aus Schritt 1
(Redaktionsschluss); was während der Recherche erscheint, kommt ins nächste Briefing. „Erweitert“ heißt das Fenster nur, wenn es mehr als 24 h + 6 min umfasst – diese
Regel nutzen `mail_history.py` (`extended`) und `render_briefing.py` (`window_extended`
bzw. dieselbe Schwelle) gemeinsam. Dann heißt die Sektion „🟢 Frisch (seit …)“ und der Kopf
nennt die Länge („erweitert auf 26,5 h“).

## QA-CHECK (in `render_briefing.py`)

Exit-Code 2 und kein Versand, wenn:
- ein Eintrag in Karten, Kurzmeldungen oder Radar keinen Zeitstempel im Fenster hat (vor
  Fensterbeginn oder nach `now_utc` = Fensterende), keinen Quellenlink, kein Label oder keine
  Belegstufe,
- ein Inhalt nur über Aggregatoren belegt ist,
- eine Karte keine P&P-Relevanz, Meinung oder Social-Puls hat oder eine Ampel ohne Basis,
- ein Unternehmen mehr als eine Hauptkarte bekommt oder „Läuft noch“ mehr als 2 Einträge hat,
- ein mögliches wörtliches Personenzitat auftaucht (Name + Verb des Sagens + Anführungszeichen),
- ein Nachtrag keine neue Meldung oder kein `base_sent_utc` hat,
- `social.json` älter als 10 Minuten ist (mit `--preview` nur Warnung, dann ist der Versand gesperrt),
- das HTML Flexbox/Grid enthält oder ein Bild, das weder Motiv noch geprüftes Foto ist, keinen
  Alternativtext oder keine festen Maße hat,
- ein Foto fehlt, doppelt vorkommt, größer als 180 KB ist oder ohne freie Lizenz, Urheber, Quelle oder
  Bildunterschrift dasteht,
- ein Layoutfeld unbrauchbar ist (falsche Relevanzstufe, mehr als 4 Kennzahlen, Diagramm ohne Quelle
  oder mit Text statt Zahl, Thread ohne Social-Daten, Aktion mit falscher Kartennummer).

Längere Zitate ohne erkannten Personenbezug werden zur manuellen Prüfung aufgelistet. Wörtliche
Personenzitate sind nie erlaubt, auch nicht aus live geprüften Originalen; die Heuristik erkennt
nicht jeden Fall. Die Offenlegung (Claude ist ein Anthropic-Modell) steht immer im Briefing.

Am 01.11.2026 getestet: Rendering des Beispiels (QA bestanden, Darstellung Desktop/Mobil),
Negativtests (altes Datum, doppelte Firma, Personenzitat, nur Aggregator, 3× Läuft noch,
veraltete Social-Zahlen) und `send_mail.py --dry-run`. Der echte Versand mit demselben
API-Aufruf lief am selben Tag mit HTTP 201 und „delivered“.
Am 02.11.2026 zusätzlich getestet: Zeitstempel nach Fensterende (QA-Fehler), Erweitert-Regel
mit und ohne `window_extended`, Bluesky-/X-/HN-Platzhalter mit `refresh_social.py`,
`send_mail.py --check` und `--dry-run` mit Kontingent-Anzeige, `mail_history.py recent`,
`browse.js heise` und der Text-Rückfall von `batchmeta.js` (Phoronix, Security Affairs).
Am 22.12.2026 neues Layout: `tests/render_test.py` (alle Regeln oben, altes und neues Beispiel),
Darstellung in Chromium bei 740 und 390 px, mit und ohne Bilder. Am selben Tag Fensterregel,
Nachtrag und Anhang: `tests/history_test.py`, `window` und `recent` gegen die echte Historie,
`send_mail.py --dry-run` mit PDF und Zweitmail-Sperre. Versand über Google: Apps Script gegen nachgebaute
Google-Dienste, Versandlogik mit simulierten Störungen; den Versand über das echte Google-Konto hat der Nutzer
am 23.12.2026 als funktionierend bestätigt.
Am 23.12.2026 Fotos: `tests/photos_test.py`, Suche und Übernahme gegen Wikimedia, jedes Bibliotheksfoto einzeln
angesehen, Darstellung in Chromium bei 740 und 390 px. Noch nicht geprüft: die Fotos in einem echten Outlook.

## Quellenstatus (Stand 22.12.2026)

Am 22.12.2026 geprüft: alle Feeds in `config/`, Reddit und das heise-Forum. Die übrigen Angaben
stammen vom 01.11. und 02.11.2026.

**Funktionieren:** alle Feeds in `config/` (am 22.12. alle erreichbar), darunter neu zwei des BSI
(Presse- und Kurzmitteilungen, IT-Sicherheitsmitteilungen; in `config/feeds_security.txt`),
Hacker-News-APIs, Reddit im Browser (`browse.js reddit` mit `/r/<sub>/top/?t=day`, `/r/<sub>/new/`
oder einer Thread-URL), fxtwitter-API, Bluesky über `api.bsky.app` (Suche,
`getProfile`, `getPosts`), Yonhap, The Star (Reuters-Spiegelung), GitHub-Webseiten im
Browser, Brevo-API (Versand, Events, Historie, Kontingent), lore.kernel.org (Atom-Suche, z. B.
`https://lore.kernel.org/lkml/?q=f%3Atorvalds+d%3A20261101..20261102&x=A`, und `/raw`-Mails),
WordPress-API für wordpress.com-Blogs (`https://public-api.wordpress.com/rest/v1.1/sites/<blog>/posts/`),
Hugging-Face-API (`https://huggingface.co/api/models/<owner>/<repo>` mit `createdAt`),
Wikipedia- und Wikimedia-Commons-API samt Vorschaubildern (für `photos.py`, geprüft am 23.12.2026).

**Ausgefallen, seit mehreren Läufen (Stand 22.12.2026):**
- **Reddit-RSS:** `/r/<sub>/new.rss` und `/r/<sub>/top/.rss?t=day` liefern HTTP 404. Reddit geht nur
  noch über den Browser.
- **heise-Forum:** `browse.js heise` ist derzeit ohne Ergebnis (`threads` leer), weil heise `/forum/` mit
  HTTP 403 („Request blocked“) beantwortet. Artikel und Feeds gehen weiter. Die Sperre kommt von heise, nicht
  vom Agent-Proxy, und greift mit und ohne den User-Agent aus `common.js`; im Skript ist nichts zu reparieren.
  Sperre nicht umgehen, das deutsche Stimmungsbild stattdessen über r/de und r/de_EDV holen.

**Wackelig:** ZDNet-RSS (01.11. ok, 02.11. HTTP 403, 22.12. ok); heise.de- und 404media.co-Artikelseiten
im Browser gelegentlich Verbindungsabbruch (die Feeds gehen); Handelsblatt-Artikel wechseln
im Tagesverlauf Titel und Aufbau.

**Fotoquellen (Stand 23.12.2026):** Wikimedia begrenzt Anfragen je Adresse (HTTP 429, meist bis 65 s Wartezeit), und
die Volltextsuche meldet oft „too busy“; `photos.py` wartet und nutzt deshalb zuerst die Bilder der Wikipedia-Artikel.
Openverse ist ohne Registrierung stark gedrosselt.

**Gesperrt oder nicht auswertbar:** reuters.com, cnbc.com, axios.com, telegraph.co.uk (Akamai),
coindesk.com (Vercel), wsj.com, seekingalpha.com, dealroom.co, mixed-news.com, cbs19.tv,
help.openai.com und openai.com/index/* (Cloudflare), bloomberg.com-Artikelseiten
(Bot-Check 403; das Bloomberg-RSS geht), GitHub-API und github.com-Atom-Feeds
(Proxy-Policy), public.api.bsky.app (403), dvz.de-RSS (404), group.dhl.com-Presse-RSS (Timeout);
seit 02.11. zusätzlich: terrytao.wordpress.com im Browser (Bot-Check; WordPress-API nutzen),
labs.cloudsecurityalliance.org und restofworld.org (Bot-Check), golem.de-Artikelseiten
(Einwilligungsseite; Teaser aus dem Feed nutzen), deutschlandfunk.de und zeit.de (Artikeltext
nicht extrahierbar), kep-aktuell.de-RSS (502). Für die Bundesnetzagentur ist noch kein
funktionierender Feed bekannt.

## Stolpersteine

- **Google News:** pubDate ist kein Beleg. Am 01.11.2026 kamen Archivartikel mit aktuellem
  Datum (ABC vom 13.04., Stocktwits vom 22.07., Reuters-Archiv).
- **Techmeme:** spült am Wochenende Tage alte Meldungen hoch; das Datum steht oft in der
  Original-URL (`/2026/10/29/`). Rund um die US-Zeitumstellung können Offsets falsch sein.
- **Hersteller-Research kommt verspätet in den Medien an:** Am 02.11.2026 liefen ein
  Unit-42-Bericht vom 15.10., eine Chainalysis-Stellungnahme vom 30.10. und ein
  CrowdStrike-Befund vom 29.10. als „neu“. Datum immer im Blog des Herstellers prüfen.
- **Gastbeiträge:** Blog-Inhaber ist nicht gleich Autor (02.11.: Frank Calegari auf Terence
  Taos Blog). Autor im Beitrag bzw. in der WordPress-API prüfen.
- **Reddit 429** ist ein Rate-Limit der geteilten IP, kein Block: 20–30 s warten. Bei HTTP 404 vom RSS hilft
  Warten nicht, dann den Browser nutzen.
- **Reddit im Browser** filtert nicht nach dem Fenster: `created` (UTC) selbst prüfen. `/new/` liefert höchstens
  rund 50 Posts, am 22.12.2026 waren das bei r/ClaudeAI nur die letzten 4 h, bei r/OpenAI und r/LocalLLaMA
  10 bis 11 h. Für das ganze Fenster `top/?t=day` nehmen, bei erweitertem Fenster zusätzlich `top/?t=week`.
- **BSI-Feeds:** Überarbeitete Mitteilungen tragen das Datum der neuen Fassung (Titel ab „Version 1.1“ oder
  „Update“ im Text; so steht die Pressemitteilung vom 13.10.2026 mit dem 03.11. im Feed). Vor der Aufnahme
  prüfen, was daran neu ist.
- **Bluesky:** `getPosts` braucht DIDs; mit Handles in `at://`-URIs kommt HTTP 500.
  `refresh_social.py` löst Handles per `getProfile` auf.
- **heise-Forum** (derzeit gesperrt, siehe Quellenstatus): `data-mysql-beautify-date` ist UTC, das
  `title`-Attribut Ortszeit. Autorennamen nicht ins Briefing übernehmen (`browse.js heise` gibt sie nicht aus).
- **Brevo-Events hängen manchmal hinterher:** Am 02.11.2026 war die Mail nach 3 s zugestellt,
  die Events-API zeigte „delivered“ aber erst nach ~22 min (am 01.11. nach ~60 s). Nach
  HTTP 201 nie erneut senden; das Tageskontingent unter `/v3/account` sinkt schon mit der
  Annahme. Mit `send_mail.py --check` später weiterprüfen.
- **Proxy-Status:** `recentRelayFailures` kann harmlose Einträge von eingebetteten
  Seitenressourcen enthalten (Plain-HTTP-Requests, Werbe-Hosts).
- **Brevo** schreibt den Gmail-Absender in der Historie auf `…@<id>.brevosend.com` um. Das ist erwartet.
- **Zweiter Lauf am selben Tag** wird ein Nachtrag (siehe oben). Die Historie von Brevo kann einige
  Minuten hinterherhängen: Kurz nach einem Versand sieht `window` die Mail unter Umständen noch nicht.
- **Mailgröße:** Mit acht Fotos und PDF hat die ganze Mail rund 1,1 MB, ohne Fotos 0,5 MB. Kennt das Google-Skript noch
  keine JPEG-Bilder (Fassung 1), wandelt `send_mail.py` die Fotos in PNG um, dann sind es rund 1,6 MB. Gmail kürzt
  die Anzeige von HTML über ~102 KB, Outlook nicht.

## Sicherheit

- Schlüssel werden nur aus `GOOGLE_MAIL_KEY` und `BREVO_API_KEY` gelesen und nie ausgegeben oder gespeichert.
- Das Google-Skript kann nur an seine fest eingetragene Adresse senden und seine eigene Tabelle lesen. Das
  Postfach kann es nicht lesen; die Routine bekommt keinen Zugang zum Google-Konto.
- Chromium vertraut per SPKI-Pin gezielt nur der Agent-Proxy-CA. Niemals
  `--ignore-certificate-errors` verwenden und niemals `HTTPS_PROXY` entfernen.
- Kein SMTP: Die Ports sind im Container gesperrt, versendet wird nur über die HTTPS-API.
- Arbeitsdateien liegen in `out/` und `.runtime/` (per `.gitignore` ausgeschlossen) und werden
  nie committet; sie enthalten heruntergeladene Fremdinhalte und die Versand-Historie.
