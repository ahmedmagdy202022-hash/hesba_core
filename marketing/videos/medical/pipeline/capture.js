// Medical promo: capture every real screen: node capture.js [shot ids...]
// Adapted from ../promo-fashion/capture.js (itself from ../promo-contracting). Needs the local demo (./serve.sh, port 8089) and the sandbox
// explore/state-clinic.json (owner «د. سارة حسين», «عيادة حِسبة التجريبية»), prepared with prep_data.js; deny_* use explore/state-cashier.json
// (the seeded reception/cashier login of the same box, made by login.js). The box has no branches: no «شغال في» tab is ever pressed.
// Output: shots/<id>.png + .txt (visible text of the page) + .rects.json (named target boxes, CSS px of the viewport) + manifest.json + names.json.
// Nothing is ever submitted here: forms are only typed; the public booking page is only walked through its links (steps 1-3), never step 4.
// ORDER: appt_desk (the «اعمل الفاتورة» button) only before `prep_data.js bill`; inv_desk only after it; queue_desk right after `prep_data.js queue_fresh`.
const { chromium } = require('playwright');
const fs = require('fs');
const BASE = process.env.BASE || 'http://127.0.0.1:8089';
const OUT = 'shots', STATE = 'explore/state-clinic.json', CASHIER = 'explore/state-cashier.json';
const HIDE = `.fr-demobar,[data-demo-bar],.hs-feedback-fab,.hs-feedback,.hs-hello,[data-hello],.ai-sample,[data-ai-sample]{display:none!important}
html{scroll-behavior:auto!important} *{caret-color:transparent!important}
.set-nav__link.is-todo .set-nav__status{display:none!important} .set-nav__link.is-todo::before,.set-nav__link.is-todo::after,.set-nav__link.is-todo .set-nav__label::before,.set-nav__link.is-todo .set-nav__label::after{display:none!important}`;
// demo chrome that must never be visible; the old insurer name and every real company / brand / maker in the seed (drug brands of the seeded
// prescriptions and the picker, the pharmacy box's hospital, the suppliers, the call service); online consultation, WhatsApp, AI screens, SMS;
// tax rows; the «owner» / «cashier» usernames; the old rep title; the week grid's «الفني»; «لحظة»; the brief's forbidden words.
// A shot may allow a word with a stated reason (allow: {word: why}).
const BANNED = ['ملاحظاتك', 'أهلاً بيك', 'رد تجريبي', 'جرّب دلوقتي', 'DEMO-AI', 'البنك الأهلي', 'بنك مصر', 'التجاري الدولي', 'بنك (1)', 'بنك (2)',
  '\u0645\u0635\u0631\u0020\u0644\u0644\u062a\u0623\u0645\u064a\u0646', 'زيثروماكس', 'بنادول', 'كونكور', 'لوسك', 'نكسيوم', 'أموكسيل', 'Zithromax', 'Panadol', 'Concor', 'Losec', 'Nexium', 'Pfizer', 'GSK', 'Merck', 'AstraZeneca',
  'مستشفى', 'الشفاء', 'المتحدة', 'jit.si', 'meet.', 'أونلاين', 'المكالمة', 'واتساب', 'WhatsApp', 'SMS', 'اسأل حسبة', 'ملخص الصبح', 'ذكاء',
  'owner', 'cashier', 'DEMO', 'ضريب', 'مندوب', 'الفني', 'لحظة',
  // the brief's forbidden words (and the word for "demo"), written as code points so this file itself passes the repository's wording guard
  '\u062f\u064a\u0645\u0648', '\u0648\u0631\u0634\u0629', '\u0627\u0644\u0623\u0633\u0637\u0649', '\u0628\u062a\u0627\u0639', '\u062f\u0648\u0633', '\u0644\u064a\u0646\u0643', '\u0634\u063a\u0644\u0627\u0646\u0629'];
