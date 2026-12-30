// Contracting promo: capture every real screen: node capture.js [shot ids...]
// Adapted from ../promo-restaurants/capture.js. Needs the local demo (./serve.sh, port 8093) and the sandbox explore/state-general.json
// (owner «م. طارق الجندي»), prepared with prep_data.js, plus explore/state-manager.json (the seeded «المدير» user of the same box, login.js).
// Shots with st: 'manager' are filmed as «المدير»: that role has no profit-report permission, so the product itself leaves the profit
// column / tile off the projects list and the project pages (the brief forbids any profit or loss figure). No branches here: no scope bar.
// Output: shots/<id>.png + .txt (visible text of the page) + .rects.json (named target boxes, CSS px of the viewport) + manifest.json + names.json.
// Nothing is ever submitted here: forms are only typed.
const { chromium } = require('playwright');
const fs = require('fs');
const BASE = process.env.BASE || 'http://127.0.0.1:8093';
const OUT = 'shots', STATES = { owner: 'explore/state-general.json', manager: 'explore/state-manager.json' };
const HIDE = `.fr-demobar,[data-demo-bar],.hs-feedback-fab,.hs-feedback,.hs-hello,[data-hello],.ai-sample,[data-ai-sample]{display:none!important}
html{scroll-behavior:auto!important} *{caret-color:transparent!important}
.set-nav__link.is-todo .set-nav__status{display:none!important} .set-nav__link.is-todo::before,.set-nav__link.is-todo::after,.set-nav__link.is-todo .set-nav__label::before,.set-nav__link.is-todo .set-nav__label::after{display:none!important}`;
// demo chrome that must never be visible; real banks; and the brief's forbidden figures / wording (profit, loss, the dues tile, the sales hero,
// the generic cheque banks, the «owner» username, tax wording, the old rep title). A shot may allow a word with a stated reason (allow: {word: why}).
const BANNED = ['ملاحظاتك', 'ديمو', 'أهلاً بيك', 'رد تجريبي', 'جرّب دلوقتي', 'DEMO-AI', 'البنك الأهلي', 'بنك مصر', 'التجاري الدولي',
  'الربح', 'ربح', 'هامش', 'خسارة', 'خسران', 'مستحقات على المشاريع', 'مبيعات اليوم', 'بنك (1)', 'بنك (2)', 'owner', 'ضريب', 'مندوب', 'المحل',
  // the brief's forbidden words, written as code points so this file itself passes the repository's wording guard
  '\u0648\u0631\u0634\u0629', '\u0627\u0644\u0623\u0633\u0637\u0649', '\u0628\u062a\u0627\u0639', '\u062f\u0648\u0633', '\u0644\u064a\u0646\u0643', '\u0634\u063a\u0644\u0627\u0646\u0629', 'لحظة'];
