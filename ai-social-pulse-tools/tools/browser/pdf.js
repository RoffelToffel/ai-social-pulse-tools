// Druckt eine lokale HTML-Datei als A4-PDF (Anhang der Mail). Lädt nichts aus dem Netz.
//   node tools/browser/pdf.js <ein.html> <aus.pdf> "<Fußzeile>"
'use strict';
const path = require('path');
const { chromium } = require('playwright');

(async () => {
  const [, , src, out, footer = ''] = process.argv;
  if (!src || !out) { console.error('Aufruf: node tools/browser/pdf.js <ein.html> <aus.pdf> "<Fußzeile>"'); process.exit(1); }
  const text = footer.replace(/[&<>]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' }[c]));
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage();
    await page.route('**/*', r => (r.request().url().startsWith('file:') ? r.continue() : r.abort()));
    await page.goto('file://' + path.resolve(src));
    await page.pdf({
      path: out, format: 'A4', printBackground: true, tagged: true, outline: true, displayHeaderFooter: true,
      margin: { top: '14mm', bottom: '18mm', left: '16mm', right: '16mm' }, headerTemplate: '<span></span>',
      footerTemplate: `<div style="width:100%;padding:0 16mm;font:8px Arial,sans-serif;color:#566879;display:flex;justify-content:space-between">
        <span>${text}</span><span>Seite <span class="pageNumber"></span> von <span class="totalPages"></span></span></div>`,
    });
  } finally { await browser.close(); }
})().catch(e => { console.error(String(e && e.message || e)); process.exit(1); });
