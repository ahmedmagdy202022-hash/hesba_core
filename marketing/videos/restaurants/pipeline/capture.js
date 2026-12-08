// Restaurant promo: capture every real screen: node capture.js [shot ids...]
// Adapted from ../video-retail/capture_p2.js. Needs the local demo (./serve.sh, port 8097) and the sandbox explore/state-restaurant.json,
// prepared with prep_data.js. The «شغال في» scope lives in the session, so shots run in order and each first presses its own tab
// (shots with scope null are taken before the branches exist: no bar to press).
// Output: shots/<id>.png + .txt (visible text of the page) + .rects.json (named target boxes, CSS px of the viewport) + manifest.json + names.json.
// Nothing is ever submitted here: forms are only typed, a dialog / panel only opened, a checkbox only ticked.
const { chromium } = require('playwright');
const fs = require('fs');
const BASE = process.env.BASE || 'http://127.0.0.1:8097';
const OUT = 'shots', STATE = 'explore/state-restaurant.json';
const HIDE = `.fr-demobar,[data-demo-bar],.hs-feedback-fab,.hs-feedback,.hs-hello,[data-hello],.ai-sample,[data-ai-sample]{display:none!important}
html{scroll-behavior:auto!important} *{caret-color:transparent!important}
.set-nav__link.is-todo .set-nav__status{display:none!important} .set-nav__link.is-todo::before,.set-nav__link.is-todo::after,.set-nav__link.is-todo .set-nav__label::before,.set-nav__link.is-todo .set-nav__label::after{display:none!important}`;
// demo chrome that must never be visible, and real names (brief: banks, couriers, delivery platforms, the landmark) + tax wording
const BANNED = ['ملاحظاتك', 'ديمو', 'أهلاً بيك', 'رد تجريبي', 'جرّب دلوقتي', 'DEMO-AI', 'البنك الأهلي', 'بنك مصر', 'التجاري الدولي', 'بوسطة', 'رابعة', 'elmenus', 'Talabat', 'الضريبة'];
const EXACT = ['طلبات'];   // the platform's name: only as a whole text («طلبات مفتوحة» and «الطاولات والطلبات» are product wording)
const DESK = { width: 1024, height: 642, dpr: 3 };
const PHONE = { width: 390, height: 844, dpr: 3, touch: true, mobile: true };
const G = 'المجموعة كلها', MAIN = 'الفرع الرئيسي';
const BAR = { sel: 'nav.hs-entities' };
// targets: name -> {sel[, has, closest, nth]} | {text[, tag, withNext, closest]} | {union: [targets]}
const SHOTS = [
  // taken first, right after the box is made: the kitchen tickets' ages count from the template's build time (fresh / amber / red)
  { id: 'kitchen_desk', dev: DESK, scope: null, path: '/restaurant/kitchen/?lang=ar', scroll: 0, expect: 'شاشة المطبخ',
    targets: { tabs: { union: [{ sel: 'a,button', has: 'كل المحطات', exact: true }, { sel: 'a,button', has: 'المشروبات', exact: true }] }, ticket: { sel: 'article, .kds-ticket, [data-ticket]', has: 'كفتة', nth: 0 } } },
  { id: 'kitchen_phone', dev: PHONE, scope: null, path: '/restaurant/kitchen/?lang=ar', scroll: 0, nudge: false },
  // p1
  { id: 'board_desk', dev: DESK, scope: MAIN, path: '/restaurant/?lang=ar', scroll: { el: '.rs-tables', off: -14 }, expect: 'تيك أواي ودليفري مفتوحة',
    targets: { tables: { sel: '.rs-tables' }, togo: { text: 'تيك أواي ودليفري مفتوحة', tag: 'h2', withNext: true } } },
  { id: 'board_phone', dev: PHONE, scope: MAIN, path: '/restaurant/?lang=ar', scroll: { el: '.rs-tables', off: -150 } },
  // p3
  { id: 'dash_top_desk', dev: DESK, scope: G, path: '/dashboard/?lang=ar', scroll: 0, targets: { bar: BAR } },
  { id: 'dash_rest_desk', dev: DESK, scope: G, path: '/dashboard/?lang=ar', scroll: { text: 'الصالة والمطبخ دلوقتي', off: -40 }, targets: { floor: { text: 'الصالة والمطبخ دلوقتي', closest: 'section, article, .op-card, .dash-card' } } },
  { id: 'dash_phone', dev: PHONE, scope: G, path: '/dashboard/?lang=ar', scroll: 0 },
  // p4
  { id: 'order9_desk', dev: DESK, scope: MAIN, path: '/restaurant/orders/9/?lang=ar', scroll: { text: 'الطاولة 4', tag: 'h2,h3', off: -2 }, expect: 'الطاولة 4',
    targets: { lines: { union: [{ text: 'راح المطبخ', nth: 0, closest: 'li, .rs-line' }, { text: 'راح المطبخ', nth: 2, closest: 'li, .rs-line' }] }, send: { sel: 'form:has(input[name=action][value=send]) button' } } },
  { id: 'order9_phone', dev: PHONE, scope: MAIN, path: '/restaurant/orders/9/?lang=ar', scroll: { el: '.rs-bill', off: -80 } },
  // p5: «أجزاء الحساب» + «ادفع جزء»; the bill's payment block with the merge panel opened (no tax wording there); the check scrolled so «قبل الضريبة» is below the screen
  { id: 'parts_desk', dev: DESK, scope: MAIN, path: '/restaurant/orders/13/?lang=ar', scroll: { el: 'section[data-parts]', off: -250 }, expect: 'الطاولة 5',
    targets: { parts: { union: [{ sel: 'section[data-parts]' }, { sel: 'main button, main a', has: 'ادفع جزء', exact: true }] } } },
  { id: 'merge_desk', dev: DESK, scope: MAIN, path: '/restaurant/orders/13/?lang=ar', openText: ['details', 'ادمج'], scroll: { el: 'form[data-merge]', off: -330 }, expect: 'الطاولة 5',
    targets: { merge: { sel: 'form[data-merge]' } } },
  { id: 'paybox_desk', dev: DESK, scope: MAIN, path: '/restaurant/orders/13/?lang=ar', scroll: { text: 'الحساب', tag: 'h2,h3', off: -10 }, expect: 'الطاولة 5',
    targets: { split: { sel: '[data-split]' }, pay: { union: [{ sel: 'main select[name=cashbox]' }, { sel: '[data-split]' }] } } },
  { id: 'check_desk', dev: DESK, scope: MAIN, path: '/restaurant/orders/12/check/?lang=ar', scroll: 49, expect: 'الشيك',
    targets: { service: { text: 'خدمة', closest: 'tr, p, div, li' }, title: { text: 'الشيك' } } },
  { id: 'order13_phone', dev: PHONE, scope: MAIN, path: '/restaurant/orders/13/?lang=ar', scroll: { el: 'section[data-parts]', off: -330 } },
  // p6
  { id: 'costs_desk', dev: DESK, scope: MAIN, path: '/restaurant/costs/?lang=ar', scroll: 0, expect: 'تكلفة الأطباق',
    targets: { kofta: { sel: 'main tr', has: 'كفتة مشوية' }, kofta_nums: { rowcols: 'كفتة مشوية', cols: ['سعر البيع', 'تكلفة الطبق', 'الهامش'] } } },
  { id: 'costs_phone', dev: PHONE, scope: MAIN, path: '/restaurant/costs/?lang=ar', scroll: 0 },
  { id: 'dish_desk', dev: DESK, scope: MAIN, path: '/restaurant/costs/10/?lang=ar', scroll: { text: 'الإضافات والاختيارات', tag: 'h2', off: -153 }, expect: 'الخصم من المخزن',
    targets: { switch: { sel: 'main button', has: 'اخصم الخامات لما الطبق يتباع' }, card: { text: 'الخصم من المخزن', closest: 'section, article, .op-card' } } },
  // p6b (as the retail video)
  { id: 'att_desk', dev: DESK, scope: G, path: '/staff/attendance/month/?month=2026-11&lang=ar', scroll: 0, targets: { table: { sel: 'main table' } } },
  { id: 'att_phone', dev: PHONE, scope: G, path: '/staff/attendance/month/?month=2026-11&lang=ar', scroll: 0 },
  { id: 'pay_desk', dev: DESK, scope: G, path: '/staff/payroll/1/?lang=ar', scroll: 90, targets: { summary: { sel: 'section.op-summary-grid' } } },
  { id: 'fa_desk', dev: DESK, scope: G, path: '/assets/1/?lang=ar', scroll: 84, targets: { schedule: { text: 'جدول الإهلاك', tag: 'h2', withNext: true, clip: 8 }, tiles: { sel: 'section.op-summary-grid' } } },
  // p7
  { id: 'ent_desk', dev: DESK, scope: G, path: '/entities/?lang=ar', scroll: 200, targets: { bar: BAR, newbtn: { sel: 'main a[href*="/entities/new/"]' }, table: { sel: 'main table' } } },
  { id: 'ent_phone', dev: PHONE, scope: G, path: '/entities/?lang=ar', scroll: { text: 'الفروع', off: -90 } },
  { id: 'entnew_desk', dev: DESK, scope: G, path: '/entities/new/?lang=ar', scroll: 0, fill: { 'input[name=code]': 'BR4', 'input[name=name_ar]': 'فرع التجمع', 'select[name=kind]': 'branch' }, targets: { kind: { sel: 'select[name=kind]', closest: '.op-field, p, div' }, form: { sel: 'main form' } } },
  { id: 'gboard_desk', dev: DESK, scope: G, path: '/restaurant/?lang=ar', scroll: { text: 'فرع المعادي', tag: 'h2', off: -14 },
    targets: { groups: { union: [{ text: 'فرع المعادي', tag: 'h2', closest: 'section' }, { text: 'فرع الشيخ زايد', tag: 'h2', closest: 'section' }] } } },
  { id: 'gboard_phone', dev: PHONE, scope: G, path: '/restaurant/?lang=ar', scroll: { text: 'فرع المعادي', tag: 'h2', off: -90 } },
];