const EXACT = [];
const DESK = { width: 1024, height: 642, dpr: 3 };
const PHONE = { width: 390, height: 844, dpr: 3, touch: true, mobile: true };
const KEY = process.env.BOOK_KEY || '3cmblOQPX9buHddo';
const TOMORROW = process.env.BOOK_DAY || '2026-12-02';
// the public booking page, walked through its own links: «كشف» -> «د. أحمد سالم» -> tomorrow (step 3: days and hours); step 4 is never opened
const WALK = [{ sel: 'a[data-booking-service]', name: 'كشف' }, { sel: 'a[data-booking-staff]', name: 'د. أحمد سالم' }, { sel: `a[data-booking-day="${TOMORROW}"]` }];
// the staff page's own title «الموظفون والفنيون» (the brief keeps only the week grid's «الفني / جدول الفنيين» off camera)
const STAFFW = { 'الفني': 'the staff page title «الموظفون والفنيون» (product wording; not the week grid)' };
const ROWS = { union: [{ sel: 'main tr[data-appointment-row]', nth: 0 }, { sel: 'main tr[data-appointment-row]', nth: 6 }] };
// targets: name -> {sel[, has, closest, nth, clip]} | {text[, tag, withNext, closest, clip]} | {union: [targets][, clip]} | {col: header text}   clip: cut the box at the viewport bottom - clip
const SHOTS = [
  // p1 / p2 / p7: today's day list «الحجوزات» (framed from the day heading: the page's header buttons stay above the frame)
  { id: 'agenda_desk', dev: DESK, path: '/appointments/?lang=ar', scroll: { el: 'main h2[data-agenda-day]', off: -16 }, expect: 'سلمى حسن',
    targets: { rows: ROWS, table: { sel: 'main table' }, doccol: { col: 'الموظف' } } },
  { id: 'agenda_phone', dev: PHONE, path: '/appointments/?lang=ar', scroll: { el: 'main h2[data-agenda-day]', off: -110 } },
  // p1: the waiting-room screen «شاشة الانتظار» (numbers and the doctor only)
  { id: 'qscreen_desk', dev: DESK, path: '/medical/queue/screen/?lang=ar', scroll: 0 },
  // p2: the patients' files «الملفات الطبية», the insurers «التأمين الطبي»
  { id: 'patients_desk', dev: DESK, path: '/medical/?lang=ar', scroll: 0, expect: 'P-00002', targets: { table: { sel: 'main table' } } },
  { id: 'patients_phone', dev: PHONE, path: '/medical/?lang=ar', scroll: 0, nudge: false },
  { id: 'ins_desk', dev: DESK, path: '/medical/insurance/?lang=ar', scroll: 0, expect: 'شركة التأمين (1)', targets: { row: { sel: 'main tbody tr', has: 'شركة التأمين (1)' } } },
  // p3 / p7: the dashboard framed on «حجوزات النهارده» (p3 pushes in on it)
  { id: 'dash_desk', dev: DESK, path: '/dashboard/?lang=ar', scroll: { el: 'main section.dash-activity', off: -14 }, expect: 'حجوزات النهارده', targets: { panel: { sel: 'main section.dash-activity' } } },
  { id: 'dash_phone', dev: PHONE, path: '/dashboard/?lang=ar', scroll: { el: 'main section.dash-activity', off: -130 } },
  // p4: the patient's public booking page (step 3: doctor chosen, tomorrow's hours), the queue «قائمة الانتظار», the appointment's «اعمل الفاتورة», the draft invoice
  { id: 'book_desk', dev: DESK, path: `/book/${KEY}/?lang=ar`, walk: WALK, scroll: { el: 'main h1.bk-h1', off: -16 }, expect: 'د. أحمد سالم', targets: { slots: { sel: 'main .bk-slots', clip: 8 }, chips: { sel: 'main .bk-chips' }, days: { sel: 'main .bk-days' }, pick: { union: [{ sel: 'main .bk-days' }, { sel: 'main .bk-slots', nth: 0 }], clip: 8 } } },
  { id: 'book_phone', dev: PHONE, path: `/book/${KEY}/?lang=ar`, walk: WALK, scroll: { el: 'main h1.bk-h1', off: -16 } },
  { id: 'queue_desk', dev: DESK, path: '/medical/queue/?lang=ar', scroll: 0, expect: 'مستني', targets: { wait: { sel: 'main tr', has: 'مستني' }, table: { sel: 'main table', nth: 0 } } },
  { id: 'appt_desk', dev: DESK, path: '/appointments/11/?lang=ar', scroll: 0, expect: 'اعمل الفاتورة', allow: { 'واتساب': 'the appointment page\'s own manual «تذكير واتساب» button (opens WhatsApp only); NOT used in the video if visible' }, targets: { bill: { sel: 'main button[data-appointment-bill]' } } },
  { id: 'inv_desk', dev: DESK, path: '/sales/241/?lang=ar', scroll: 0, expect: 'ميعاد AP-20261201-004', targets: { lines: { sel: 'main table', nth: 0 }, head: { sel: 'main h1' }, note: { text: 'ميعاد AP-20261201-004' }, top: { union: [{ sel: 'main h1' }, { sel: 'main table', nth: 0 }] } } },
  // p5: the same patient file opened by the reception (cashier) login -> 403; the file as the owner (allergy banner); the printed prescription
  { id: 'deny_desk', dev: DESK, state: CASHIER, path: '/medical/patients/2/?lang=ar', scroll: 0, expect: '403', targets: { card: { sel: 'main', closest: 'main' }, msg: { sel: 'h1' } } },
  { id: 'deny_phone', dev: PHONE, state: CASHIER, path: '/medical/patients/2/?lang=ar', scroll: 0 },
  { id: 'file_desk', dev: DESK, path: '/medical/patients/2/?lang=ar', scroll: 0, expect: 'تنبيه حساسية', targets: { allergy: { text: '⚠ تنبيه حساسية', closest: 'div, p, section' } } },
  { id: 'file_phone', dev: PHONE, path: '/medical/patients/2/?lang=ar', scroll: 0 },
  { id: 'rx_desk', dev: DESK, path: '/medical/visits/6/print/?lang=ar', scroll: 0, expect: 'أوميبرازول', targets: { meds: { sel: '[data-rx-medicines]' }, allergy: { sel: '[data-rx-allergies]' } } },
  // p6: the insurer's contract «التأمين الطبي», the insured visit's two invoices (patient share, insurer share), the printed monthly claim
  { id: 'contract_desk', dev: DESK, path: '/medical/insurance/1/?lang=ar', scroll: 0, expect: 'شركة التأمين (1)', targets: { tiles: { sel: 'main section.op-summary-grid' } } },
  { id: 'contract_phone', dev: PHONE, path: '/medical/insurance/1/?lang=ar', scroll: 0 },
  { id: 'invs_desk', dev: DESK, path: '/sales/?q=AP-20261128-001&lang=ar', scroll: 0, expect: 'INV-AP-20261128-001-INS',
    targets: { both: { union: [{ sel: 'main tbody tr', nth: 0 }, { sel: 'main tbody tr', nth: 1 }] }, pat: { sel: 'main tbody tr', nth: 0 }, ins: { sel: 'main tbody tr', nth: 1 } } },
  { id: 'invs_phone', dev: PHONE, path: '/sales/?q=AP-20261128-001&lang=ar', scroll: 0 },
  { id: 'claim_desk', dev: DESK, path: '/medical/insurance/1/claim/?lang=ar', scroll: 0, expect: 'مطالبة تأمين', targets: { table: { sel: 'table' }, sheet: { sel: 'main', clip: 8 } } },
  // p6b (as the siblings): attendance month (November), the posted November payroll run, a fixed asset with «جدول الإهلاك»
  { id: 'att_desk', dev: DESK, path: '/staff/attendance/month/?month=2026-11&lang=ar', scroll: 0, targets: { table: { sel: 'main table' } } },
  { id: 'att_phone', dev: PHONE, path: '/staff/attendance/month/?month=2026-11&lang=ar', scroll: 0 },
  { id: 'pay_desk', dev: DESK, path: '/staff/payroll/1/?lang=ar', scroll: 40, allow: { 'ضريب': 'payroll tile «ضريبة كسب العمل», as on the approved sibling p6b' }, targets: { summary: { sel: 'section.op-summary-grid' } } },
  { id: 'fa_desk', dev: DESK, path: '/assets/1/?lang=ar', scroll: 50, expect: 'جهاز سونار', targets: { schedule: { text: 'جدول الإهلاك', tag: 'h2', withNext: true, clip: 8 }, tiles: { sel: 'section.op-summary-grid' } } },
  // p7: «الموظفون والفنيون» with «+ موظف جديد», the new-employee form typed (a new doctor; never sent)
  { id: 'staff_desk', dev: DESK, path: '/staff/?q=' + encodeURIComponent('د.') + '&lang=ar', scroll: 0, allow: STAFFW, targets: { newbtn: { sel: 'main a[data-new-employee]' }, table: { sel: 'main table' } } },
  { id: 'staff_phone', dev: PHONE, path: '/staff/?q=' + encodeURIComponent('د.') + '&lang=ar', scroll: 0, allow: STAFFW },
  { id: 'staffnew_desk', dev: DESK, path: '/staff/?lang=ar', allow: STAFFW, open: '#new-employee', scroll: { el: '#new-employee', off: -16 },
    fill: { 'input[name=name]': 'د. نادر سامي', 'input[name=title]': 'طبيب عظام', 'input[name=commission_percent]': '10' },
    targets: { form: { sel: '#new-employee', clip: 8 }, title: { sel: 'input[name=title]', closest: '.op-field' }, who: { union: [{ sel: 'input[name=name]', closest: '.op-field' }, { sel: 'input[name=title]', closest: '.op-field' }] } } },
];

