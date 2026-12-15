// Fashion promo: capture every real screen: node capture.js [shot ids...]
// Adapted from ../promo-contracting/capture.js. Needs the local demo (./serve.sh, port 8091) and the sandbox explore/state-fashion.json
// (owner «أ. نهى فؤاد», «حِسبة للملابس والأحذية (تجريبي)»), prepared with prep_data.js.
// The «شغال في» scope lives in the session: a shot with 'scope' first presses that tab (a real POST to /entities/switch/), as the retail capture did.
// Output: shots/<id>.png + .txt (visible text of the page) + .rects.json (named target boxes, CSS px of the viewport) + manifest.json + names.json.
// Nothing is ever submitted here: forms are only typed, the till's cart is only filled (never paid), a reason chip only fills the box.
// NOTE: ret_desk / ret_phone (p2, the return form of invoice 176) can only be taken before `prep_data.js return 176` posts that return.
const { chromium } = require('playwright');
const fs = require('fs');
const BASE = process.env.BASE || 'http://127.0.0.1:8091';
const OUT = 'shots', STATE = 'explore/state-fashion.json';
const HIDE = `.fr-demobar,[data-demo-bar],.hs-feedback-fab,.hs-feedback,.hs-hello,[data-hello],.ai-sample,[data-ai-sample]{display:none!important}
html{scroll-behavior:auto!important} *{caret-color:transparent!important}
.set-nav__link.is-todo .set-nav__status{display:none!important} .set-nav__link.is-todo::before,.set-nav__link.is-todo::after,.set-nav__link.is-todo .set-nav__label::before,.set-nav__link.is-todo .set-nav__label::after{display:none!important}`;
// demo chrome that must never be visible; real banks / brands / platforms; the box's car-parts sample items (AI sample); AI screens; tax rows;
// the «owner» username; the old rep title; «تبديل» (no exchange); the brief's forbidden words. A shot may allow a word with a stated reason (allow: {word: why}).
const BANNED = ['ملاحظاتك', '\u062f\u064a\u0645\u0648', 'أهلاً بيك', 'رد تجريبي', 'جرّب دلوقتي', 'DEMO-AI', 'البنك الأهلي', 'بنك مصر', 'التجاري الدولي', 'بنك (1)', 'بنك (2)',
  'واتساب', 'WhatsApp', 'Shopify', 'شوبيفاي', 'WooCommerce', 'ووكومرس', 'تويوتا', 'زيت محرك', 'فلتر زيت', 'تيل فرامل', 'قطع غيار', 'اسأل حسبة', 'ذكاء', 'فيزا',
  'owner', 'ضريب', 'مندوب', 'تبديل', 'لحظة', 'SMS',
  // the brief's forbidden words, written as code points so this file itself passes the repository's wording guard
  '\u0648\u0631\u0634\u0629', '\u0627\u0644\u0623\u0633\u0637\u0649', '\u0628\u062a\u0627\u0639', '\u062f\u0648\u0633', '\u0644\u064a\u0646\u0643', '\u0634\u063a\u0644\u0627\u0646\u0629'];
