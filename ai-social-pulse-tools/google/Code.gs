/**
 * AI Social Pulse: Versand über dein eigenes Gmail-Konto.
 *
 * Dieses Skript kann genau zwei Dinge:
 *   1. eine Mail an die unten fest eingetragene Adresse schicken,
 *   2. die Tabelle lesen und schreiben, in der es steckt (das Archiv).
 * Dein Postfach kann es nicht lesen. Einrichtung Schritt für Schritt: ANLEITUNG.md
 *
 * @OnlyCurrentDoc
 */

// ▼▼▼ Hier deine Empfängeradresse eintragen ▼▼▼
const EMPFAENGER = 'HIER-ADRESSE-EINTRAGEN';
// ▲▲▲ Sonst muss nichts geändert werden ▲▲▲

const MARKE = 'AI Social Pulse';
const MAX_MAILS_PRO_TAG = 6;            // Schutz, falls der Schlüssel in falsche Hände gerät
const MAX_HTML_BYTES = 200 * 1024;      // Grenze von Google für den Mailtext
const VERSION = 2;                      // 2: Fotos als JPEG
const BILDTYPEN = ['image/png', 'image/jpeg', 'image/gif'];
const ZELLE = 45000;                    // eine Tabellenzelle fasst höchstens 50.000 Zeichen
const KOPF = ['Gesendet (UTC)', 'Betreff', 'Ausgabe', 'Redaktionsschluss (UTC)', 'Status', 'Kennung', 'Text 1', 'Text 2', 'Text 3', 'Text 4'];

/** Einmal ausführen: legt das Archiv an und zeigt den Schlüssel im Ausführungsprotokoll. */
function einrichten() {
  if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(EMPFAENGER)) throw new Error('Bitte zuerst oben bei EMPFAENGER deine Adresse eintragen und speichern.');
  archiv_();
  const speicher = PropertiesService.getScriptProperties();
  if (!speicher.getProperty('SCHLUESSEL')) neuerSchluessel();
  console.log('Fertig. Schlüssel (GOOGLE_MAIL_KEY): ' + speicher.getProperty('SCHLUESSEL'));
  console.log('Mails, die heute noch möglich sind: ' + MailApp.getRemainingDailyQuota());
}

/** Erzeugt einen neuen Schlüssel; der alte gilt danach nicht mehr. */
function neuerSchluessel() {
  const schluessel = (Utilities.getUuid() + Utilities.getUuid()).replace(/-/g, '');
  PropertiesService.getScriptProperties().setProperty('SCHLUESSEL', schluessel);
  console.log('Neuer Schlüssel (GOOGLE_MAIL_KEY): ' + schluessel);
}

/** Schickt eine kleine Testmail mit eingebettetem Bild. */
function testmail() {
  MailApp.sendEmail({
    to: EMPFAENGER, name: MARKE, subject: MARKE + ' – Test: Siehst du das Bild sofort?',
    body: 'Diese Testmail enthält ein eingebettetes Bild. Du siehst gerade die Textfassung.',
    htmlBody: '<p style="font-family:Segoe UI,Arial,sans-serif;font-size:15px;color:#12283c">Wenn du hier Pakete auf einem Band siehst, ohne etwas anzuklicken, funktioniert der Versand mit eingebetteten Bildern.</p>'
      + '<img src="cid:test" width="474" height="126" alt="Pakete auf einem Band">',
    inlineImages: { test: Utilities.newBlob(Utilities.base64Decode(TESTBILD), 'image/png', 'test.png') },
  });
  console.log('Testmail verschickt an ' + EMPFAENGER);
}

/** Aufruf im Browser: zeigt nur, dass der Dienst läuft. */
function doGet() {
  return antwort_({ ok: true, dienst: MARKE });
}

/** Aufruf durch die Routine. Ohne richtigen Schlüssel passiert nichts. */
function doPost(e) {
  let anfrage;
  try {
    anfrage = JSON.parse(e.postData.contents);
  } catch (fehler) {
    return antwort_({ ok: false, gesendet: false, fehler: 'Anfrage nicht lesbar' });
  }
  const schluessel = PropertiesService.getScriptProperties().getProperty('SCHLUESSEL');
  if (!schluessel || anfrage.schluessel !== schluessel) return antwort_({ ok: false, gesendet: false, fehler: 'Schlüssel falsch' });
  const aktionen = { senden: senden_, sperren: sperren_, status: status_, liste: liste_, texte: texte_ };
  if (!Object.prototype.hasOwnProperty.call(aktionen, anfrage.aktion)) return antwort_({ ok: false, gesendet: false, fehler: 'Unbekannte Aktion' });
  try {
    return antwort_(aktionen[anfrage.aktion](anfrage));
  } catch (fehler) {
    return antwort_({ ok: false, unklar: anfrage.aktion === 'senden', fehler: String(fehler.message || fehler) });
  }
}

