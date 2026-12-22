// Bildmotive für die Themenkarten: SVG hier im Code, PNG (2x) nach assets/motive/.
//   node tools/browser/motive.js            alle Motive neu erzeugen
//   node tools/browser/motive.js chip       nur ein Motiv
//   danach python3 tools/shrink_images.py   verkleinert die PNGs auf rund ein Fünftel
// Stil: dunkles Tintenblau, helle Linien, genau ein orangefarbenes Element = der Kern der Meldung.
// Der Strichcode am unteren Rand greift die orangefarbenen Sortierstriche auf Briefen auf.
// Keine Schrift in den Bildern; den Alternativtext liefert config/images.json.
const fs = require('fs');
const path = require('path');
const { chromium } = require('playwright');

const W = 632, H = 168;
const C = { bg: '#12283c', deep: '#0d1f30', bar: '#1c3a54', line: '#dbe8f4', mid: '#5f8fbb', soft: '#335876', hot: '#ff6a2b', hot2: '#ff9a6b', hot3: '#c9430c' };
const r = (x, y, w, h, f, rx = 0, o = '') => `<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="${rx}" fill="${f}" ${o}/>`;
const c = (x, y, rad, f, o = '') => `<circle cx="${x}" cy="${y}" r="${rad}" fill="${f}" ${o}/>`;
const p = (d, s, w = 3, o = '') => `<path d="${d}" fill="none" stroke="${s}" stroke-width="${w}" stroke-linecap="round" stroke-linejoin="round" ${o}/>`;
const f = (d, fill) => `<path d="${d}" fill="${fill}"/>`;
const range = n => [...Array(n).keys()];
// feste Pseudozufallsfolge, damit jedes Rendern dasselbe Bild ergibt
const rnd = seed => () => (seed = (seed * 16807) % 2147483647) / 2147483647;

function strich(seed) {               // Sortierstriche am unteren Rand
  const q = rnd(seed); let x = 0, s = '';
  while (x < W) { const w = 2 + Math.floor(q() * 3) * 2, h = 6 + Math.floor(q() * 4) * 5; s += r(x, H - h, w, h, C.bar); x += w + 5; }
  return s;
}
function cube(x, y, a, col) {         // isometrischer Karton, x/y = obere Ecke der Vorderkante
  const [t, l, rr] = col; const k = a * 0.5;
  return f(`M${x} ${y} l${a} ${-k} l${-a} ${-k} l${-a} ${k} z`, t) + f(`M${x} ${y} l${-a} ${-k} v${a} l${a} ${k} z`, l) + f(`M${x} ${y} l${a} ${-k} v${a} l${-a} ${k} z`, rr);
}
const BLUE = ['#a9c8e4', '#5f8fbb', '#3f6b93'], HOT = [C.hot2, C.hot, C.hot3];