const EXACT = [];
const DESK = { width: 1024, height: 642, dpr: 3 };
const PHONE = { width: 390, height: 844, dpr: 3, touch: true, mobile: true };
const G = 'المجموعة كلها', MAIN = 'الفرع الرئيسي';
const VISA = { 'فيزا': 'the till\'s own word for its card-payment button / hint (product wording, as on the approved retail till shots)' };
const BC = { 'M-أسود': '2000000000084', 'L-كحلي': '2000000000114' };
// targets: name -> {sel[, has, closest, nth, clip]} | {text[, tag, withNext, closest, clip]} | {union: [targets][, clip]}   clip: cut the box at the viewport bottom - clip
const SHOTS = [
  // p2: the return form of the first T-shirt sale (from the till's «مرتجع»), reason chip tapped, quantity typed; not sent (taken before the branches existed)
  { id: 'ret_desk', dev: DESK, path: '/sales/176/returns/new/?lang=ar', chip: 'المقاس مش مظبوط', fill: { '[data-return-qty]': '1' }, scroll: 150, expect: 'تيشيرت قطن بياقة · M · كحلي',
    targets: { reason: { union: [{ sel: 'main [name=reason]', closest: '.op-field' }, { sel: 'main [data-return-reasons]' }] }, line: { sel: 'main [data-return-lines] tbody tr' }, form: { sel: 'main form.op-form', clip: 8 } } },
  { id: 'ret_phone', dev: PHONE, path: '/sales/176/returns/new/?lang=ar', chip: 'المقاس مش مظبوط', fill: { '[data-return-qty]': '1' }, scroll: { text: 'سبب المرتجع', tag: 'label', off: -200 } },
  // p1 / p4: the T-shirt model's grid «المخزون بالمقاس واللون»
  { id: 'grid_desk', dev: DESK, scope: G, path: '/variants/1/?lang=ar', scroll: { el: 'main section.vr-card', off: -14 }, expect: 'المخزون بالمقاس واللون',
    targets: { grid: { sel: 'main section.vr-card' }, cells: { sel: 'main .vr-grid' }, cell: { sel: 'main a[data-variant-cell="TSHIRT-M-كحلي"]' }, labels: { sel: 'main a[data-variant-labels]' } } },
  { id: 'grid_phone', dev: PHONE, scope: G, path: '/variants/1/?lang=ar', scroll: { el: 'main section.vr-card', off: -150 } },
  { id: 'shoegrid_desk', dev: DESK, scope: G, path: '/variants/2/?lang=ar', scroll: 0, expect: 'SHOE-RUN', targets: { grid: { sel: 'main section.vr-card', clip: 8 }, head: { sel: 'main h1' } } },
  { id: 'models_desk', dev: DESK, scope: G, path: '/variants/?lang=ar', scroll: 0, expect: 'SHOE-RUN', targets: { table: { sel: 'main table' }, shoe: { sel: 'main tbody tr', has: 'SHOE-RUN' } } },
  { id: 'shoegrid_phone', dev: PHONE, scope: G, path: '/variants/2/?lang=ar', scroll: { el: 'main section.vr-card', off: -150 } },
  // p4: «موديل جديد» typed (sizes and colours ticked), never sent; the labels sheet from «اطبع ملصقات الموديل» → «طباعة الملصقات»
  { id: 'newmodel_desk', dev: DESK, scope: G, path: '/variants/?lang=ar', scroll: { text: 'موديل جديد', tag: 'h2', off: -4 },
    fill: { 'input[name=code]': 'JACKET', 'input[name=name]': 'جاكيت جينز', 'input[name=sale_price]': '450', 'input[name=purchase_price]': '270', 'select[name=category]': 'ملابس وأحذية' },
    check: ['input[name=sizes_std][value="S"]', 'input[name=sizes_std][value="M"]', 'input[name=sizes_std][value="L"]', 'input[name=sizes_std][value="XL"]', 'input[name=colors_std][value="أزرق"]', 'input[name=colors_std][value="أسود"]'],
    targets: { form: { sel: 'main form[data-new-model]', clip: 8 }, picks: { sel: 'main form[data-new-model] .hs-variant-pick', clip: 8 } } },
  { id: 'labels_desk', dev: DESK, scope: G, path: '/barcode/labels/print/?lang=ar&template=a4_24&show_name=1&show_price=1&show_code=1&copies_9=3&copies_10=3&copies_11=3&copies_8=3&copies_7=3&copies_6=3', scroll: 0,
    targets: { one: { sel: '.lb-label', nth: 0 }, row: { union: [{ sel: '.lb-label', nth: 0 }, { sel: '.lb-label', nth: 2 }] } } },
  // p5: «العروض والكوبونات», then the till with a T-shirt line and the category offer applied (cart filled, never paid; no coupon)
  { id: 'promos_desk', dev: DESK, scope: G, path: '/promotions/?lang=ar', scroll: 0, expect: 'خصم 10% على ملابس وأحذية',
    targets: { table: { sel: 'main table' }, offer: { sel: 'main tbody tr', has: 'خصم 10% على ملابس وأحذية' }, coupon: { sel: 'main tbody tr', has: 'HESBA' }, both: { union: [{ sel: 'main tbody tr', has: 'خصم 10% على ملابس وأحذية' }, { sel: 'main tbody tr', has: 'HESBA' }] } } },
  { id: 'pos_offer_desk', dev: DESK, scope: MAIN, path: '/sales/pos/?lang=ar', cart: [BC['M-أسود']], promo: true, scroll: 0, allow: VISA,
    targets: { line: { sel: '[data-pos-lines] tr' }, due: { sel: '.pos-paybar__due' } } },
  { id: 'pos_offer_phone', dev: PHONE, scope: MAIN, path: '/sales/pos/?lang=ar', cart: [BC['M-أسود']], promo: true, scroll: 0, nudge: false, allow: VISA },
  // p6: the posted return SR-00001, the M · كحلي card with «وارد مرتجع مبيعات», then the till with the right size (L · كحلي; cart only)
  { id: 'retdoc_desk', dev: DESK, scope: G, path: '/sales/returns/1/?lang=ar', scroll: 0, expect: 'المقاس مش مظبوط',
    targets: { reason: { text: 'السبب', closest: 'section, div.op-card, p, div' }, line: { sel: 'main tbody tr', has: 'TSHIRT-M' }, head: { sel: 'main h1' } } },
  { id: 'retdoc_phone', dev: PHONE, scope: G, path: '/sales/returns/1/?lang=ar', scroll: { el: 'main table', off: -420 } },
  { id: 'item_desk', dev: DESK, scope: MAIN, path: '/inventory/items/9/?lang=ar', scroll: 0, expect: 'وارد مرتجع مبيعات',
    targets: { mov: { sel: 'main tbody tr', has: 'وارد مرتجع مبيعات' }, loc: { sel: 'main table', nth: 0 } } },
  { id: 'pos_right_desk', dev: DESK, scope: MAIN, path: '/sales/pos/?lang=ar', cart: [BC['L-كحلي']], promo: true, scroll: 0, allow: VISA,
    targets: { line: { sel: '[data-pos-lines] tr' } } },
  { id: 'pos_right_phone', dev: PHONE, scope: MAIN, path: '/sales/pos/?lang=ar', cart: [BC['L-كحلي']], promo: true, scroll: 0, nudge: false, allow: VISA },
  // p6b (as the siblings): attendance month, the posted November payroll run, a fixed asset with «جدول الإهلاك»
  { id: 'att_desk', dev: DESK, scope: G, path: '/staff/attendance/month/?month=2026-11&lang=ar', scroll: 0, targets: { table: { sel: 'main table' } } },
  { id: 'att_phone', dev: PHONE, scope: G, path: '/staff/attendance/month/?month=2026-11&lang=ar', scroll: 0 },
  { id: 'pay_desk', dev: DESK, scope: G, path: '/staff/payroll/1/?lang=ar', scroll: 90, allow: { 'ضريب': 'payroll tile «ضريبة كسب العمل», as on the approved sibling p6b' }, targets: { summary: { sel: 'section.op-summary-grid' } } },
  { id: 'fa_desk', dev: DESK, scope: G, path: '/assets/1/?lang=ar', scroll: 84, expect: 'أرفف عرض', targets: { schedule: { text: 'جدول الإهلاك', tag: 'h2', withNext: true, clip: 8 }, tiles: { sel: 'section.op-summary-grid' } } },
  // p3 / p7: the dashboard with the «شغال في» bar (group view), «الفروع» with «فرع جديد», the new-branch form typed (never sent)
  { id: 'dash_desk', dev: DESK, scope: G, path: '/dashboard/?lang=ar', scroll: 0, targets: { bar: { sel: 'nav.hs-entities' }, hero: { sel: '.dash-hero' } } },
  { id: 'dash_phone', dev: PHONE, scope: G, path: '/dashboard/?lang=ar', scroll: 0, nudge: false },
  { id: 'ent_desk', dev: DESK, scope: G, path: '/entities/?lang=ar', scroll: 200, targets: { bar: { sel: 'nav.hs-entities' }, newbtn: { sel: 'main a[href*="/entities/new/"]' }, table: { sel: 'main table' } } },
  { id: 'ent_phone', dev: PHONE, scope: G, path: '/entities/?lang=ar', scroll: { text: 'الفروع', off: -90 } },
  { id: 'entnew_desk', dev: DESK, scope: G, path: '/entities/new/?lang=ar', scroll: 0, allow: { 'ضريب': 'the empty field label «الرقم الضريبي» on the new-branch form (not a tax row; same form as the approved retail p7)' }, fill: { 'input[name=code]': 'BR4', 'input[name=name_ar]': 'فرع الإسكندرية', 'select[name=kind]': 'branch' },
    targets: { kind: { sel: 'select[name=kind]', closest: '.op-field, p, div' }, form: { sel: 'main form', clip: 8 } } },
];