function senden_(a) {
  const nein = text => ({ ok: false, gesendet: false, fehler: text });
  if (String(a.empfaenger).toLowerCase() !== EMPFAENGER.toLowerCase()) return nein('Im Skript steht ein anderer Empfänger');
  if (typeof a.betreff !== 'string' || a.betreff.indexOf(MARKE + ' – ') !== 0) return nein('Betreff beginnt nicht mit der Marke');
  if (!/^[0-9a-f]{32}$/.test(a.kennung || '')) return nein('Kennung fehlt');
  if (Utilities.newBlob(a.html || '').getBytes().length > MAX_HTML_BYTES) return nein('Mailtext ist größer als 200 KB');

  const sperre = LockService.getScriptLock();
  sperre.waitLock(30000);
  try {
    const blatt = archiv_();
    const frueher = zeile_(blatt, a.kennung);
    if (frueher && frueher.status.indexOf('gesperrt') === 0) return nein('Kennung ist gesperrt, die Reserve hat übernommen');
    if (frueher && frueher.status.indexOf('nicht gesendet') !== 0) {
      // Dieselbe Mail wurde schon angenommen (oder ihr Versand brach unklar ab): nie doppelt senden
      return frueher.status === 'wird gesendet' ? { ok: false, unklar: true, fehler: 'Früherer Versuch ohne klares Ergebnis' }
        : { ok: true, doppelt: true, gesendet_utc: frueher.gesendet_utc };
    }
    const heute = Utilities.formatDate(new Date(), 'UTC', 'yyyy-MM-dd');
    if (letzte_(blatt, 50).filter(z => z.gesendet_utc.indexOf(heute) === 0 && /^(Test |wird )?gesendet$/.test(z.status)).length >= MAX_MAILS_PRO_TAG) return nein('Tagesgrenze des Skripts erreicht');
    if (MailApp.getRemainingDailyQuota() < 1) return nein('Tageskontingent von Google aufgebraucht');

    const jetzt = new Date().toISOString();
    const texte = a.test ? [] : stuecke_(a.text || '');
    blatt.appendRow([jetzt, a.betreff, a.ausgabe || 'briefing', a.redaktionsschluss_utc || '', 'wird gesendet', a.kennung].concat(texte));
    const nr = blatt.getLastRow();
    SpreadsheetApp.flush();
    const bilder = {};
    (a.bilder || []).forEach(b => { bilder[b.cid] = Utilities.newBlob(Utilities.base64Decode(b.daten), BILDTYPEN.indexOf(b.typ) >= 0 ? b.typ : 'image/png', b.name); });
    try {
      MailApp.sendEmail({
        to: EMPFAENGER, name: MARKE, subject: a.betreff, body: a.text, htmlBody: a.html, inlineImages: bilder,
        attachments: (a.anhaenge || []).map(x => Utilities.newBlob(Utilities.base64Decode(x.daten), 'application/pdf', x.name)),
      });
    } catch (fehler) {
      const text = String(fehler.message || fehler);
      // Grenzen und ungültige Angaben prüft Google vor dem Versand; bei anderen Fehlern ist offen, ob die Mail hinausging
      if (!/limit|exceed|too many|invalid|quota|grenz|überschritten|zu oft|ungültig/i.test(text)) return { ok: false, unklar: true, fehler: text };
      blatt.getRange(nr, 5).setValue('nicht gesendet: ' + text);
      return nein(text);
    }
    blatt.getRange(nr, 5).setValue(a.test ? 'Test gesendet' : 'gesendet');
    SpreadsheetApp.flush();
    return { ok: true, gesendet_utc: jetzt, rest_heute: MailApp.getRemainingDailyQuota() };
  } finally {
    sperre.releaseLock();
  }
}

/** Vor dem Wechsel zur Reserve: Danach sendet das Skript diese Mail nicht mehr, auch nicht bei einer verspäteten Anfrage. */
function sperren_(a) {
  if (!/^[0-9a-f]{32}$/.test(a.kennung || '')) return { ok: false, fehler: 'Kennung fehlt' };
  const sperre = LockService.getScriptLock();
  sperre.waitLock(30000);
  try {
    const blatt = archiv_(), z = zeile_(blatt, a.kennung);
    if (z && z.status === 'wird gesendet') return { ok: false, unklar: true, fehler: 'Früherer Versuch ohne klares Ergebnis' };
    if (z && /^(Test )?gesendet$/.test(z.status)) return { ok: true, gesendet: true, gesendet_utc: z.gesendet_utc };
    blatt.appendRow([new Date().toISOString(), String(a.betreff || ''), '', '', 'gesperrt (Reserve)', a.kennung]);
    SpreadsheetApp.flush();
    return { ok: true, gesendet: false };
  } finally {
    sperre.releaseLock();
  }
}

