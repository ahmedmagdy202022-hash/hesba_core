// off camera: dump pages (full-page screenshot at 1024 wide + main text) to explore/look_<n>.png/.txt
// usage: node look.js [--phone] <path> [<path> ...]
const { chromium } = require('playwright'); const fs = require('fs');
const BASE = process.env.BASE || 'http://127.0.0.1:8091'; const STATE = process.env.STATE || 'explore/state-fashion.json';
let args = process.argv.slice(2); const phone = args[0] === '--phone'; if (phone) args = args.slice(1);
const HIDE = `.fr-demobar,[data-demo-bar],.hs-feedback-fab,.hs-feedback,.hs-hello,[data-hello],.ai-sample,[data-ai-sample]{display:none!important}`;
(async () => {
  const b = await chromium.launch();
  const ctx = await b.newContext({ viewport: phone ? { width: 390, height: 844 } : { width: 1024, height: 642 }, deviceScaleFactor: 1, locale: 'ar-EG', isMobile: phone, hasTouch: phone, storageState: STATE });
  const p = await ctx.newPage();
  for (const [k, u] of args.entries()) {
    await p.goto(BASE + u, { waitUntil: 'load' });
    const x = p.locator('[data-demo-tour-dismiss]'); if (await x.first().isVisible().catch(() => false)) { await x.first().click(); await p.waitForTimeout(300); }
    await p.addStyleTag({ content: HIDE });
    const n = u.replace(/[^a-z0-9]+/gi, '_').replace(/_lang_ar_?$/, '').replace(/^_|_$/g, '') + (phone ? '_ph' : '');
    fs.writeFileSync(`explore/look_${n}.txt`, p.url() + '\n' + await p.evaluate(() => (document.querySelector('main') || document.body).innerText));
    await p.screenshot({ path: `explore/look_${n}.png`, fullPage: true });
    console.log(n, p.url().replace(BASE, ''), await p.evaluate(() => document.documentElement.scrollHeight));
  }
  await ctx.storageState({ path: STATE });
  await b.close();
})().catch(e => { console.error(String(e).slice(0, 500)); process.exit(1); });
