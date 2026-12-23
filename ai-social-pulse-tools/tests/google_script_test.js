// Prüft google/Code.gs ohne Google-Konto: Die benutzten Google-Dienste sind hier nachgebaut.
//   node tests/google_script_test.js      Exit-Code 0 = alles bestanden
'use strict';
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const SOURCE = fs.readFileSync(path.join(__dirname, '..', 'google', 'Code.gs'), 'utf8');
const TO = 'empfang@example.org';
let passed = 0; const failed = [];
const check = (name, got, want = true) => { if (JSON.stringify(got) === JSON.stringify(want)) passed++; else failed.push(`${name}: erwartet ${JSON.stringify(want)}, erhalten ${JSON.stringify(got)}`); };

function world({ address = TO, quota = 100 } = {}) {
  const w = { mails: [], rows: [], log: [], props: {}, quota, fail: null, locked: 0 };
  const range = (r, c, nr, nc) => ({
    setNumberFormat() { return this; }, setFontWeight() { return this; },
    setValues(v) { v.forEach((row, i) => { w.rows[r - 1 + i] = row.slice(); }); return this; },
    setValue(v) { w.rows[r - 1][c - 1] = v; return this; },
    getValues: () => Array.from({ length: nr }, (_, i) => Array.from({ length: nc }, (_, k) => (w.rows[r - 1 + i] || [])[c - 1 + k] ?? '')),
  });
  const sheet = { getMaxRows: () => 1000, getLastRow: () => w.rows.length, getRange: (r, c, nr = 1, nc = 1) => range(r, c, nr, nc), setFrozenRows() {},
    appendRow(v) { if (v.some(x => String(x).length > 50000)) throw new Error('Zelle zu groß'); w.rows.push(v.slice()); } };
  const file = { getSheetByName: () => (w.sheet ? sheet : null), insertSheet() { w.sheet = true; return sheet; } };
  const blob = (data, type, name) => ({ type, name, bytes: Buffer.isBuffer(data) ? data : Buffer.from(String(data), 'utf8'), getBytes() { return this.bytes; } });
  let n = 0;
  const ctx = vm.createContext({
    console: { log: t => w.log.push(t) }, JSON, Math, Object, String, Date, RegExp, Error,
    SpreadsheetApp: { getActiveSpreadsheet: () => file, flush() {} },
    MailApp: { getRemainingDailyQuota: () => w.quota, sendEmail(m) { if (w.fail) throw new Error(w.fail); w.mails.push(m); w.quota--; } },
    LockService: { getScriptLock: () => ({ waitLock() { if (w.locked) throw new Error('gesperrt'); w.locked = 1; }, releaseLock() { w.locked = 0; } }) },
    PropertiesService: { getScriptProperties: () => ({ getProperty: k => w.props[k] ?? null, setProperty(k, v) { w.props[k] = v; } }) },
    Utilities: { newBlob: blob, base64Decode: t => Buffer.from(t, 'base64'), getUuid: () => `0000000${++n}-aaaa-bbbb-cccc-0123456789ab`,
      formatDate: d => d.toISOString().slice(0, 10) },
    ContentService: { MimeType: { JSON: 'json' }, createTextOutput: t => ({ text: t, setMimeType() { return this; } }) },
  });
  vm.runInContext(SOURCE.replace("'HIER-ADRESSE-EINTRAGEN'", JSON.stringify(address)), ctx);
  w.run = name => vm.runInContext(`${name}()`, ctx);
  w.post = body => JSON.parse(ctx.doPost({ postData: { contents: typeof body === 'string' ? body : JSON.stringify(body) } }).text);
  return w;
}
const id = c => c.repeat(32);
const PNG = Buffer.from([0x89, 0x50, 0x4e, 0x47, 1, 2, 3]).toString('base64');
const mail = (w, over = {}) => ({ schluessel: w.props.SCHLUESSEL, aktion: 'senden', empfaenger: TO, kennung: id('a'), betreff: 'AI Social Pulse – Dein KI-Briefing für den 22.12.2026: X',
  html: '<p>Hallo <img src="cid:motiv-chip"></p>', text: 'Hallo', ausgabe: 'briefing', redaktionsschluss_utc: '2026-12-22T11:55:54Z',
  bilder: [{ cid: 'motiv-chip', name: 'chip.png', daten: PNG }], anhaenge: [{ name: 'Anhang.pdf', daten: Buffer.from('%PDF-x').toString('base64') }], ...over });

// Einrichtung
let error = ''; try { world({ address: 'HIER-ADRESSE-EINTRAGEN' }).run('einrichten'); } catch (e) { error = e.message; }
check('ohne Adresse klare Fehlermeldung', /EMPFAENGER/.test(error));
let w = world(); w.run('einrichten');
check('Schlüssel erzeugt und angezeigt', w.props.SCHLUESSEL.length === 64 && w.log.some(l => l.includes(w.props.SCHLUESSEL)));
const first = w.props.SCHLUESSEL; w.run('einrichten'); check('zweites Einrichten behält den Schlüssel', w.props.SCHLUESSEL, first);
check('Archiv mit Kopfzeile', w.rows[0][0], 'Gesendet (UTC)');
w.run('testmail'); check('Testmail mit eingebettetem PNG', w.mails[0].to === TO && w.mails[0].inlineImages.test.bytes.subarray(1, 4).toString() === 'PNG' && w.mails[0].htmlBody.includes('cid:test'));