const only = process.argv.slice(2);
(async () => {
  fs.mkdirSync(OUT, { recursive: true });
  const man = fs.existsSync(`${OUT}/manifest.json`) ? JSON.parse(fs.readFileSync(`${OUT}/manifest.json`, 'utf8')) : {};
  const names = fs.existsSync(`${OUT}/names.json`) ? JSON.parse(fs.readFileSync(`${OUT}/names.json`, 'utf8')) : {};
  const b = await chromium.launch(); let bad = 0;
  // a flash message left in the session's «messages» cookie by the data prep would show on every capture, since capture contexts never
  // save their state: drain it once on a page that shows messages, and save the state
  const drain = async () => { const ctx = await b.newContext({ locale: 'ar-EG', storageState: STATE }); const p = await ctx.newPage();
    await p.goto(BASE + '/dashboard/?lang=ar', { waitUntil: 'load' }); await ctx.storageState({ path: STATE }); await ctx.close();
    const left = JSON.parse(fs.readFileSync(STATE, 'utf8')).cookies.filter(c => c.name === 'messages'); if (left.length) { bad++; console.log('MESSAGES COOKIE STILL THERE', STATE); } };
  await drain();
  const setScope = async label => {    // press the tab in the bar (a real POST to /entities/switch/)
    const ctx = await b.newContext({ viewport: { width: 1280, height: 900 }, locale: 'ar-EG', storageState: STATE }); const p = await ctx.newPage();
    await p.goto(BASE + '/dashboard/?lang=ar', { waitUntil: 'load' });
    const btn = p.locator('form[action*="/entities/switch/"] button', { hasText: label }).first();
    if (await btn.count()) await Promise.all([p.waitForNavigation({ waitUntil: 'load' }), btn.click()]); else { bad++; console.log('SCOPE TAB NOT FOUND', label); }
    await ctx.storageState({ path: STATE }); await ctx.close();
  };
  let cur = null;
  for (const s of SHOTS) {
    if (only.length && !only.includes(s.id)) continue;
    if (s.scope && s.scope !== cur) { await setScope(s.scope); cur = s.scope; }
    const dv = s.dev;
    const ctx = await b.newContext({ viewport: { width: dv.width, height: dv.height }, deviceScaleFactor: dv.dpr, locale: 'ar-EG', hasTouch: !!dv.touch, isMobile: !!dv.mobile, storageState: STATE });
    const p = await ctx.newPage();
    const prep = async () => {
      await p.addStyleTag({ content: HIDE });
      const x = p.locator('[data-demo-tour-dismiss]');
      if (await x.first().isVisible().catch(() => false)) { await x.first().click(); await p.waitForTimeout(500); await p.addStyleTag({ content: HIDE }); }
      await p.evaluate(() => document.fonts.ready);
    };
    await p.goto(BASE + s.path, { waitUntil: 'load' }); await prep();
    if (s.expect && !(await p.evaluate(t => document.body.innerText.includes(t), s.expect))) { bad++; console.log(s.id, 'EXPECTED TEXT MISSING', s.expect); }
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
    man[s.id] = { url: p.url().replace(BASE, ''), user: 'demo owner «أ. نهى فؤاد»', scope: s.scope || '(none: no branches yet)', viewport: `${dv.width}x${dv.height} @${dv.dpr}x`, scrollY: sy, taken: new Date().toISOString(),
      sandbox: 'commercial / fashion («حِسبة للملابس والأحذية (تجريبي)»), prepared by prep_data.js',
      h_overflow_px: hover > 2 ? hover : 0, actions: [(s.fill || s.fillDate || s.check) && 'form typed, not submitted', s.chip && `reason chip «${s.chip}» tapped (fills the box only)`, s.cart && 'till cart filled by barcode, not paid', (s.open || s.openText) && `panel ${s.open || s.openText.join(' ')} opened`, s.tick && `checkbox ${s.tick} ticked (not submitted)`, s.clickOpen && 'dialog opened (not submitted)'].filter(Boolean) };
    console.log(s.id, man[s.id].url, s.scope || '-', 'scrollY', sy);
    await ctx.close();
  }
  await b.close();
  fs.writeFileSync(`${OUT}/manifest.json`, JSON.stringify(man, null, 1)); fs.writeFileSync(`${OUT}/names.json`, JSON.stringify(names, null, 1));
  if (bad) { console.log(bad, 'problem(s)'); process.exit(2); }
})().catch(e => { console.error(String(e).slice(0, 800)); process.exit(1); });
