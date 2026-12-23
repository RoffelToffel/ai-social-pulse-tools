# Versand über dein Gmail-Konto einrichten

Dauert etwa zehn Minuten und ist nur einmal nötig. Du brauchst einen Browser, in dem du mit dem
Google-Konto angemeldet bist, das die Mails verschicken soll. Am saubersten ist ein eigenes Konto nur
fürs Briefing, dein bestehendes geht aber auch.

## 1. Tabelle und Skript anlegen
1. Öffne <https://sheets.new> und nenne die neue Tabelle „AI Social Pulse Archiv“.
2. Klicke auf **Erweiterungen → Apps Script**.
3. Lösche den vorhandenen Inhalt und füge den kompletten Inhalt von `google/Code.gs` ein.
4. Trage oben bei `EMPFAENGER` die Adresse ein, die das Briefing bekommen soll, und speichere.
   Es muss dieselbe Adresse sein wie `BRIEFING_TO` in der Umgebung der Routine.

## 2. Einmal ausführen und erlauben
1. Wähle oben in der Leiste die Funktion **einrichten** und klicke auf **Ausführen**.
2. Google fragt nach Berechtigungen und warnt, dass die App nicht überprüft ist. Das ist bei eigenen
   Skripten normal: **Erweitert → Zu … (unsicher)**.
3. Es dürfen nur zwei Berechtigungen erscheinen: E-Mails in deinem Namen senden und die Tabelle nutzen, in
   der das Skript steckt. Steht dort mehr, etwa Zugriff auf Gmail oder alle Tabellen, brich ab.
4. Unten im Ausführungsprotokoll steht jetzt dein **Schlüssel**. Kopiere ihn. Er ist wie ein Passwort:
   nicht in Chats, Mails oder ins Repo schreiben.

## 3. Bild-Test
Wähle die Funktion **testmail** und klicke auf **Ausführen**. Siehst du in Outlook die Pakete auf dem Band,
ohne etwas anzuklicken, funktionieren eingebettete Bilder. Schau auch im Junk-Ordner nach.

## 4. Als Web-App bereitstellen
1. **Bereitstellen → Neue Bereitstellung**, über das Zahnrad den Typ **Web-App** wählen.
2. **Ausführen als:** Ich. **Zugriff:** Jeder. (Ohne den Schlüssel kann trotzdem niemand etwas auslösen.)
3. **Bereitstellen** und die Adresse kopieren. Sie endet auf `/exec`.

## 5. In die Umgebung der Routine eintragen
Dort, wo schon `BREVO_API_KEY` steht, zwei Variablen ergänzen:

```
GOOGLE_MAIL_URL=<die Adresse, die auf /exec endet>
GOOGLE_MAIL_KEY=<der Schlüssel aus Schritt 2>
```

Alle Brevo-Variablen bleiben stehen, denn Brevo ist die Reserve. Die Änderung gilt ab der nächsten Sitzung.
Zum Prüfen reicht dort der Satz: „Prüfe den Google-Versand und schick mir eine Testmail im neuen Layout.“

## Später
- **Neuer Schlüssel:** Funktion `neuerSchluessel` ausführen und den Wert in der Umgebung ersetzen.
- **Neue Fassung des Skripts:** Code ersetzen, Adresse wieder eintragen, dann **Bereitstellen →
  Bereitstellungen verwalten → Bearbeiten → Version: Neue Version**. Adresse und Schlüssel bleiben gleich.
  - Fassung 2 (23.12.2026) nimmt Fotos als JPEG an. Mit Fassung 1 klappt der Versand auch, die Mail ist dann nur rund
    ein halbes Megabyte größer.
- **Abschalten:** Die beiden Variablen löschen. Dann läuft alles wieder über Brevo.

## Was das Skript kann und was nicht
Es sendet nur an die eingetragene Adresse, höchstens sechs Mails am Tag, und nur mit dem Betreff „AI Social
Pulse – …“. Jede Ausgabe legt es als Zeile in der Tabelle ab; daraus liest der nächste Lauf, was schon berichtet
wurde. Dein Postfach kann es nicht lesen. Deshalb kann es auch nicht melden, ob eine Mail zurückkam: Solche
Meldungen landen im Posteingang des Google-Kontos.