/** Wurde eine bestimmte Mail gesendet? Ohne Kennung nur: Ist alles bereit? */
function status_(a) {
  const z = a.kennung ? zeile_(archiv_(), a.kennung) : null;
  return { ok: true, version: VERSION, gefunden: !!z, status: z ? z.status : '', gesendet_utc: z ? z.gesendet_utc : '', rest_heute: MailApp.getRemainingDailyQuota() };
}

/** Die letzten Ausgaben ohne Text, Tests ausgenommen. */
function liste_() {
  return { ok: true, mails: letzte_(archiv_(), 60).filter(z => z.status === 'gesendet').map(z => ({ kennung: z.kennung, gesendet_utc: z.gesendet_utc, betreff: z.betreff, ausgabe: z.ausgabe, redaktionsschluss_utc: z.redaktionsschluss_utc })) };
}

/** Texte bestimmter Ausgaben (für den Abgleich der nächsten Tage). */
function texte_(a) {
  const blatt = archiv_(), texte = {};
  (a.kennungen || []).slice(0, 30).forEach(k => {
    const z = zeile_(blatt, k);
    if (z && z.status === 'gesendet') texte[k] = blatt.getRange(z.nr, 7, 1, 4).getValues()[0].map(t => String(t).slice(1)).join('');
  });
  return { ok: true, texte: texte };
}

// ---------------------------------------------------------------- Archiv
function archiv_() {
  const datei = SpreadsheetApp.getActiveSpreadsheet();
  let blatt = datei.getSheetByName('Archiv');
  if (!blatt) {
    blatt = datei.insertSheet('Archiv');
    blatt.getRange(1, 1, blatt.getMaxRows(), KOPF.length).setNumberFormat('@');   // alles als reiner Text
    blatt.getRange(1, 1, 1, KOPF.length).setValues([KOPF]).setFontWeight('bold');
    blatt.setFrozenRows(1);
  }
  return blatt;
}

function letzte_(blatt, anzahl) {
  const ende = blatt.getLastRow(), start = Math.max(2, ende - anzahl + 1);
  if (ende < 2) return [];
  const zeit = w => (w instanceof Date ? w.toISOString() : String(w));
  return blatt.getRange(start, 1, ende - start + 1, 6).getValues().map((w, i) => ({
    nr: start + i, gesendet_utc: zeit(w[0]), betreff: String(w[1]), ausgabe: String(w[2]), redaktionsschluss_utc: zeit(w[3]), status: String(w[4]), kennung: String(w[5]),
  }));
}

function zeile_(blatt, kennung) {
  return letzte_(blatt, 200).filter(z => z.kennung === kennung).pop() || null;
}

/** Text in Zellen aufteilen. Das Zeichen | davor verhindert, dass Google ihn als Formel oder Datum deutet. */
function stuecke_(text) {
  const teile = [];
  for (let i = 0; i < text.length && teile.length < 4;) {
    let ende = Math.min(i + ZELLE, text.length);
    if (ende < text.length && /[\uD800-\uDBFF]/.test(text[ende - 1])) ende--;   // Emoji nicht zerteilen
    teile.push('|' + text.slice(i, ende));
    i = ende;
  }
  return teile;
}

function antwort_(daten) {
  return ContentService.createTextOutput(JSON.stringify(daten)).setMimeType(ContentService.MimeType.JSON);
}