// Zugriffsschutz
w = world(); w.run('einrichten');
check('falscher Schlüssel', w.post(mail(w, { schluessel: 'x' })).gesendet, false);
check('ohne Schlüssel', w.post({ aktion: 'liste' }).fehler, 'Schlüssel falsch');
check('kaputte Anfrage', w.post('kein json').ok, false);
check('unbekannte Aktion', [w.post(mail(w, { aktion: 'loeschen' })).ok, w.post(mail(w, { aktion: 'constructor' })).ok], [false, false]);
check('fremder Empfänger', w.post(mail(w, { empfaenger: 'fremd@example.org' })).gesendet, false);
check('fremder Betreff', w.post(mail(w, { betreff: 'Rechnung' })).gesendet, false);
check('zu großer Mailtext', w.post(mail(w, { html: 'ä'.repeat(103000) })).gesendet, false);
check('bis hier ging keine Mail hinaus', w.mails.length, 0);

// Versand
let r = w.post(mail(w));
check('Versand angenommen', [r.ok, r.rest_heute, w.mails.length], [true, 99, 1]);
const m = w.mails[0];
check('Mail vollständig', [m.to, m.name, Object.keys(m.inlineImages), m.attachments[0].name, m.attachments[0].type], [TO, 'AI Social Pulse', ['motiv-chip'], 'Anhang.pdf', 'application/pdf']);
const kinds = types => { const v = world(); v.run('einrichten'); v.post(mail(v, { bilder: types.map((typ, i) => ({ cid: `foto-${i}`, name: `${i}.jpg`, typ, daten: PNG })) })); return Object.values(v.mails[0].inlineImages).map(b => b.type); };
check('Foto als JPEG, unbekannte Typen nie übernommen', kinds(['image/jpeg', 'image/png', undefined, 'text/html', 'image/svg+xml']), ['image/jpeg', 'image/png', 'image/png', 'image/png', 'image/png']);
r = w.post(mail(w)); check('dieselbe Mail nie doppelt', [r.ok, r.doppelt, w.mails.length], [true, true, 1]);
check('Status nennt die Fassung des Skripts', w.post({ schluessel: w.props.SCHLUESSEL, aktion: 'status' }).version, 2);
check('Status', (({ gefunden, status }) => [gefunden, status])(w.post({ schluessel: first && w.props.SCHLUESSEL, aktion: 'status', kennung: id('a') })), [true, 'gesendet']);

// Fehler beim Senden
w.fail = 'Limit Exceeded: Email Body Size.'; r = w.post(mail(w, { kennung: id('b') })); check('klare Ablehnung: nicht gesendet', [r.ok, r.gesendet], [false, false]);
w.fail = null; r = w.post(mail(w, { kennung: id('b') })); check('danach klappt derselbe Versand', [r.ok, w.mails.length], [true, 2]);
w.fail = 'Der Dienst wurde an einem Tag zu oft aufgerufen: email.'; check('deutsche Meldung erkannt', w.post(mail(w, { kennung: id('c') })).gesendet, false);
w.fail = 'Serverfehler, bitte warten.'; r = w.post(mail(w, { kennung: id('d') })); check('unklarer Fehler wird so gemeldet', [r.ok, r.unklar], [false, true]);
w.fail = null; r = w.post(mail(w, { kennung: id('d') })); check('nach unklarem Fehler kein zweiter Versand', [r.unklar, w.mails.length], [true, 2]);
check('Sperre wieder frei', w.locked, 0);

// Wechsel zur Reserve
const block = k => w.post({ schluessel: w.props.SCHLUESSEL, aktion: 'sperren', kennung: id(k), betreff: 'X' });
check('Sperren einer nie gesendeten Mail', (({ ok, gesendet }) => [ok, gesendet])(block('9')), [true, false]);
r = w.post(mail(w, { kennung: id('9') })); check('verspätete Anfrage sendet nicht mehr', [r.gesendet, w.mails.length], [false, 2]);
check('Sperren meldet, wenn schon gesendet', (({ ok, gesendet }) => [ok, gesendet])(block('a')), [true, true]);
check('Sperren bei unklarem Versuch', [block('d').ok, block('d').unklar], [false, true]);

// Archiv
const long = '😀'.repeat(22499) + 'x' + '😀'.repeat(20000) + '=1+1';
w.post(mail(w, { kennung: id('e'), text: long })); w.post(mail(w, { kennung: id('f'), test: true, betreff: 'AI Social Pulse – Test: Layout' }));
const list = w.post({ schluessel: w.props.SCHLUESSEL, aktion: 'liste' }).mails;
check('Liste ohne Tests und Fehlversuche', list.map(x => x.kennung[0]).join(''), 'abe');
check('Redaktionsschluss im Archiv', list[0].redaktionsschluss_utc, '2026-12-22T11:55:54Z');
check('langer Text kommt unverändert zurück', w.post({ schluessel: w.props.SCHLUESSEL, aktion: 'texte', kennungen: [id('e')] }).texte[id('e')] === long);
w.post(mail(w, { kennung: id('1') })); check('Tagesgrenze', w.post(mail(w, { kennung: id('2') })).fehler, 'Tagesgrenze des Skripts erreicht');
w = world({ quota: 0 }); w.run('einrichten'); check('Google-Kontingent leer', w.post(mail(w)).gesendet, false);

console.log(`${passed} bestanden, ${failed.length} fehlgeschlagen`); failed.forEach(f => console.log('FEHLER', f)); process.exit(failed.length ? 1 : 0);