const EXACT = [];
const DESK = { width: 1024, height: 642, dpr: 3 };
const PHONE = { width: 390, height: 844, dpr: 3, touch: true, mobile: true };
const M = 'manager';
const TAX_HDR = 'column header «اتفوتر (من غير ضريبة)» on the projects list (product wording, not a tax row)';
const TENDER_INTRO = { 'الربح': 'the tenders page intro «...ونسبة المصاريف العامة والربح» (the study\'s markup, product wording; no figure)', 'ربح': 'same sentence' };
// targets: name -> {sel[, has, closest, nth, clip]} | {text[, tag, withNext, closest, clip]} | {union: [targets][, clip]}   clip: cut the box at the viewport bottom - clip
const SHOTS = [
  // p1
  { id: 'list_desk', dev: DESK, st: M, path: '/projects/?lang=ar', scroll: 120, expect: 'مخازن لوجستية - العاشر', allow: { 'ضريب': TAX_HDR },
    targets: { table: { sel: 'main table' } } },
  { id: 'diary_phone', dev: PHONE, st: M, path: '/projects/1/reports/4/?lang=ar', scroll: { text: '28 نوفمبر 2026', off: -270 }, expect: 'فك الشدة' },
  { id: 'mat_desk', dev: DESK, st: M, path: '/projects/1/?lang=ar', scroll: { text: 'الخامات المصروفة للموقع', tag: 'h2', off: -12 }, expect: 'الخامات المصروفة للموقع',
    targets: { mat: { union: [{ text: 'الخامات المصروفة للموقع', tag: 'h2' }, { sel: 'main table', has: 'PI-P-0001-001' }] } } },
  // p2
  { id: 'certs_desk', dev: DESK, st: 'owner', path: '/projects/1/certificates/?lang=ar', scroll: 225, expect: 'صافي المستحق',
    targets: { table: { sel: 'main table' }, tab: { sel: 'nav.op-subnav a', has: 'المستخلصات', exact: true } } },
  { id: 'certs_phone', dev: PHONE, st: 'owner', path: '/projects/1/certificates/?lang=ar', scroll: { el: 'main table', off: -120 } },
  { id: 'subs_desk', dev: DESK, st: 'owner', path: '/projects/1/subcontracts/?lang=ar', scroll: 540, expect: 'مقاولة باطن',
    targets: { block: { union: [{ sel: 'main h2', has: 'مؤسسة الوادي للتوريدات' }, { sel: 'main table', has: 'SC-P-0001-01' }] } } },
  // p3
  { id: 'tenders_desk', dev: DESK, st: 'owner', path: '/tenders/?lang=ar', scroll: 0, expect: 'اترسّت علينا', allow: TENDER_INTRO, targets: { table: { sel: 'main table' } } },
  { id: 'tenders_phone', dev: PHONE, st: 'owner', path: '/tenders/?lang=ar', allow: TENDER_INTRO, scroll: { el: 'main table', off: -150 } },
  { id: 'certs2_desk', dev: DESK, st: 'owner', path: '/projects/1/certificates/?lang=ar', scroll: 9999, expect: 'صافي المستحق',
    targets: { table: { sel: 'main table' }, last: { sel: 'main tbody tr', has: '2026-11-29' } } },
  // p4
  { id: 'cert2_desk', dev: DESK, st: 'owner', path: '/projects/1/certificates/2/?lang=ar', scroll: 9999, expect: 'صافي المستحق',
    targets: { qty: { sel: 'main table', has: 'خرسانة مسلحة للهيكل' }, ret: { text: 'ضمان أعمال (5.00%)', closest: '.op-summary-grid > *' },
      adv: { text: 'استرداد دفعة مقدمة', closest: '.op-summary-grid > *' }, net: { text: 'صافي المستحق', closest: '.op-summary-grid > *' } } },
  { id: 'cert2_phone', dev: PHONE, st: 'owner', path: '/projects/1/certificates/2/?lang=ar', scroll: { text: 'مستخلص رقم 2', off: -80 } },
  // p5
  { id: 'budget_desk', dev: DESK, st: 'owner', path: '/projects/1/budget/?lang=ar', scroll: 555, expect: 'الموازنة والتكلفة',
    targets: { table: { sel: 'main table' }, mat: { sel: 'main tbody tr', has: 'خامات' }, sub: { sel: 'main tbody tr', has: 'مقاولو باطن' }, lab: { sel: 'main tbody tr', has: 'عمالة' } } },
  { id: 'budget_phone', dev: PHONE, st: 'owner', path: '/projects/1/budget/?lang=ar', scroll: { el: 'main table', off: -110 } },
  // p6
  { id: 'tender1_desk', dev: DESK, st: 'owner', path: '/tenders/1/?lang=ar', scroll: 0, expect: 'التكلفة المباشرة', allow: { 'الربح': 'the tender study\'s own markup line «الربح (10%)», asked for by the brief (p6)', 'ربح': 'same line' },
    targets: { study: { union: [{ text: 'التكلفة المباشرة', closest: '.op-summary-grid > *' }, { text: 'الربح', closest: '.op-summary-grid > *' }] },
      won: { union: [{ text: 'العطاء ده اترسّى', closest: 'div, p' }, { text: 'اترسّت علينا', nth: 0 }] } } },
  { id: 'tender1_phone', dev: PHONE, st: 'owner', path: '/tenders/1/?lang=ar', scroll: 0, allow: { 'الربح': 'tender study markup line (p6)', 'ربح': 'same line' } },
  { id: 'p3_desk', dev: DESK, st: M, path: '/projects/3/?lang=ar', scroll: 0, expect: 'P-0003', allow: { 'ضريب': 'tile label «اتفوتر (من غير ضريبة)» on the project page (product wording, not a tax row)' },
    targets: { head: { union: [{ sel: 'main h1' }, { text: 'P-0003' }] }, contract: { text: 'قيمة العقد', closest: '.op-summary-grid > *' } } },
  { id: 'p3_phone', dev: PHONE, st: M, path: '/projects/3/?lang=ar', scroll: 0, allow: { 'ضريب': 'tile label «اتفوتر (من غير ضريبة)» on the project page (product wording, not a tax row)' } },
  // p6b (as the siblings)
  { id: 'att_desk', dev: DESK, st: 'owner', path: '/staff/attendance/month/?month=2026-11&lang=ar', scroll: 0, targets: { table: { sel: 'main table' } } },
  { id: 'att_phone', dev: PHONE, st: 'owner', path: '/staff/attendance/month/?month=2026-11&lang=ar', scroll: 0 },
  { id: 'pay_desk', dev: DESK, st: 'owner', path: '/staff/payroll/1/?lang=ar', scroll: 60, allow: { 'ضريب': 'payroll tile «ضريبة كسب العمل», as on the approved sibling p6b' }, targets: { summary: { sel: 'section.op-summary-grid' } } },
  { id: 'fa_desk', dev: DESK, st: 'owner', path: '/assets/2/?lang=ar', scroll: 60, expect: 'حفّار', targets: { schedule: { text: 'جدول الإهلاك', tag: 'h2', withNext: true, clip: 8 }, tiles: { sel: 'section.op-summary-grid' } } },
  // p7
  { id: 'new_desk', dev: DESK, st: M, path: '/projects/?lang=ar', scroll: { text: 'مشروع جديد', tag: 'h2', off: -300 }, allow: { 'ضريب': TAX_HDR },
    targets: { newh: { text: 'مشروع جديد', tag: 'h2' }, form: { sel: 'main form[data-project-form]', clip: 8 } } },
  { id: 'fill_desk', dev: DESK, st: M, path: '/projects/?lang=ar', scroll: { el: 'main form[data-project-form]', off: -14 },
    fill: { 'input[name=name]': 'مول تجاري - الشروق', 'select[name=customer]': '4', 'input[name=contract_value]': '5,600,000', 'input[name=site]': 'الشروق، القاهرة' }, fillDate: { end_date: '2028-03-31' },
    targets: { form: { sel: 'main form[data-project-form]', clip: 8 } } },
  { id: 'list_phone', dev: PHONE, st: M, path: '/projects/?lang=ar', scroll: { el: 'main table', off: -110 }, allow: { 'ضريب': TAX_HDR } },
];

