// Fashion promo demo data, made through the product's own screens as the sandbox owner «أ. نهى فؤاد» (scratch demo box only).
// usage: node prep_data.js <step> [<step> ...]     state: explore/state-fashion.json      log: explore/prep_log.txt
// Order matters (see README): buttons sale1 sellout  -> node capture.js ret_desk ret_phone (the p2 return form, typed, not sent) ->
//   return sale2 shoes modules staff salaries punches payroll postpayroll assets entities locations cashboxes rename
//   (the till sales and the return run before the branches exist, so the till sells from the main warehouse with no «شغال في» tab to press)
//   look <path> = dump one page (text + full screenshot) to explore/look.*
const { chromium } = require('playwright'); const fs = require('fs');
const BASE = process.env.BASE || 'http://127.0.0.1:8091'; const STATE = process.env.STATE || 'explore/state-fashion.json';
const steps = process.argv.slice(2);
const log = (...a) => { console.log(...a); fs.appendFileSync('explore/prep_log.txt', new Date().toISOString() + ' ' + a.join(' ') + '\n'); };
const BC = { 'S-أسود': '2000000000060', 'S-كحلي': '2000000000077', 'M-أسود': '2000000000084', 'M-كحلي': '2000000000091', 'L-أسود': '2000000000107', 'L-كحلي': '2000000000114' };   // read off the grid «المخزون بالمقاس واللون»
(async () => {
  const b = await chromium.launch();
  const ctx = await b.newContext({ viewport: { width: 1280, height: 900 }, locale: 'ar-EG', storageState: STATE });
  const p = await ctx.newPage(); p.on('dialog', d => { log('dialog accepted:', d.message().slice(0, 120)); d.accept(); });
  const go = async u => { await p.goto(BASE + u, { waitUntil: 'load' }); const x = p.locator('[data-demo-tour-dismiss]'); if (await x.first().isVisible().catch(() => false)) await x.first().click(); };
  const errors = async () => p.evaluate(() => Array.from(document.querySelectorAll('.errorlist, .op-error, .op-errors, [role=alert], .field-error, .errors, .alert-error, .op-message-error')).map(e => e.innerText.trim()).filter(Boolean).join(' | ').slice(0, 300));
  const msgs = async () => p.evaluate(() => Array.from(document.querySelectorAll('.op-message, [data-pos-last]')).map(e => e.innerText.trim().replace(/\s+/g, ' ')).join(' | ').slice(0, 300));
  const click = async loc => { await Promise.all([p.waitForNavigation({ waitUntil: 'load' }), loc.click()]); };
  const text = async () => p.evaluate(() => (document.querySelector('main') || document.body).innerText);
  const scope = async label => {   // press a tab of the «شغال في» bar (a real POST to /entities/switch/)
    await go('/dashboard/?lang=ar');
    const btn = p.locator('form[action*="/entities/switch/"] button', { hasText: label }).first();
    if (await btn.count()) await click(btn); else log('scope tab not found:', label);
  };
  // the product's date field: a visible dd/mm/yyyy text box that fills a hidden ISO input; type into the visible one, then check the hidden value
  const setDate = async (f, name, iso) => { const [y, m, d] = iso.split('-'); const box = f.locator(`input[name=${name}]`).locator('xpath=..').locator('input.hs-date__text');
    if (await box.count()) { await box.fill(`${d}/${m}/${y}`); await box.press('Tab'); } else await f.locator(`input[name=${name}]`).evaluate((i, v) => { i.value = v; }, iso);
    const got = await f.locator(`input[name=${name}]`).inputValue(); if (got !== iso) log('DATE NOT SET', name, iso, 'got', got); };
  // one till sale: scan each barcode (Enter), pay cash exactly with «دفع بس» (no receipt tab); logs the till's own confirmation and the offer row
  const sale = async codes => {
    await go('/sales/pos/?lang=ar'); await p.waitForTimeout(600);
    for (const c of codes) { await p.locator('[data-pos-scan]').fill(c); await p.locator('[data-pos-scan]').press('Enter'); await p.waitForTimeout(500); }
    await p.waitForTimeout(1200);   // the offer row is filled by a request to the server
    const promo = await p.evaluate(() => { const r = document.querySelector('[data-pos-promo-row]'); return r && !r.hidden ? r.innerText.replace(/\s+/g, ' ') : '(no offer row)'; });
    const coupon = await p.locator('[data-pos-coupon]').inputValue().catch(() => '');
    await p.locator('[data-cash="exact"]').first().evaluate(e => e.click()); await p.waitForTimeout(300);
    const total = await p.locator('[data-pos-bar-total]').innerText().catch(() => '?');
    await Promise.all([p.waitForNavigation({ waitUntil: 'load' }), p.locator('[data-pos-pay="only"]').first().evaluate(e => e.click())]);
    log('sale', codes.join('+'), '| offer:', promo, '| coupon box:', JSON.stringify(coupon), '| total', total, '->', await msgs(), await errors());
  };
  for (const step of steps) {
    log('== step', step);
    if (step === 'buttons') {   // the till's quick buttons: the shop's own plain items (the seeded list showed the box's car-parts sample items)
      for (const q of ['قميص قطن', 'بنطلون جينز', 'حزام جلد', 'حذاء رياضي', 'شراب قطن']) {
        await go('/sales/pos/buttons/?lang=ar&q=' + encodeURIComponent(q));
        const add = p.locator('main button[data-pos-button-add]').first();   // the first hit under «نتايج البحث»
        if (!(await add.count())) { log('no add button for', q); continue; }
        await click(add); log('quick button', q, await errors());
      }
      await go('/sales/pos/buttons/?lang=ar'); log('buttons page:', (await text()).split('\n').filter(l => l.trim()).slice(0, 40).join(' | ').slice(0, 600));
    }
    if (step === 'sale1') await sale([BC['M-كحلي']]);          // the first T-shirt: M · كحلي (will come back: wrong size)
    if (step === 'sellout') await sale([BC['S-أسود'], BC['S-أسود']]);   // S · أسود sold out (2 pieces): one empty grid cell
    if (step === 'return') {    // return the M · كحلي of the first sale: reason chip «المقاس مش مظبوط», quantity 1, «ترحيل المرتجع»
      const inv = process.argv[process.argv.indexOf('return') + 1] && /^\d+$/.test(process.argv[process.argv.indexOf('return') + 1]) ? process.argv[process.argv.indexOf('return') + 1] : null;
      if (!inv) throw new Error('usage: return <invoice pk>');
      await go(`/sales/${inv}/returns/new/?lang=ar`); await p.waitForTimeout(500);
      const chip = p.locator('[data-return-reasons] button, [data-return-reasons] label, [data-return-reasons] [role=button]', { hasText: 'المقاس مش مظبوط' }).first();
      await chip.click(); await p.waitForTimeout(200);
      const qty = p.locator('[data-return-lines] tbody input[type=text], [data-return-lines] tbody input[type=number], [data-return-lines] tbody input[inputmode]').first(); await qty.fill('1');
      log('reason box:', await p.evaluate(() => Array.from(document.querySelectorAll('main textarea, main input[name*=reason], main input[name*=notes]')).map(e => e.name + '=' + e.value).join(' ; ')));
      await click(p.locator('main form button.op-primary[type=submit]').last()); log('return ->', p.url().replace(BASE, ''), await msgs(), await errors());
      log('return page:', (await text()).split('\n').filter(l => l.trim()).slice(0, 30).join(' | ').slice(0, 900));
    }
    if (step === 'sale2') await sale([BC['L-كحلي']]);          // the right size: L · كحلي
    if (step === 'shoes') {     // a shoe model through «موديل جديد»: sizes 40-44, two colours, its own barcodes (no stock: nothing bought)
      await go('/variants/?lang=ar'); if ((await text()).includes('SHOE-RUN')) { log('exists SHOE-RUN'); continue; }
      const f = p.locator('main form[data-new-model]');
      await f.locator('[name=code]').fill('SHOE-RUN'); await f.locator('[name=name]').fill('حذاء رياضي');
      await f.locator('[name=sale_price]').fill('650'); await f.locator('[name=purchase_price]').fill('420');
      await f.locator('select[name=category]').selectOption({ label: 'ملابس وأحذية' }); await f.locator('[name=unit]').fill('جوز');
      await f.locator('input[name=sizes_extra]').fill('40, 41, 42, 43, 44');   // all typed, in order (ticked chips come before typed values)
      for (const v of ['أسود', 'أبيض']) await f.locator(`input[name=colors_std][value="${v}"]`).check({ force: true });
      await click(f.locator('button[type=submit]').last()); log('shoe model ->', p.url().replace(BASE, ''), await msgs(), await errors());
    }
    if (step === 'shoestock') {   // the shoe model's first stock: a purchase invoice from «مصنع الهرم للأحذية» into the main warehouse, saved as a draft, then posted (on credit)
      await scope('الفرع الرئيسي');
      await go('/purchases/new/?lang=ar'); await p.waitForTimeout(500);
      const Q = { 40: [2, 2], 41: [3, 2], 42: [4, 3], 43: [3, 2], 44: [2, 1] };   // [أسود, أبيض]
      const lines = []; for (const [sz, [bk, wh]] of Object.entries(Q)) { lines.push([`حذاء رياضي · ${sz} · أسود`, bk]); lines.push([`حذاء رياضي · ${sz} · أبيض`, wh]); }
      for (let k = 1; k < lines.length; k++) { await p.locator('main button', { hasText: '+ سطر جديد' }).first().click(); await p.waitForTimeout(150); }
      await p.selectOption('main select[name=supplier]', { label: 'مصنع الهرم للأحذية' }); await p.selectOption('main select[name=receiving_location]', { label: 'المخزن الرئيسي' });
      for (const [k, [label, q]] of lines.entries()) {
        const sel = p.locator(`main select[name=lines-${k}-item]`); const opt = await sel.evaluate((s, t) => { const o = Array.from(s.options).find(o => o.text.startsWith(t)); return o && o.value; }, label);
        await sel.selectOption(opt); await p.fill(`main input[name=lines-${k}-quantity]`, String(q)); await p.fill(`main input[name=lines-${k}-unit_purchase_price]`, '420');
      }
      log('lines', await p.inputValue('main input[name=lines-TOTAL_FORMS]'));
      await click(p.locator('main button[data-save-draft]')); log('purchase draft ->', p.url().replace(BASE, ''), await msgs(), await errors());
      const post = p.locator('main form[action*="/post/"] button[type=submit]').first();
      if (await post.count()) { await click(post); log('purchase post ->', p.url().replace(BASE, ''), await msgs(), await errors()); } else log('no post button; page:', (await text()).slice(0, 400));
      await scope('المجموعة كلها');
    }
    if (step === 'modules') {   // staff and fixed assets are off in this demo: switch them on through the settings screens
      await go('/settings/modules/?lang=ar');
      const f1 = p.locator('main form', { has: p.locator('input[name=module][value=employees_technicians]') });
      if (await f1.locator('input[name=enabled][value="1"]').count()) { await click(f1.locator('button[type=submit]')); log('employees_technicians on', await errors()); } else log('employees_technicians already on (or form not found)', await f1.count());
      await go('/settings/capabilities/?lang=ar');
      const f2 = p.locator('main form', { has: p.locator('input[name=capability][value=fixed_assets]') });
      if (await f2.locator('input[name=enabled][value="1"]').count()) { await click(f2.locator('button[type=submit]')); log('fixed_assets on', await errors()); } else log('fixed_assets already on (or form not found)', await f2.count());
    }
    if (step === 'staff') {     // shop jobs for the staff: retitle the seeded ones (pk 1, 2) through each employee's page
      for (const [pk, title] of [[1, 'مسؤول مبيعات'], [2, 'أمين مخزن']]) {
        await go(`/staff/${pk}/?lang=ar`); const f = p.locator('main form', { has: p.locator('input[name=title]') }).first();
        if (!(await f.count())) { log('no edit form for employee', pk); continue; }
        await f.locator('input[name=title]').evaluate(i => { let e = i; while (e) { if (e.tagName === 'DETAILS') e.open = true; if (e.hidden) e.hidden = false; e = e.parentElement; } });
        const was = await f.locator('input[name=title]').inputValue(); const nm = await f.locator('input[name=name]').inputValue().catch(() => '?'); await f.locator('input[name=title]').fill(title);
        await click(f.locator('button[type=submit]').first()); log(`employee ${pk} ${nm}: ${was} -> ${title}`, p.url().replace(BASE, ''), await errors());
      }
    }
    if (step === 'salaries') {  // monthly salaries (plain demo figures), through «مرتبات الموظفين»
      await go('/staff/payroll/salaries/?lang=ar');
      const ids = await p.evaluate(() => Array.from(document.querySelectorAll('main input[name^=basic_]')).map(i => i.name.slice(6)));
      const pay = [[6500, 800], [5500, 600], [5000, 500], [5500, 500]];
      for (const [k, id] of ids.entries()) { await p.fill(`main input[name=basic_${id}]`, String(pay[k % 4][0])); await p.fill(`main input[name=allowances_${id}]`, String(pay[k % 4][1])); }
      await click(p.locator('main form', { has: p.locator('input[name^=basic_]') }).locator('button[type=submit]')); log('salaries for', ids.length, 'staff ->', p.url().replace(BASE, ''), await errors());
    }
    if (step === 'punches') {   // November punches, uploaded through «ملف البصمة» (the product's own import); file made by explore/mkpunches.py
      await go('/staff/attendance/device/?lang=ar');
      await p.setInputFiles('main input[type=file]', 'demo_data/attendance_nov_2026.csv');
      await click(p.locator('main form', { has: p.locator('input[type=file]') }).locator('button[type=submit]'));
      log('punches ->', p.url().replace(BASE, ''), (await text()).split('\n').filter(l => /بصمة|يوم|موظف|اتسجل|مش معروف|سطر/.test(l)).slice(0, 6).join(' | '), await errors());
    }
    if (step === 'payroll') {   // last month's run (November 2026) through «اعمل كشف الشهر»
      await go('/staff/payroll/?lang=ar');
      if ((await text()).includes('2026-11')) log('November run exists');
      else { const f = p.locator('main form', { has: p.locator('input[name=month]') }); await f.locator('input[name=month]').fill('2026-11'); await click(f.locator('button[type=submit]')); log('payroll ->', p.url().replace(BASE, ''), await errors()); }
    }
    if (step === 'postpayroll') {   // post the November run on 30 Nov (the product's own «رحّل الكشف»)
      const pk = process.env.RUN || '1'; await go(`/staff/payroll/${pk}/?lang=ar`);
      const f = p.locator('main form', { has: p.locator('input[name=action][value=post]') });
      await setDate(f, 'posted_on', '2026-11-30');
      await click(f.locator('button[type=submit]')); log('post ->', p.url().replace(BASE, ''), await errors(), (await text()).match(/مسودة|مترحّل|مرحّل|اترحّل[^\n]*/g));
    }
    if (step === 'assets') {    // three shop assets with plain names, in service months back, already owned (no cash moves)
      const A = [['أرفف عرض', '2026-02-01', '48000', '3000', '60'], ['مانيكانات عرض', '2026-04-01', '18000', '1000', '36'], ['تكييف المحل', '2026-05-01', '65000', '5000', '84']];
      for (const [name, start, cost, salvage, life] of A) {
        await go('/assets/?lang=ar'); if ((await text()).includes(name)) { log('exists', name); continue; }
        const f = p.locator('main form', { has: p.locator('input[type=submit], button', { hasText: 'تسجيل' }) }).last();
        const fields = await f.evaluate(fm => Array.from(fm.querySelectorAll('input,select,textarea')).map(e => e.name + ':' + e.type));
        const set = async (rx, v) => { const n = fields.map(x => x.split(':')).find(([nm]) => rx.test(nm)); if (!n) { log('no field', rx); return; }
          const el = f.locator(`[name="${n[0]}"]`); if (n[1].startsWith('select')) { const opts = await el.evaluate(s => Array.from(s.options).map(o => o.text)); const o = opts.find(t => t.includes(v)); if (!o) { log('options of', n[0], opts.join(' / ')); throw new Error('no option ' + v); } await el.selectOption({ label: o }); } else await el.fill(v); };
        await set(/^name$/, name); await set(/^cost$/, cost); await set(/^salvage_value$/, salvage); await set(/^useful_months$/, life);
        const cat = await f.locator('select[name=category]').evaluate(s => Array.from(s.options).map(o => o.text)); log('asset categories:', cat.join(' / '));
        await f.locator('select[name=category]').selectOption({ label: cat.find(t => /أثاث|تجهيزات/.test(t)) || cat.find(t => /معدات/.test(t)) || cat[1] });
        await setDate(f, 'in_service_on', start);
        await set(/^cashbox$/, 'أصل موجود قبل كده');
        await click(f.locator('button[type=submit]').last()); log(name, '->', p.url().replace(BASE, ''), await errors());
      }
    }
    if (step === 'entities') {  // two branches through «فرع جديد»
      for (const [code, name] of [['BR2', 'فرع مدينة نصر'], ['BR3', 'فرع المعادي']]) {
        await go('/entities/?lang=ar'); if ((await text()).includes(name)) { log('exists', name); continue; }
        await go('/entities/new/?lang=ar');
        await p.fill('input[name=code]', code); await p.fill('input[name=name_ar]', name);
        await p.selectOption('select[name=kind]', 'branch'); if (await p.locator('select[name=activity]').count()) await p.selectOption('select[name=activity]', '');
        if (!(await p.isChecked('input[name=active]'))) await p.check('input[name=active]');
        await click(p.locator('main form[method=post] button[type=submit]').last()); log(name, '->', p.url().replace(BASE, ''), await errors());
      }
    }
    if (step === 'locations' || step === 'cashboxes') {   // a warehouse and a cashbox per new branch
      await scope('المجموعة كلها');
      const list = step === 'locations' ? [['مخزن مدينة نصر', 'فرع مدينة نصر', 'WH-NASR'], ['مخزن المعادي', 'فرع المعادي', 'WH-MAADI']] : [['خزنة مدينة نصر', 'فرع مدينة نصر', 'CB-NASR'], ['خزنة المعادي', 'فرع المعادي', 'CB-MAADI']];
      const url = step === 'locations' ? '/master-data/locations/' : '/master-data/cashboxes/';
      for (const [name, ent, code] of list) {
        await go(url + '?lang=ar'); if ((await text()).includes(name)) { log('exists', name); continue; }
        await go(url + 'new/?lang=ar');
        await p.fill('main input[name=name_ar]', name); await p.selectOption('main select[name=entity]', { label: ent });
        const codeF = step === 'locations' ? 'main input[name=location_code]' : 'main input[name=cashbox_code]'; if (await p.locator(codeF).count()) await p.fill(codeF, code);
        for (const cb of (step === 'locations' ? ['is_selling_location', 'is_receiving_location', 'active'] : ['active'])) { const c = p.locator(`main input[name=${cb}]`); if (await c.count() && !(await c.isChecked())) await c.check(); }
        await click(p.locator('main form[method=post] button[type=submit]').last()); log(name, '->', p.url().replace(BASE, ''), await errors());
      }
    }
    if (step === 'rename') {    // the main entity becomes «الفرع الرئيسي»
      await go('/entities/1/?lang=ar'); const was = await p.inputValue('input[name=name_ar]');
      await p.fill('input[name=name_ar]', 'الفرع الرئيسي'); await click(p.locator('main form[method=post] button[type=submit]').last()); log('main entity:', was, '->', 'الفرع الرئيسي', p.url().replace(BASE, ''), await errors());
    }
    if (step === 'scope') await scope(process.argv[process.argv.indexOf('scope') + 1]);
    if (step === 'look') { await go(process.argv[3]); log(p.url()); fs.writeFileSync('explore/look.txt', await p.evaluate(() => document.body.innerText)); await p.screenshot({ path: 'explore/look.png', fullPage: true }); break; }
  }
  await ctx.storageState({ path: STATE });
  await b.close();
})().catch(e => { console.error(String(e).slice(0, 800)); process.exit(1); });
