// Contracting promo demo data, made through the product's own screens as the sandbox owner (scratch demo box only).
// usage: node prep_data.js <step> [<step> ...]     state: explore/state-general.json
// steps (in order): projects dates staff assets   (dates: the new projects' start / end dates through each project's «تعديل المشروع» form;
//   the first run of `projects` set them on the hidden field only, which the page's date box overwrote with today / blank)
//   all = every step in that order.  look <path> = dump one page (text + full screenshot) to explore/look.*
const { chromium } = require('playwright'); const fs = require('fs');
const BASE = process.env.BASE || 'http://127.0.0.1:8093'; const STATE = process.env.STATE || 'explore/state-general.json';
const ORDER = ['projects', 'dates', 'staff', 'assets'];
let steps = process.argv.slice(2); if (steps[0] === 'all') steps = ORDER;
const log = (...a) => { console.log(...a); fs.appendFileSync('explore/prep_log.txt', new Date().toISOString() + ' ' + a.join(' ') + '\n'); };
(async () => {
  const b = await chromium.launch();
  const ctx = await b.newContext({ viewport: { width: 1280, height: 900 }, locale: 'ar-EG', storageState: STATE });
  const p = await ctx.newPage(); p.on('dialog', d => { log('dialog accepted:', d.message().slice(0, 120)); d.accept(); });
  const go = async u => { await p.goto(BASE + u, { waitUntil: 'load' }); const x = p.locator('[data-demo-tour-dismiss]'); if (await x.first().isVisible().catch(() => false)) await x.first().click(); };
  const errors = async () => p.evaluate(() => Array.from(document.querySelectorAll('.errorlist, .op-error, [role=alert], .field-error, .errors, .alert-error, .messages .error')).map(e => e.innerText.trim()).filter(Boolean).join(' | ').slice(0, 300));
  const click = async loc => { await Promise.all([p.waitForNavigation({ waitUntil: 'load' }), loc.click()]); };
  const submitMain = async () => click(p.locator('main form[method=post] button[type=submit], form[method=post]:not([action]) button[type=submit]').last());
  const text = async () => p.evaluate(() => (document.querySelector('main') || document.body).innerText);
  const scope = async label => {   // press a tab of the «شغال في» bar (a real POST to /entities/switch/)
    await go('/dashboard/?lang=ar');
    const btn = p.locator('form[action*="/entities/switch/"] button', { hasText: label }).first();
    if (await btn.count()) await click(btn); else log('scope tab not found:', label);
  };
  const optionLabel = async (sel, starts) => p.evaluate(([s, t]) => { const o = Array.from(document.querySelector(s).options).find(o => o.text.trim().startsWith(t)); return o ? o.text : null; }, [sel, starts]);

  // the product's date field: a visible dd/mm/yyyy text box that fills a hidden ISO input; type into the visible one, then check the hidden value
  const setDate = async (f, name, iso) => { const [y, m, d] = iso.split('-'); const box = f.locator(`input[name=${name}]`).locator('xpath=..').locator('input.hs-date__text');
    await box.fill(`${d}/${m}/${y}`); await box.press('Tab'); const got = await f.locator(`input[name=${name}]`).inputValue(); if (got !== iso) log('DATE NOT SET', name, iso, 'got', got); };
  for (const step of steps) {
    log('== step', step);
    if (step === 'projects') {   // more sites: three plain projects through the list page's own «مشروع جديد» form, clients from the demo's customers
      const P = [['برج إداري - المعادي', 'شركة النور للتطوير العقاري', '4850000', 'المعادي، القاهرة', '2026-09-01', '2027-12-31'],
                 ['مجمع عيادات - أكتوبر', 'شركة الدلتا للاستثمار', '2640000', '6 أكتوبر، الجيزة', '2026-10-15', '2027-09-30'],
                 ['مخازن لوجستية - العاشر', 'شركة النور للتطوير العقاري', '3275000', 'العاشر من رمضان، الشرقية', '2026-11-01', '2027-08-31']];
      for (const [name, client, value, site, start, endd] of P) {
        await go('/projects/?lang=ar'); if ((await text()).includes(name)) { log('exists', name); continue; }
        const f = p.locator('main form[data-project-form]');
        await f.locator('[name=name]').fill(name); await f.locator('select[name=customer]').selectOption({ label: client });
        await f.locator('[name=contract_value]').fill(value); await f.locator('[name=site]').fill(site);
        await setDate(f, 'start_date', start); await setDate(f, 'end_date', endd);
        await f.locator('select[name=status]').selectOption('active');
        await click(f.locator('button[type=submit]').last()); log(name, '->', p.url().replace(BASE, ''), await errors());
      }
      await go('/projects/?lang=ar'); log('projects list:', (await text()).split('\n').filter(l => /^P-\d{4}/.test(l.trim()) || /\t/.test(l)).slice(0, 12).join(' | '));
    }
    if (step === 'dates') {
      const D = { 'برج إداري - المعادي': ['2026-09-01', '2027-12-31'], 'مجمع عيادات - أكتوبر': ['2026-10-15', '2027-09-30'], 'مخازن لوجستية - العاشر': ['2026-11-01', '2027-08-31'] };
      await go('/projects/?lang=ar');
      const links = await p.evaluate(names => Array.from(document.querySelectorAll('main tr')).map(r => [r.innerText, r.querySelector('a') && r.querySelector('a').getAttribute('href')]).filter(([t]) => names.some(n => t.includes(n))), Object.keys(D));
      for (const [t, href] of links) {
        const name = Object.keys(D).find(n => t.includes(n)); await go(href);
        const f = p.locator('main form', { has: p.locator('input[name=end_date]') }).last();
        await setDate(f, 'start_date', D[name][0]); await setDate(f, 'end_date', D[name][1]);
        await click(f.locator('button[type=submit]').last()); log(name, 'dates', D[name].join(' -> '), p.url().replace(BASE, ''), await errors());
      }
    }
    if (step === 'staff') {   // the two «مندوب عملاء» get contracting jobs, through each employee's own page
      for (const [pk, title] of [[1, 'أمين مخزن'], [2, 'مهندسة تنفيذ']]) {
        await go(`/staff/${pk}/?lang=ar`); const f = p.locator('main form', { has: p.locator('input[name=title]') }).first();
        await f.locator('input[name=title]').evaluate(i => { let e = i; while (e) { if (e.tagName === 'DETAILS') e.open = true; if (e.hidden) e.hidden = false; e = e.parentElement; } });   // the edit form sits in a closed «تعديل» panel
        const was = await f.locator('input[name=title]').inputValue(); await f.locator('input[name=title]').fill(title);
        await click(f.locator('button[type=submit]').first()); log(`employee ${pk}: ${was} -> ${title}`, p.url().replace(BASE, ''), await errors());
      }
    }
    if (step === 'assets') {     // three plain contracting machines, in service months back, already owned (no cash moves)
      const A = [['حفّار', 'معدات وماكينات', '2026-03-01', '850000', '85000', '96'], ['خلاطة خرسانة', 'معدات وماكينات', '2026-05-01', '180000', '15000', '60'], ['سقالات معدنية', 'معدات وماكينات', '2026-06-01', '95000', '5000', '48']];
      for (const [name, kind, start, cost, salvage, life] of A) {
        await go('/assets/?lang=ar'); if ((await text()).includes(name)) { log('exists', name); continue; }
        const f = p.locator('main form', { has: p.locator('input[type=submit], button', { hasText: 'تسجيل' }) }).last();
        const fields = await f.evaluate(fm => Array.from(fm.querySelectorAll('input,select,textarea')).map(e => e.name + ':' + e.type));
        const set = async (rx, v) => { const n = fields.map(x => x.split(':')).find(([nm]) => rx.test(nm)); if (!n) { log('no field', rx); return; }
          const el = f.locator(`[name="${n[0]}"]`); if (n[1].startsWith('select')) { try { await el.selectOption({ label: v }); } catch { const opts = await el.evaluate(s => Array.from(s.options).map(o => o.text)); log('options of', n[0], opts.join(' / ')); throw new Error('no option ' + v); } } else await el.fill(v); };
        await set(/^name$/, name); await set(/^category$/, kind); await set(/^cost$/, cost); await set(/^salvage_value$/, salvage); await set(/^useful_months$/, life);
        await f.evaluate((fm, d) => { fm.querySelector('input[name=in_service_on]').value = d; const [y, m, dd] = d.split('-'); fm.querySelectorAll('input[type=text]:not([name])').forEach(e => { e.value = `${dd}/${m}/${y}`; }); }, start);
        await set(/^cashbox$/, 'لا (أصل موجود قبل كده)');
        await click(f.locator('button[type=submit]').last()); log(name, '->', p.url().replace(BASE, ''), await errors());
      }
    }
    if (step === 'look') { await go(process.argv[3]); log(p.url()); fs.writeFileSync('explore/look.txt', await p.evaluate(() => document.body.innerText)); await p.screenshot({ path: 'explore/look.png', fullPage: true }); break; }
  }
  await ctx.storageState({ path: STATE });
  await b.close();
})().catch(e => { console.error(String(e).slice(0, 800)); process.exit(1); });