const M = {
  zugang() {                          // Schlüsselbrett, ein Schlüssel fehlt am Haken
    const key = (x, y, col, rot = 0) => `<g transform="translate(${x} ${y}) rotate(${rot})">${c(0, 14, 11, 'none', `stroke="${col}" stroke-width="5"`)}${p('M0 26 V72 M0 58 h11 M0 70 h15', col, 5)}</g>`;
    let s = r(0, 26, W, 6, C.soft);
    range(12).forEach(i => { const x = 34 + i * 51; s += r(x - 2.5, 30, 5, 12, C.line, 2.5); if (i !== 8) s += key(x, 40, i % 3 === 1 ? C.mid : '#a9c8e4'); });
    return s + key(34 + 8 * 51 + 12, 62, C.hot, 28);
  },
  abschaltung() {                     // gezogener Stecker, Schneekristalle
    const flake = (x, y, a, o) => `<g transform="translate(${x} ${y})" opacity="${o}">${range(3).map(i => `<line x1="${-a}" x2="${a}" y1="0" y2="0" transform="rotate(${i * 60})" stroke="${C.line}" stroke-width="2.4" stroke-linecap="round"/>`).join('')}</g>`;
    let s = [[52, 34, 8, .9], [128, 118, 6, .5], [196, 30, 6, .6], [34, 132, 5, .45], [268, 124, 7, .7], [318, 26, 7, .8], [372, 128, 5, .5], [430, 32, 6, .6], [506, 122, 8, .8], [560, 36, 7, .7], [604, 96, 5, .5]].map(a => flake(...a)).join('');
    s += p('M-10 96 C70 96 90 74 170 78', C.hot, 9);
    s += r(168, 58, 60, 40, C.hot, 9) + r(228, 65, 24, 6, C.line, 2) + r(228, 85, 24, 6, C.line, 2);
    s += r(338, 50, 66, 56, '#5f8fbb', 10) + r(346, 63, 22, 9, C.deep, 3) + r(346, 84, 22, 9, C.deep, 3);
    return s + p('M404 78 C500 78 520 92 645 88', '#5f8fbb', 9);
  },
  lieferkette() {                     // Kartons auf dem Band, einer ist präpariert
    let s = r(0, 128, W, 5, C.soft) + range(16).map(i => c(20 + i * 40, 141, 6, C.soft)).join('');
    range(8).forEach(i => { s += cube(46 + i * 78, 78, 31, i === 5 ? HOT : BLUE); });
    return s + p('M436 62 l9 9 M445 62 l-9 9', '#fff', 3.4);
  },
  uebernahme() {                      // ein Baustein rückt in die Lücke
    let s = '';
    range(4).forEach(y => range(9).forEach(x => { if (!(y === 1 && x >= 7) ) s += r(60 + x * 38, 16 + y * 33, 32, 27, (x * 3 + y * 5) % 7 < 2 ? '#a9c8e4' : (x + y) % 3 ? '#5f8fbb' : '#3f6b93', 4); }));
    s += r(60 + 7 * 38, 49, 70, 27, 'none', 4, `stroke="${C.line}" stroke-width="2" stroke-dasharray="5 5"`);
    s += r(462, 49, 70, 27, C.hot, 4) + p('M452 62.5 H418 M428 54 l-10 8.5 l10 8.5', C.line, 3);
    return s;
  },
  sperre() {                          // Anfragen treffen auf einen Filter, nur wenige kommen durch
    let s = ''; const q = rnd(77);
    range(6).forEach(y => range(13).forEach(x => { const hot = x > 10 && [0, 2, 3, 5].includes(y); s += c(24 + x * 26, 22 + y * 23, 6.5, hot ? C.hot : x > 7 ? '#a9c8e4' : '#5f8fbb'); }));
    s += r(368, 0, 10, H, C.line);
    [1, 4].forEach(y => range(9).forEach(x => { s += c(404 + x * 26, 22 + y * 23, 6.5, '#5f8fbb'); }));
    return s;
  },
  firmware() {                        // Bitmuster, eine Kette fällt unter der Lupe auf
    const q = rnd(4242); let s = '';
    const grid = (x0, y0, n, m, a, g, hot) => range(m).map(y => range(n).map(x => { const on = q() > .52; const h = hot && hot.includes(`${x},${y}`); return h ? r(x0 + x * (a + g), y0 + y * (a + g), a, a, C.hot, 1.5) : r(x0 + x * (a + g), y0 + y * (a + g), a, a, on ? '#47779f' : '#1d3d59', 1.5); }).join('')).join('');
    s += grid(6, 8, 45, 11, 9, 5);
    s += `<defs><clipPath id="l"><circle cx="404" cy="80" r="62"/></clipPath></defs>` + c(404, 80, 62, C.deep) + `<g clip-path="url(#l)">` + grid(338, 14, 7, 7, 15, 5, ['0,5', '1,5', '2,5', '2,4', '3,4', '3,3', '3,2', '4,2', '5,2', '6,2']) + `</g>`;
    return s + c(404, 80, 62, 'none', `stroke="${C.line}" stroke-width="6"`) + p('M450 124 L486 158', C.line, 11);
  },
  chip() {                            // Prozessor, Leitungen enden an einer Grenze
    let s = '';
    range(6).forEach(i => { const y = 34 + i * 20; s += p(`M-5 ${y + (i - 2.5) * 5} H${140 + i * 8} L${186} ${y} H232`, '#5f8fbb', 4); s += p(`M332 ${y} H${470}`, '#5f8fbb', 4) + c(470, y, 5, C.line); });
    s += r(228, 22, 108, 124, C.line, 9) + r(243, 37, 78, 94, C.bg, 5) + r(257, 53, 50, 62, '#5f8fbb', 3);
    range(5).forEach(i => { s += r(246 + i * 16, 10, 6, 14, '#a9c8e4', 1) + r(246 + i * 16, 144, 6, 14, '#a9c8e4', 1); });
    s += r(488, 0, 12, H, C.hot);
    range(6).forEach(i => { s += p(`M520 ${34 + i * 20} H645`, '#294d6b', 4); });
    return s;
  },
  logistik() {                        // Pakete mit Sortierstrichen auf dem Band
    let s = r(0, 126, W, 5, C.soft) + range(16).map(i => c(20 + i * 40, 139, 6, C.soft)).join('');
    const box = (x, w, h, col, tape) => r(x, 126 - h, w, h, col, 3) + r(x + w / 2 - 6, 126 - h, 12, h * .34, tape);
    s += box(28, 92, 66, '#5f8fbb', '#a9c8e4') + box(150, 60, 92, '#a9c8e4', '#5f8fbb') + box(238, 128, 78, '#dbe8f4', '#a9c8e4') + box(394, 78, 54, '#5f8fbb', '#a9c8e4') + box(500, 104, 86, '#3f6b93', '#5f8fbb');
    const q = rnd(99); range(15).forEach(i => { const h = [10, 16, 22][Math.floor(q() * 3)]; s += r(256 + i * 6.4, 116 - h, 3.4, h, C.hot); });
    return s;
  },
  regulierung() {                     // Säulen, eine trägt das neue Gesetz
    let s = f('M70 44 L316 6 L562 44 z', '#5f8fbb') + r(70, 47, 492, 9, '#a9c8e4');
    range(8).forEach(i => { const x = 92 + i * 60; const h = i === 4; s += r(x, 60, 28, 72, h ? C.hot : '#dbe8f4', 1); range(2).forEach(k => { s += r(x + 8 + k * 9, 64, 2.4, 64, h ? C.hot3 : '#a9c8e4'); }); });
    return s + r(58, 134, 516, 8, '#a9c8e4') + r(40, 144, 552, 8, '#5f8fbb');
  },
  modell() {                          // Schichten eines Netzes, ein Pfad ist aktiv
    const cols = [3, 5, 6, 6, 5, 3, 2].map((n, i) => range(n).map(k => [58 + i * 86, 80 + (k - (n - 1) / 2) * 24])); const path = [1, 3, 2, 4, 2, 1, 0]; let s = '';
    range(6).forEach(i => cols[i].forEach(a => cols[i + 1].forEach(b => { if (Math.abs(a[1] - b[1]) < 40) s += p(`M${a[0]} ${a[1]} L${b[0]} ${b[1]}`, '#27506f', 1.4); })));
    range(6).forEach(i => { const a = cols[i][path[i]], b = cols[i + 1][path[i + 1]]; s += p(`M${a[0]} ${a[1]} L${b[0]} ${b[1]}`, C.hot, 4); });
    cols.forEach((col, i) => col.forEach((a, k) => { s += c(a[0], a[1], 7.5, k === path[i] ? C.hot : '#a9c8e4'); }));
    return s;
  },
};

(async () => {
  const only = process.argv[2]; const out = path.resolve(__dirname, '..', '..', 'assets', 'motive');
  if (only && !M[only]) { console.error(`Unbekanntes Motiv: ${only}. Vorhanden: ${Object.keys(M).join(', ')}`); process.exit(1); }
  fs.mkdirSync(out, { recursive: true });
  const b = await chromium.launch(); const pg = await b.newPage({ viewport: { width: W, height: H }, deviceScaleFactor: 2 });
  let seed = 11;
  for (const [n, fn] of Object.entries(M)) {
    seed += 97; if (only && n !== only) continue;
    const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}">${r(0, 0, W, H, C.bg)}${strich(seed)}${fn()}</svg>`;
    await pg.setContent(`<body style="margin:0">${svg}</body>`);
    await pg.screenshot({ path: path.join(out, `${n}.png`) });
    console.log(n, Math.round(fs.statSync(path.join(out, `${n}.png`)).size / 1024) + ' KB');
  }
  await b.close();
})();