const TESTBILD = [
  'iVBORw0KGgoAAAANSUhEUgAAAdoAAAB+BAMAAABxMM3QAAAAJFBMVEXc6fW0zuZqlLxcjLdNbI02W3sgPlgULEESKD0SKDwSKDsQJTnDIf8YAA',
  'AGC0lEQVR42u2cz28jNRTHvy+pdiWkJnZTcdrtZrMrcViBdlvOSF2QOO0FxL/AH8BfAQc4cKuEQOLCgQP/QCHc0dDuct0mqZAQhzb2bLnwI30c',
  'JjP2TGYySZSkiWMfIv+2Pxm/52ePx3SEDXIVeFpP62k9raf1tJ7W03paT+tpPa2n9bSe1tN6Wk/raT3t/NzWrAW5O/SQAFgPAzvCTdqr9/JiB+',
  'dO0vKjz/Ke7Rt7wkXaq++DPNoX3567SKt7sU/atNd8ozQKgFyE3K6A40pWbFpD4lSunnCC9upOMEGu6jvnLtDyo691OkZ0AexkhIlCoznX2Log',
  'pbNiqwEeGclKuGBL0clk+S6XIrdqur4vY6JeHC0fTJV9KVbY4mgbx9N15C29zrS3j/K6L2HZIrbb+W4JtAvTUq++mK73/S/XmdaYlhO63jrT+r',
  '0LT3tjKz4ukxzpEC1Xy+yBM3KH9upOmT3wdke4QsuPPk+N5OvecHls3Mkn5+tNa7QU9dMzpE5+EtcJndHJr05Kh2n9hXZGbmdd66hNolVrOZI3',
  'zbpYHadms3BIlOyBrCRteDCjhSPX8NnSm8cLsnBWkZa/smb+vgbo/pwsnBXUUnz31LJxNADwnCycZT/bSeYre7Nf9AGAbAunJlx6tn6+9bSe1t',
  'NOpJN3dvyz9bSe1tN62lIn5lnZyp+pmevU4Efy/J0EQBLSGpZSuEpLBwDoCewNmAN3ny0AMG/KSPYzkMu0u81owjuMBPkw9g/jXXu2TdtWIONv',
  'uj+S2cutC7RSZN7M2EbG0Opwh/YAjScZS6P6OGN1uDSS9epYHUugFRskt96W2gBamsDvjJbq8Tj/ktzCd2qOgTaOcXGBdqHfy62n9bSetlhLKc',
  'Oty6wezeWHGtWsJpSI6+a7k/Vh4qnLfN24Zfb+/vmhDKV6aPx/nOYOFVNffobi6fjxu7H3v7qaqA//TtbCwwemkY9NdL/Efk/d78BBTm46MDn4',
  'x6lo7X9yXEfsPkx2oNRaUdJHizOephrLSzkKu0DrYgUPLm+YTm5tFG10Acv1Tw+bVuzNBVP3wcy9IfoUAHZ+0fRh1+i9Gwx+0FtgQ3QEgPe+AV',
  '5PLkpwN1gBgGobwMXjZOpzNlgBhoeAzd6fu0G/BnLXVZ8BuH3rT6Ca2JPuBisAwPsAHiSmuLvB6jMA9Psteu39vxNz3tkgHYGE4obgExGtWxSQ',
  'BIf/jAmSUJCUkyrjRQw3BJ/cVzllARLX1aKaARL9huCeiMtSLcpMIvrEnRsCKvnaXYIKq6K6lhKZVPwqQEeotXfvsY7WZ7Wf8VQDzKdPrTVmnA',
  'r0e629dqOeWsyxJlFrY/deEpRn+3q0LFBr7+7pkbIx3MvwqdJ0GcYtX/5V77cAeqkpiuJXF6jcj3OjWi+qqvabuAgPz1OpqtcS2IpelMcvUYdT',
  'FNXTK9VE3JkBhM2C1CSoxqYWBRkk6dLaTScldGrBfKGTOURjq7AbrEV2eU3Mm7fnaD0GlV1+K7N/pZSG0nlL9rLtnXGretNieTVFlatsBWOaq3',
  'STQUv9bmYA95PPyLjTCcP+6AeD1OmUfkVY7xR9eVfrxEnc6c5GW+90I4VjupqhsJsbO5J1+r36rH//IscmJ9VP0ruK0ecFO3Yy5xyIlCABOTwu',
  'YqdLkBRmC45ktmxcRmQirFiyoqx6TBFKH4AdbWR0szpFG4hB/uYsBYEYZDdTKQjE4JSCICozsK5VDLAdPAewHScFmX8xiO6uM80FVsNRqagGOw',
  'aDwO6hnQHAdlB2ryOf2LSsuR7mDgXNmusqzIkMdawhLGVGqg4FDUaSlB7IoYouHKyHWTUDDEsxsjFRPVYPlT1u2e5AgXQPbznc+BXfUAymv3JQ',
  'ZsVJpJJkpgE5rhPFR9MtLZGR14yKIQEJ2A3n7Z5vB2gBGDxvTkkboGoVoTNg/9JKCvavEcv5/gAUtBKbsbo3oi5M2UzKGeJ6KMD+IF3mOjBVbT',
  '9vBq1aUG0mDeX8rbEYqGlnHFbpIpbhwUpBKzaWCgPaXGc1OkfpYknkpB7NKaWgOfUOkllr1lDaasjv1HhaN9z/ZjJRpCEirRkAAAAASUVORK5C',
  'YII=',
].join('');