const only = process.argv.slice(2);
(async () => {
  fs.mkdirSync(OUT, { recursive: true });
  const man = fs.existsSync(`${OUT}/manifest.json`) ? JSON.parse(fs.readFileSync(`${OUT}/manifest.json`, 'utf8')) : {};
  const names = fs.existsSync(`${OUT}/names.json`) ? JSON.parse(fs.readFileSync(`${OUT}/names.json`, 'utf8')) : {};
  const b = await chromium.launch(); let bad = 0;
  const setScope = async label => {    // press the tab in the bar (a real POST to /entities/switch/)
    const ctx = await b.newContext({ viewport: { width: 1280, height: 900 }, locale: 'ar-EG', storageState: STATE }); const p = await ctx.newPage();
    await p.goto(BASE + '/dashboard/?lang=ar', { waitUntil: 'load' });
    const btn = p.locator('form[action*="/entities/switch/"] button', { hasText: label }).first();
    if (!(await btn.count())) { bad++; console.log('SCOPE TAB NOT FOUND', label); } else await Promise.all([p.waitForNavigation({ waitUntil: 'load' }), btn.click()]);
    await ctx.storageState({ path: STATE }); await ctx.close();
  };
  // a flash message left in the session's «messages» cookie by the data prep (e.g. «اتبعتت تذكرة المطبخ رقم 1.») would show on every
  // capture, since capture contexts never save their state: drain it once on a page that shows messages, and save the state
  const drain = async () => { const ctx = await b.newContext({ locale: 'ar-EG', storageState: STATE }); const p = await ctx.newPage();
    await p.goto(BASE + '/restaurant/costs/?lang=ar', { waitUntil: 'load' }); await ctx.storageState({ path: STATE }); await ctx.close();
    const left = JSON.parse(fs.readFileSync(STATE, 'utf8')).cookies.filter(c => c.name === 'messages'); if (left.length) { bad++; console.log('MESSAGES COOKIE STILL THERE'); } };
  await drain();
  let cur;
  for (const s of SHOTS) {
    if (only.length && !only.includes(s.id)) continue;
    if (s.scope && s.scope !== cur) { await setScope(s.scope); await drain(); cur = s.scope; }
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
    if (s.fill) for (const [sel, v] of Object.entries(s.fill)) { if (sel.startsWith('select')) await p.selectOption('main ' + sel, v); else await p.fill('main ' + sel, v); }   // typed, never submitted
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
    if (dv.mobile && s.scope) await p.evaluate(label => { const b = Array.from(document.querySelectorAll('nav.hs-entities button, nav.hs-entities a, nav.hs-entities span')).find(e => e.innerText.trim() === label);
      if (b) { const nav = b.closest('nav'); const scroller = [nav, ...nav.querySelectorAll('*')].find(e => e.scrollWidth > e.clientWidth + 2) || nav; const r = b.getBoundingClientRect(), n = scroller.getBoundingClientRect(); scroller.scrollLeft += (r.left + r.width / 2) - (n.left + n.width / 2); } }, s.scope);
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
    const hitsVis = [...BANNED.filter(w => vis.some(t => t.includes(w))), ...EXACT.filter(w => vis.some(t => t === w))];
    const hitsDom = [...BANNED.filter(w => dom.includes(w)), ...EXACT.filter(w => dom.split('\n').some(t => t.trim() === w))];
    names[s.id] = { visible: hitsVis, dom_only: hitsDom.filter(w => !hitsVis.includes(w)) };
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
          else if (t.text) { const leaves = Array.from(document.querySelectorAll('body *')).filter(e => e.children.length === 0 && e.textContent.trim().startsWith(t.text) && e.getBoundingClientRect().width); const leaf = leaves[t.nth || 0]; el = leaf && (t.closest ? leaf.closest(t.closest) || leaf : leaf); }
          return el ? box(el) : null;
        };
        const o = {}; for (const [k, t] of Object.entries(T)) { const r = one(t); if (r) o[k] = r; } return o;
      }, s.targets);
      for (const k of Object.keys(s.targets)) if (!rects[k]) { bad++; console.log(s.id, 'TARGET NOT FOUND', k); }
      fs.writeFileSync(`${OUT}/${s.id}.rects.json`, JSON.stringify(Object.fromEntries(Object.entries(rects).map(([k, v]) => [k, v.map(n => Math.round(n))]))));
    }
    man[s.id] = { url: p.url().replace(BASE, ''), scope: s.scope || '(before branches)', viewport: `${dv.width}x${dv.height} @${dv.dpr}x`, scrollY: sy, taken: new Date().toISOString(),
      sandbox: 'restaurants / restaurant («مطعم حِسبة التجريبي»), prepared by prep_data.js', role: 'sandbox owner «الشيف كريم عادل»',
      h_overflow_px: hover > 2 ? hover : 0, actions: [s.fill && 'form typed, not submitted', (s.open || s.openText) && `panel ${s.open || s.openText.join(' ')} opened`, s.tick && `checkbox ${s.tick} ticked (not submitted)`, s.clickOpen && 'dialog opened (not submitted)'].filter(Boolean) };
    console.log(s.id, man[s.id].url, 'scope', man[s.id].scope, 'scrollY', sy);
    await ctx.close();
  }
  await b.close();
  fs.writeFileSync(`${OUT}/manifest.json`, JSON.stringify(man, null, 1)); fs.writeFileSync(`${OUT}/names.json`, JSON.stringify(names, null, 1));
  if (bad) { console.log(bad, 'problem(s)'); process.exit(2); }
})().catch(e => { console.error(String(e).slice(0, 800)); process.exit(1); });
