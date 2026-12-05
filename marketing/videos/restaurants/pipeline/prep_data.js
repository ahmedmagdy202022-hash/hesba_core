// Restaurant promo demo data, made through the product's own screens as the sandbox owner (scratch demo box only).
// usage: node prep_data.js <step> [<step> ...]     state: explore/state-restaurant.json
// steps (in order): requests delivery fixnames staff modules assets entities rename locations cashboxes transfers tables orders
//   all = every step in that order.  look <path> = dump one page (text + full screenshot) to explore/look.*
const { chromium } = require('playwright'); const fs = require('fs');
const BASE = process.env.BASE || 'http://127.0.0.1:8097'; const STATE = 'explore/state-restaurant.json';
const ORDER = ['requests', 'delivery', 'fixnames', 'staff', 'modules', 'assets', 'entities', 'rename', 'locations', 'cashboxes', 'transfers', 'tables', 'orders'];
let steps = process.argv.slice(2); if (steps[0] === 'all') steps = ORDER;
const G = 'المجموعة كلها', MAIN = 'الفرع الرئيسي';
const BR = [{ code: 'BR2', name: 'فرع المعادي', loc: 'مخزن المعادي', locCode: 'WH-MAADI', box: 'خزنة المعادي', boxCode: 'CB-MAADI' },
            { code: 'BR3', name: 'فرع الشيخ زايد', loc: 'مخزن الشيخ زايد', locCode: 'WH-ZAYED', box: 'خزنة الشيخ زايد', boxCode: 'CB-ZAYED' }];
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

  for (const step of steps) {
    log('== step', step);
    if (step === 'requests') {   // «طلبات من الطاولات» are table-side (QR) requests, which the video must not show: answered through the board's own buttons
      await go('/restaurant/?lang=ar');
      const decline = p.locator('form[action^="/restaurant/requests/"] button[value=decline]');
      if (await decline.count()) { await click(decline.first()); log('declined the QR order request', await errors()); }
      await go('/restaurant/?lang=ar');
      const done = p.locator('form[action^="/restaurant/requests/"] button[value=done]');
      if (await done.count()) { await click(done.first()); log('marked the bill request done', await errors()); }
      await go('/restaurant/?lang=ar'); log('requests left on the board:', await p.locator('form[action^="/restaurant/requests/"]').count());
    }
    if (step === 'delivery') {   // the seeded delivery carries a real landmark in its address and the order page has no address edit: cancel it, open a neutral one
      await go('/restaurant/?lang=ar');
      const old = p.locator('main a', { hasText: 'R-' }).filter({ has: p.locator(':scope') });
      const rows = await p.evaluate(() => Array.from(document.querySelectorAll('main tr')).filter(r => r.innerText.includes('رابعة')).map(r => r.querySelector('a') && r.querySelector('a').getAttribute('href')));
      for (const href of rows) {
        await go(href);
        const f = p.locator('main form', { has: p.locator('input[name=action][value=cancel]') });
        const d = f.locator('xpath=ancestor::details'); if (await d.count()) await d.first().evaluate(e => { e.open = true; });
        await f.locator('[name=reason]').fill('العنوان اتغيّر');
        await click(f.locator('button[type=submit]').first()); log('cancelled', href, p.url().replace(BASE, ''), await errors());
      }
      await go('/restaurant/?lang=ar');
      if ((await text()).includes('12 شارع النصر، مدينة نصر')) { log('neutral delivery exists'); }
      else {
        const f = p.locator('main form', { has: p.locator('input[name=kind][value=delivery]') });
        await f.locator('[name=address]').fill('12 شارع النصر، مدينة نصر'); await f.locator('[name=delivery_fee]').fill('20');
        await click(f.locator('button[type=submit]').last()); log('new delivery ->', p.url().replace(BASE, ''), await errors());
        for (const item of ['3', '5']) { await click(p.locator(`form:has(input[name=action][value=add]):has(input[name=item][value="${item}"]) button`).first()); }
        log('delivery total:', ((await text()).match(/الإجمالي\s*\n?\s*[\d.,]+/) || [''])[0].replace(/\s+/g, ' '));
      }
    }
    if (step === 'fixnames') {   // real bank / delivery-platform / courier names, renamed through their own edit screens
      const CB = { 4: 'حساب البنك — الجاري' };   // the courier / platform collection boxes (3, 8, 9) have no edit screen (404): kept off screen
      for (const [pk, name] of Object.entries(CB)) {
        await go(`/master-data/cashboxes/${pk}/edit/?lang=ar`); const was = await p.inputValue('main input[name=name_ar]');
        await p.fill('main input[name=name_ar]', name); const en = p.locator('main input[name=name_en]'); if (await en.count()) await en.fill('');
        const bank = p.locator('main input[name=bank_name]'); if (await bank.count() && (await bank.inputValue())) await bank.fill('بنك تجريبي');
        await submitMain(); log(`cashbox ${pk}: ${was} -> ${name}`, p.url().replace(BASE, ''), await errors());
      }
      for (const [pk, name] of Object.entries({ 9: 'منصة توصيل 1', 10: 'منصة توصيل 2' })) {
        await go(`/master-data/customers/${pk}/edit/?lang=ar`); const was = await p.inputValue('main input[name=name]');
        await p.fill('main input[name=name]', name); await submitMain(); log(`customer ${pk}: ${was} -> ${name}`, p.url().replace(BASE, ''), await errors());
      }
    }
    if (step === 'staff') {   // the two «مندوب مبيعات» get restaurant jobs, through each employee's own page
      for (const [pk, title] of [[1, 'شيف'], [2, 'كاشير']]) {
        await go(`/staff/${pk}/?lang=ar`); const f = p.locator('main form', { has: p.locator('input[name=title]') }).first();
        await f.locator('input[name=title]').evaluate(i => { let e = i; while (e) { if (e.tagName === 'DETAILS') e.open = true; if (e.hidden) e.hidden = false; e = e.parentElement; } });   // the edit form sits in a closed «تعديل» panel
        const was = await f.locator('input[name=title]').inputValue(); await f.locator('input[name=title]').fill(title);
        await click(f.locator('button[type=submit]').first()); log(`employee ${pk}: ${was} -> ${title}`, p.url().replace(BASE, ''), await errors());
      }
    }
    if (step === 'modules') {   // «الأصول الثابتة والإهلاك» on, through /settings/capabilities/
      await go('/settings/capabilities/?lang=ar');
      const f2 = p.locator('main form', { has: p.locator('input[name=capability][value=fixed_assets]') });
      if (await f2.locator('input[name=enabled][value="1"]').count()) { await click(f2.locator('button[type=submit]')); log('fixed_assets on', await errors()); } else log('fixed_assets already on');
    }
    if (step === 'assets') {     // three plain demo assets, in service months back, already owned (no cash moves)
      const A = [['فرن بيتزا', 'معدات وماكينات', '2026-02-01', '120000', '10000', '60'], ['ماكينة إسبرسو', 'معدات وماكينات', '2026-04-01', '65000', '5000', '48'], ['ثلاجة عرض', 'معدات وماكينات', '2026-06-01', '38000', '2000', '60']];
      for (const [name, kind, start, cost, salvage, life] of A) {
        await go('/assets/?lang=ar'); if ((await text()).includes(name)) { log('exists', name); continue; }
        const f = p.locator('main form', { has: p.locator('input[type=submit], button', { hasText: 'تسجيل' }) }).last();
        const fields = await f.evaluate(fm => Array.from(fm.querySelectorAll('input,select,textarea')).map(e => e.name + ':' + e.type));
        const set = async (rx, v) => { const n = fields.map(x => x.split(':')).find(([nm]) => rx.test(nm)); if (!n) { log('no field', rx); return; }
          const el = f.locator(`[name="${n[0]}"]`); if (n[1].startsWith('select')) { try { await el.selectOption({ label: v }); } catch { const opts = await el.evaluate(s => Array.from(s.options).map(o => o.text)); log('options of', n[0], opts.join(' / ')); await el.selectOption({ index: 1 }); } } else await el.fill(v); };
        await set(/^name$/, name); await set(/^category$/, kind); await set(/^cost$/, cost); await set(/^salvage_value$/, salvage); await set(/^useful_months$/, life);
        await f.evaluate((fm, d) => { fm.querySelector('input[name=in_service_on]').value = d; const [y, m, dd] = d.split('-'); fm.querySelectorAll('input[type=text]:not([name])').forEach(e => { e.value = `${dd}/${m}/${y}`; }); }, start);
        await set(/^cashbox$/, 'لا (أصل موجود قبل كده)');
        await click(f.locator('button[type=submit]').last()); log(name, '->', p.url().replace(BASE, ''), await errors());
      }
    }
    if (step === 'entities') {
      for (const r of BR) {
        await go('/entities/?lang=ar'); if ((await text()).includes(r.name)) { log('exists', r.name); continue; }
        await go('/entities/new/?lang=ar');
        await p.fill('main input[name=code]', r.code); await p.fill('main input[name=name_ar]', r.name);
        await p.selectOption('main select[name=kind]', 'branch'); await p.selectOption('main select[name=activity]', '').catch(() => {});
        await submitMain(); log(r.name, '->', p.url().replace(BASE, ''), await errors());
      }
    }
    if (step === 'rename') {
      await go('/entities/1/?lang=ar'); const was = await p.inputValue('main input[name=name_ar]');
      await p.fill('main input[name=name_ar]', MAIN); await submitMain(); log(`main entity: ${was} -> ${MAIN}`, p.url().replace(BASE, ''), await errors());
    }
    if (step === 'locations' || step === 'cashboxes') {
      await scope(G);
      const url = step === 'locations' ? '/master-data/locations/' : '/master-data/cashboxes/';
      for (const r of BR) {
        const name = step === 'locations' ? r.loc : r.box;
        await go(url + '?lang=ar'); if ((await p.evaluate(() => document.body.innerText)).includes(name)) { log('exists', name); continue; }
        await go(url + 'new/?lang=ar');
        await p.fill('main input[name=name_ar]', name);
        await p.selectOption('main select[name=entity]', { label: r.name });
        await p.fill(step === 'locations' ? 'main input[name=location_code]' : 'main input[name=cashbox_code]', step === 'locations' ? r.locCode : r.boxCode);
        await submitMain(); log(name, '->', p.url().replace(BASE, ''), await errors());
      }
    }
    if (step === 'transfers') {   // the raw ingredients and the drinks, from the main store to each branch store
      await scope(G);
      const MOVE = [['أرز', 6], ['فراخ طازجة', 8], ['لحم مفروم', 6], ['مياه معدنية صغيرة', 4]]   // cans: 0 in stock in this demo, so none to move;
      for (const r of BR) for (const [item, q] of MOVE) {
        await go('/inventory/operations/transfer/?lang=ar');
        const lab = await p.evaluate(t => { const o = Array.from(document.querySelector('main select[name=item]').options).find(o => o.text.trim() === t || o.text.trim().startsWith(t + ' ') || o.text.trim().startsWith(t + ' (')); return o ? o.text : null; }, item);
        if (!lab) { log('no item option', item); continue; }
        await p.selectOption('main select[name=item]', { label: lab });
        const src = await optionLabel('main select[name=source_location]', 'المخزن الرئيسي');
        await p.selectOption('main select[name=source_location]', { label: src });
        await p.selectOption('main select[name=destination_location]', { label: await optionLabel('main select[name=destination_location]', r.loc) });
        await p.fill('main input[name=quantity]', String(r.code === 'BR2' ? q : Math.round(q * 0.75))); await p.fill('main textarea[name=reason]', 'تزويد الفرع');
        await submitMain(); const stay = p.url().includes('/transfer/'); log(r.loc, lab, '->', p.url().replace(BASE, ''), await errors(), stay ? 'NOT SAVED: ' + (await text()).split('\n').filter(l => /كفاية|متاح|لازم|خطأ|مش/.test(l)).slice(0, 2).join(' | ') : '');
      }
    }
    if (step === 'tables') {   // a few tables per branch, created in that branch's scope (tables belong to the branch worked in)
      for (const r of BR) {
        await scope(r.name);
        for (const [name, area, seats] of [['1', 'الصالة', 4], ['2', 'الصالة', 4], ['3', 'الصالة', 2], ['4', 'التراس', 6]]) {
          await go('/restaurant/tables/?lang=ar');
          const f = p.locator('main form', { has: p.locator('input[name=seats]') }).first();
          await f.locator('[name=name]').fill(name); await f.locator('[name=area]').fill(area); await f.locator('[name=seats]').fill(String(seats));
          await click(f.locator('button[type=submit]').first()); log(r.name, 'table', name, '->', p.url().replace(BASE, ''), await errors());
        }
      }
      await scope(G);
    }
    if (step === 'orders') {   // per branch: one order sent to the kitchen, one still open; nothing paid
      const PLAN = { 'فرع المعادي': [['1', ['1', '3', '4', '4'], true], ['3', ['3', '5'], false]], 'فرع الشيخ زايد': [['2', ['3', '3', '5', '5'], true]] };
      for (const [br, list] of Object.entries(PLAN)) {
        await scope(br);
        for (const [table, items, send] of list) {
          await go('/restaurant/?lang=ar');
          const f = p.locator('main form', { has: p.locator('input[name=kind][value=dine_in]') }).filter({ hasText: new RegExp(`^\\s*${table}\\b`) }).first();
          if (!(await f.count())) { log(br, 'no free table', table); continue; }
          await click(f.locator('button').first()); log(br, 'opened table', table, '->', p.url().replace(BASE, ''), await errors());
          for (const it of items) {
            const tile = p.locator(`form:has(input[name=action][value=add]):has(input[name=item][value="${it}"])`).first();
            const hasOpts = await p.locator(`form:has(input[name=action][value=add]):has(input[name=item][value="${it}"]):has(input[name=quantity])`).count();
            if (hasOpts) {   // a dish with choices: its own small form (the required choice already picked by default)
              const big = p.locator(`form:has(input[name=action][value=add]):has(input[name=item][value="${it}"]):has(input[name=quantity])`).first();
              await Promise.all([p.waitForNavigation({ waitUntil: 'load' }), big.evaluate(fm => fm.requestSubmit())]);
            } else await click(tile.locator('button').first());
          }
          if (send) { await click(p.locator('main form:has(input[name=action][value=send]) button').first()); log(br, 'table', table, 'sent to the kitchen', await errors()); }
          log(br, 'table', table, 'lines:', (await text()).split('\n').filter(l => /× /.test(l)).slice(0, 6).join(' | '));
        }
      }
      await scope(G);
    }
    if (step === 'look') { await go(process.argv[3]); log(p.url()); fs.writeFileSync('explore/look.txt', await p.evaluate(() => document.body.innerText)); await p.screenshot({ path: 'explore/look.png', fullPage: true }); break; }
  }
  await ctx.storageState({ path: STATE });
  await b.close();
})().catch(e => { console.error(String(e).slice(0, 800)); process.exit(1); });