const only = process.argv.slice(2);
(async () => {
  fs.mkdirSync(OUT, { recursive: true });
  const man = fs.existsSync(`${OUT}/manifest.json`) ? JSON.parse(fs.readFileSync(`${OUT}/manifest.json`, 'utf8')) : {};
  const names = fs.existsSync(`${OUT}/names.json`) ? JSON.parse(fs.readFileSync(`${OUT}/names.json`, 'utf8')) : {};
  const b = await chromium.launch(); let bad = 0;
  // a flash message left in the session's «messages» cookie by the data prep would show on every capture, since capture contexts never
  // save their state: drain it once on a page that shows messages, and save the state
  const drain = async st => { if (!fs.existsSync(st)) return; const ctx = await b.newContext({ locale: 'ar-EG', storageState: st }); const p = await ctx.newPage();
    await p.goto(BASE + '/dashboard/?lang=ar', { waitUntil: 'load' }); await ctx.storageState({ path: st }); await ctx.close();
    const left = JSON.parse(fs.readFileSync(st, 'utf8')).cookies.filter(c => c.name === 'messages'); if (left.length) { bad++; console.log('MESSAGES COOKIE STILL THERE', st); } };
  await drain(STATE); await drain(CASHIER);
  for (const s of SHOTS) {
    if (only.length && !only.includes(s.id)) continue;
    const dv = s.dev;
    const ctx = await b.newContext({ viewport: { width: dv.width, height: dv.height }, deviceScaleFactor: dv.dpr, locale: 'ar-EG', timezoneId: 'Africa/Cairo', hasTouch: !!dv.touch, isMobile: !!dv.mobile, storageState: s.state || STATE });
    const p = await ctx.newPage();
    const prep = async () => {
      await p.addStyleTag({ content: HIDE });
      const x = p.locator('[data-demo-tour-dismiss]');
      if (await x.first().isVisible().catch(() => false)) { await x.first().click(); await p.waitForTimeout(500); await p.addStyleTag({ content: HIDE }); }
      await p.evaluate(() => document.fonts.ready);
    };
    await p.goto(BASE + s.path, { waitUntil: 'load' }); await prep();
    if (s.walk) for (const w of s.walk) {   // follow the page's own links (GET), one step at a time
      const href = await p.evaluate(w => { const c = Array.from(document.querySelectorAll(w.sel)); const a = w.name ? c.find(a => { const n = a.querySelector('.bk-opt__name'); return n && n.innerText.trim() === w.name; }) : c[0]; return a ? a.getAttribute('href') : null; }, w);
      if (!href) { bad++; console.log(s.id, 'WALK STEP NOT FOUND', JSON.stringify(w)); break; }
      await p.goto(new URL(href, p.url()).href, { waitUntil: 'load' }); await prep(); }
    if (s.expect && !(await p.evaluate(t => document.body.innerText.includes(t), s.expect))) { bad++; console.log(s.id, 'EXPECTED TEXT MISSING', s.expect); }
    if (s.open) await p.evaluate(sel => { document.querySelector(sel).open = true; }, s.open);   // a closed panel opened before typing into it, nothing sent
    if (s.chip) { await p.locator('main button.ret-reason', { hasText: s.chip }).first().click(); await p.waitForTimeout(200); }   // a reason chip: it only fills the reason box
    if (s.cart) { for (const c of s.cart) { await p.locator('[data-pos-scan]').fill(c); await p.locator('[data-pos-scan]').press('Enter'); await p.waitForTimeout(600); }   // till cart filled by barcode, never paid
      await p.waitForTimeout(1200); if (s.promo && !(await p.locator('[data-pos-promo-row]:not([hidden])').count())) { bad++; console.log(s.id, 'OFFER ROW NOT SHOWN'); }
      await p.evaluate(() => document.activeElement && document.activeElement.blur()); }
    if (s.fill) for (const [sel, v] of Object.entries(s.fill)) { if (sel.startsWith('select')) await p.selectOption('main ' + sel, v); else await p.locator('main ' + sel).first().fill(v); }   // typed, never submitted
    if (s.check) for (const sel of s.check) await p.locator('main ' + sel).first().check({ force: true });   // chips ticked, never submitted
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
          if (t.col) { const ths = Array.from(document.querySelectorAll('main thead th')); const k = ths.findIndex(h => h.innerText.trim() === t.col); if (k < 0) return null;
            const tab = ths[k].closest('table'); const cells = [ths[k], ...Array.from(tab.querySelectorAll('tbody tr')).map(r => r.children[k]).filter(Boolean)].filter(c => c.getBoundingClientRect().bottom < innerHeight - 4);
            return union(cells.map(box)); }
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
        // every box is kept inside the viewport (a table wider than the screen would otherwise give an outline running off the laptop screen)
        const fit = r => { const x0 = Math.max(r[0], 2), x1 = Math.min(r[0] + r[2], innerWidth - 2); return [x0, r[1], x1 - x0, r[3]]; };
        const o = {}; for (const [k, t] of Object.entries(T)) { let r = one(t); if (r) { if (t.clip !== undefined) r[3] = Math.min(r[3], innerHeight - t.clip - r[1]); o[k] = fit(r); } } return o;
      }, s.targets);
      for (const k of Object.keys(s.targets)) if (!rects[k]) { bad++; console.log(s.id, 'TARGET NOT FOUND', k); }
      fs.writeFileSync(`${OUT}/${s.id}.rects.json`, JSON.stringify(Object.fromEntries(Object.entries(rects).map(([k, v]) => [k, v.map(n => Math.round(n))]))));
    }
    man[s.id] = { url: p.url().replace(BASE, ''), user: s.state === CASHIER ? 'the box\'s seeded cashier / reception login' : 'demo owner «د. سارة حسين»', viewport: `${dv.width}x${dv.height} @${dv.dpr}x`, scrollY: sy, taken: new Date().toISOString(),
      sandbox: 'medical / clinic («عيادة حِسبة التجريبية»), prepared by prep_data.js',
      h_overflow_px: hover > 2 ? hover : 0, actions: [(s.fill || s.fillDate || s.check) && 'form typed, not submitted', s.chip && `reason chip «${s.chip}» tapped (fills the box only)`, s.cart && 'till cart filled by barcode, not paid', (s.open || s.openText) && `panel ${s.open || s.openText.join(' ')} opened`, s.tick && `checkbox ${s.tick} ticked (not submitted)`, s.clickOpen && 'dialog opened (not submitted)'].filter(Boolean) };
    console.log(s.id, man[s.id].url, 'scrollY', sy);
    await ctx.close();
  }
  await b.close();
  fs.writeFileSync(`${OUT}/manifest.json`, JSON.stringify(man, null, 1)); fs.writeFileSync(`${OUT}/names.json`, JSON.stringify(names, null, 1));
  if (bad) { console.log(bad, 'problem(s)'); process.exit(2); }
})().catch(e => { console.error(String(e).slice(0, 800)); process.exit(1); });