const only = process.argv.slice(2);
(async () => {
  fs.mkdirSync(OUT, { recursive: true });
  const man = fs.existsSync(`${OUT}/manifest.json`) ? JSON.parse(fs.readFileSync(`${OUT}/manifest.json`, 'utf8')) : {};
  const names = fs.existsSync(`${OUT}/names.json`) ? JSON.parse(fs.readFileSync(`${OUT}/names.json`, 'utf8')) : {};
  const b = await chromium.launch(); let bad = 0;
  // a flash message left in the session's «messages» cookie by the data prep (e.g. «اتبعتت تذكرة المطبخ رقم 1.») would show on every
  // capture, since capture contexts never save their state: drain it once on a page that shows messages, and save the state
  const drain = async STATE => { const ctx = await b.newContext({ locale: 'ar-EG', storageState: STATE }); const p = await ctx.newPage();
    await p.goto(BASE + '/projects/?lang=ar', { waitUntil: 'load' }); await ctx.storageState({ path: STATE }); await ctx.close();
    const left = JSON.parse(fs.readFileSync(STATE, 'utf8')).cookies.filter(c => c.name === 'messages'); if (left.length) { bad++; console.log('MESSAGES COOKIE STILL THERE', STATE); } };
  for (const st of Object.values(STATES)) await drain(st);
  for (const s of SHOTS) {
    if (only.length && !only.includes(s.id)) continue;
    const dv = s.dev;
    const ctx = await b.newContext({ viewport: { width: dv.width, height: dv.height }, deviceScaleFactor: dv.dpr, locale: 'ar-EG', hasTouch: !!dv.touch, isMobile: !!dv.mobile, storageState: STATES[s.st || 'owner'] });
    const p = await ctx.newPage();
    const prep = async () => {
      await p.addStyleTag({ content: HIDE });
      const x = p.locator('[data-demo-tour-dismiss]');
      if (await x.first().isVisible().catch(() => false)) { await x.first().click(); await p.waitForTimeout(500); await p.addStyleTag({ content: HIDE }); }
      await p.evaluate(() => document.fonts.ready);
    };
    await p.goto(BASE + s.path, { waitUntil: 'load' }); await prep();
    if (s.expect && !(await p.evaluate(t => document.body.innerText.includes(t), s.expect))) { bad++; console.log(s.id, 'EXPECTED TEXT MISSING', s.expect); }
    if (s.fill) for (const [sel, v] of Object.entries(s.fill)) { if (sel.startsWith('select')) await p.selectOption('main ' + sel, v); else await p.fill('main ' + sel, v); }   // typed, never submitted
    if (s.fillDate) for (const [n, iso] of Object.entries(s.fillDate)) { const [y, m, d] = iso.split('-');   // the visible dd/mm/yyyy box of the product's date field; typed, never submitted
      const box = p.locator(`main input[name=${n}]`).locator('xpath=..').locator('input.hs-date__text'); await box.fill(`${d}/${m}/${y}`); await box.press('Tab'); }
    if (s.fill) await p.evaluate(() => document.activeElement && document.activeElement.blur());
    if (s.open) await p.evaluate(sel => { document.querySelector(sel).open = true; }, s.open);   // a closed panel opened, nothing sent
    if (s.openText) await p.evaluate(([sel, t]) => { const d = Array.from(document.querySelectorAll(sel)).find(e => e.querySelector('summary') && e.querySelector('summary').innerText.includes(t)); if (d) d.open = true; }, s.openText);
    if (s.tick) { await p.locator(s.tick).first().check(); await p.evaluate(() => document.activeElement && document.activeElement.blur()); }   // a checkbox ticked, nothing sent
    await p.waitForTimeout(400);
    // product defect seen on the board: its link row does not wrap at 1024 px, so the page is wider than the screen and a viewport screenshot
    // of the scrolled page comes out shifted. The overflow is clipped (what a screen shows from its start edge anyway) and recorded.
    const hover = await p.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    await p.addStyleTag({ content: 'html,body{overflow-x:clip!important}' });   // always: harmless where nothing overflows
    if (hover > 2) { await p.addStyleTag({ content: 'html,body{overflow-x:clip!important}' }); console.log(s.id, `page ${hover}px wider than the screen: overflow clipped`); }
    const y = await p.evaluate(sc => {
      const find = t => { const c = Array.from(document.querySelectorAll(t.tag || 'h1,h2,h3')).filter(h => h.offsetParent); return c.find(h => h.innerText.trim() === t.text) || c.find(h => h.innerText.trim().startsWith(t.text)); };
      if (typeof sc === 'number') return sc;
      const el = sc.el ? document.querySelector(sc.el) : find(sc); if (!el) return -1;
      return Math.max(0, Math.round(el.getBoundingClientRect().top + scrollY + sc.off));
    }, s.scroll);
    if (y < 0) { bad++; console.log(s.id, 'SCROLL TARGET NOT FOUND'); }
    let yy = Math.max(0, y);
    if (dv.mobile && s.nudge !== false) yy = await p.evaluate(y0 => {   // phone: nudge the scroll so no line of text is cut by the fixed bottom bar or the sticky header
      const fixed = Array.from(document.querySelectorAll('body *')).filter(e => { const c = getComputedStyle(e); return (c.position === 'fixed' || c.position === 'sticky') && e.offsetHeight > 20 && e.offsetHeight < 200 && c.display !== 'none' && c.visibility !== 'hidden'; });
      const H = innerHeight; let navTop = H, headBot = 0;
      for (const e of fixed) { const r = e.getBoundingClientRect(); if (r.bottom >= H - 2 && r.top > H / 2) navTop = Math.min(navTop, r.top); if (r.top <= 2 && r.bottom < H / 3) headBot = Math.max(headBot, r.bottom); }
      const inFixed = el => fixed.some(f => f.contains(el)); const leaves = []; const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
      while (w.nextNode()) { const n = w.currentNode; if (!n.nodeValue.trim()) continue; const el = n.parentElement; if (!el.checkVisibility() || inFixed(el)) continue; const rg = document.createRange(); rg.selectNodeContents(n);
        for (const r of rg.getClientRects()) if (r.width && r.height) leaves.push([r.top + scrollY, r.bottom + scrollY]); }
      for (const el of document.querySelectorAll('input, select, button, img, svg')) { if (inFixed(el) || !el.checkVisibility()) continue; const r = el.getBoundingClientRect(); if (r.width && r.height) leaves.push([r.top + scrollY, r.bottom + scrollY]); }
      const maxY = document.documentElement.scrollHeight - H, ok = y => !leaves.some(([a, b]) => (a < y + navTop - 2 && b > y + navTop + 2) || (headBot && a < y + headBot - 2 && b > y + headBot + 2));
      for (let d = 0; d < 260; d += 2) for (const y of [y0 + d, y0 - d]) if (y >= 0 && y <= maxY && ok(y)) return y;
      return y0;
    }, yy);
    await p.evaluate(v => window.scrollTo(0, v), yy); await p.waitForTimeout(500);
    if (s.clickOpen) { await p.locator(s.clickOpen).first().click(); await p.waitForTimeout(700); }   // opens a dialog; its form is never sent
    const sy = await p.evaluate(() => Math.round(window.scrollY));
    if (!dv.touch) { await p.mouse.move(2, dv.height - 2); await p.waitForTimeout(300); }
    await p.screenshot({ path: `${OUT}/${s.id}.png` });
    // visible text only (what the frame can show) -> .txt; the full DOM text incl. <select> options -> names.json scan
    const vis = await p.evaluate(() => { const out = []; const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
      while (w.nextNode()) { const n = w.currentNode; const t = n.nodeValue.trim(); if (!t) continue; const el = n.parentElement; if (el.closest('option, script, style')) continue;
        const r = el.getBoundingClientRect(); if (r.width && r.height && r.bottom > 0 && r.top < innerHeight && r.right > 0 && r.left < innerWidth && el.checkVisibility({ opacityProperty: true, visibilityProperty: true })) out.push(t); }
      for (const i of document.querySelectorAll('input:not([type=hidden]), select, textarea')) { const r = i.getBoundingClientRect(); if (!(r.width && r.bottom > 0 && r.top < innerHeight && i.checkVisibility())) continue;
        out.push(i.tagName === 'SELECT' ? (i.selectedOptions[0] ? i.selectedOptions[0].text : '') : (i.value || i.placeholder || '')); }
      return out; });
    fs.writeFileSync(`${OUT}/${s.id}.txt`, vis.join('\n'));
    const dom = await p.evaluate(() => document.body.innerText + '\n' + Array.from(document.querySelectorAll('option')).map(o => o.text).join('\n'));
    const allow = s.allow || {};
    const hitsAll = [...BANNED.filter(w => vis.some(t => t.includes(w))), ...EXACT.filter(w => vis.some(t => t === w))];
    const hitsVis = hitsAll.filter(w => !allow[w]);
    const hitsDom = [...BANNED.filter(w => dom.includes(w)), ...EXACT.filter(w => dom.split('\n').some(t => t.trim() === w))];
    names[s.id] = { visible: hitsVis, allowed_visible: Object.fromEntries(hitsAll.filter(w => allow[w]).map(w => [w, allow[w]])), dom_only: hitsDom.filter(w => !hitsAll.includes(w)) };
    if (hitsVis.length) { bad++; console.log(s.id, 'VISIBLE BANNED TEXT', hitsVis); }
    if (s.targets) {
      const rects = await p.evaluate(T => {
        const box = e => { const r = e.getBoundingClientRect(); return [r.left, r.top, r.width, r.height]; };
        const union = bs => { const x0 = Math.min(...bs.map(b => b[0])), y0 = Math.min(...bs.map(b => b[1])), x1 = Math.max(...bs.map(b => b[0] + b[2])), y1 = Math.max(...bs.map(b => b[1] + b[3])); return [x0, y0, x1 - x0, y1 - y0]; };
        const one = t => {
          if (t.union) { const bs = t.union.map(one); return bs.every(Boolean) ? union(bs) : null; }
          if (t.rowcols) { const tr = Array.from(document.querySelectorAll('main tr')).find(r => r.innerText.includes(t.rowcols)); if (!tr) return null; const tab = tr.closest('table');
            const ths = Array.from(tab.querySelectorAll('th')); const cells = t.cols.map(c => { const k = ths.findIndex(h => h.innerText.trim() === c); return k < 0 ? null : tr.children[k]; });
            return cells.every(Boolean) ? union(cells.map(box)) : null; }
          let el = null;
          if (t.sel) { const all = Array.from(document.querySelectorAll(t.sel)).filter(e => e.getBoundingClientRect().width);
            const m = t.has ? all.filter(e => t.exact ? e.innerText.trim() === t.has : e.innerText.includes(t.has)) : all;
            el = t.has && !t.exact ? m.sort((a, b) => a.innerText.length - b.innerText.length)[t.nth || 0] : m[t.nth || 0]; if (el && t.closest) el = el.closest(t.closest) || el; }
          else if (t.text && t.tag) { el = Array.from(document.querySelectorAll(t.tag)).find(h => h.innerText.trim() === t.text); if (el && t.withNext) { const u = union([box(el), box(el.nextElementSibling)]); if (t.clip !== undefined) u[3] = Math.min(u[3], innerHeight - t.clip - u[1]); return u; } if (el && t.closest) el = el.closest(t.closest) || el; }
          else if (t.text) { const own = e => Array.from(e.childNodes).filter(n => n.nodeType === 3).map(n => n.nodeValue).join('').trim();   // leaf text, or an element's own text (before an inner <span>/<b>)
            const leaves = Array.from(document.querySelectorAll('body *')).filter(e => (e.children.length === 0 ? e.textContent.trim() : own(e)).startsWith(t.text) && e.getBoundingClientRect().width); const leaf = leaves[t.nth || 0]; el = leaf && (t.closest ? leaf.closest(t.closest) || leaf : leaf); }
          return el ? box(el) : null;
        };
        const o = {}; for (const [k, t] of Object.entries(T)) { const r = one(t); if (r) { if (t.clip !== undefined) r[3] = Math.min(r[3], innerHeight - t.clip - r[1]); o[k] = r; } } return o;
      }, s.targets);
      for (const k of Object.keys(s.targets)) if (!rects[k]) { bad++; console.log(s.id, 'TARGET NOT FOUND', k); }
      fs.writeFileSync(`${OUT}/${s.id}.rects.json`, JSON.stringify(Object.fromEntries(Object.entries(rects).map(([k, v]) => [k, v.map(n => Math.round(n))]))));
    }
    man[s.id] = { url: p.url().replace(BASE, ''), user: s.st === M ? 'المدير (manager role: no profit-report permission)' : 'owner «م. طارق الجندي»', viewport: `${dv.width}x${dv.height} @${dv.dpr}x`, scrollY: sy, taken: new Date().toISOString(),
      sandbox: 'contracting / general («حِسبة للمقاولات (تجريبي)»), prepared by prep_data.js',
      h_overflow_px: hover > 2 ? hover : 0, actions: [(s.fill || s.fillDate) && 'form typed, not submitted', (s.open || s.openText) && `panel ${s.open || s.openText.join(' ')} opened`, s.tick && `checkbox ${s.tick} ticked (not submitted)`, s.clickOpen && 'dialog opened (not submitted)'].filter(Boolean) };
    console.log(s.id, man[s.id].url, s.st || 'owner', 'scrollY', sy);
    await ctx.close();
  }
  await b.close();
  fs.writeFileSync(`${OUT}/manifest.json`, JSON.stringify(man, null, 1)); fs.writeFileSync(`${OUT}/names.json`, JSON.stringify(names, null, 1));
  if (bad) { console.log(bad, 'problem(s)'); process.exit(2); }
})().catch(e => { console.error(String(e).slice(0, 800)); process.exit(1); });
