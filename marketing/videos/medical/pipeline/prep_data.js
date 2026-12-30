// Medical promo demo data, made through the product's own screens as the sandbox owner «د. سارة حسين» (scratch demo box only).
// usage: node prep_data.js <step> [<step> ...]     state: explore/state-clinic.json      log: explore/prep_log.txt
// Order (see README): insurer staff modules assets kinds book done visit  -> capture (all but the invoice) -> bill -> capture inv_desk
//   queue_fresh runs right before the capture (fresh arrival so the waiting row reads «0 دقيقة»).
//   look <path> = dump one page (text + full screenshot) to explore/look.*
const { chromium } = require('playwright'); const fs = require('fs');
const BASE = process.env.BASE || 'http://127.0.0.1:8089'; const STATE = process.env.STATE || 'explore/state-clinic.json';
const steps = process.argv.slice(2);
const log = (...a) => { console.log(...a); fs.appendFileSync('explore/prep_log.txt', new Date().toISOString() + ' ' + a.join(' ') + '\n'); };
const INSURER_OLD = 'مصر للتأمين الصحي', INSURER_NEW = 'شركة التأمين (1)';
// today's extra bookings (Cairo time): [time, patient, service, doctor, price, minutes, status to set]
const TODAY = [
  ['10:00', 'سلمى حسن', 'كشف', 'د. أحمد سالم', '400', '30', 'done'],
  ['11:00', 'سارة محمود', 'استشارة (إعادة)', 'د. أحمد سالم', '200', '30', 'done'],
  ['12:30', 'كريم فؤاد', 'رسم قلب', 'د. أحمد سالم', '250', '30', 'done'],
  ['19:30', 'محمد إبراهيم', 'إعادة كشف', 'د. منى عبد الله', '200', '15', ''],
];
(async () => {
  const b = await chromium.launch();
  const ctx = await b.newContext({ viewport: { width: 1280, height: 900 }, locale: 'ar-EG', timezoneId: 'Africa/Cairo', storageState: STATE });
  const p = await ctx.newPage(); p.on('dialog', d => { log('dialog accepted:', d.message().slice(0, 120)); d.accept(); });
  const go = async u => { await p.goto(BASE + u, { waitUntil: 'load' }); const x = p.locator('[data-demo-tour-dismiss]'); if (await x.first().isVisible().catch(() => false)) await x.first().click(); };
  const errors = async () => p.evaluate(() => Array.from(document.querySelectorAll('.errorlist, .op-error, .op-errors, [role=alert], .field-error, .errors, .alert-error, .op-message-error')).filter(e => !e.hidden && e.offsetParent).map(e => e.innerText.trim()).filter(Boolean).join(' | ').slice(0, 300));
  const msgs = async () => p.evaluate(() => Array.from(document.querySelectorAll('.op-message')).map(e => e.innerText.trim().replace(/\s+/g, ' ')).join(' | ').slice(0, 300));
  const click = async loc => { await Promise.all([p.waitForNavigation({ waitUntil: 'load' }), loc.click()]); };
  const text = async () => p.evaluate(() => (document.querySelector('main') || document.body).innerText);
  const setDate = async (f, name, iso) => { const [y, m, d] = iso.split('-'); const box = f.locator(`input[name=${name}]`).locator('xpath=..').locator('input.hs-date__text');
    if (await box.count()) { await box.fill(`${d}/${m}/${y}`); await box.press('Tab'); } else await f.locator(`input[name=${name}]`).fill(iso);
    const got = await f.locator(`input[name=${name}]`).inputValue(); if (got !== iso) log('DATE NOT SET', name, iso, 'got', got); };
  const selLabel = async (sel, start) => { const v = await sel.evaluate((s, t) => { const o = Array.from(s.options).find(o => o.text.trim().startsWith(t)); return o ? o.value : null; }, start);
    if (v === null) throw new Error('no option starting ' + start); await sel.selectOption(v); };
  const apptPk = async (time, patient) => {   // the row of today's agenda with that start time and patient -> its pk
    await go('/appointments/?lang=ar');
    return p.evaluate(([t, n]) => { const r = Array.from(document.querySelectorAll('tr[data-appointment-row]')).find(r => r.innerText.includes(n) && r.cells[0].innerText.trim().startsWith(t));
      return r ? r.querySelector('a[href*="/appointments/"]').getAttribute('href').match(/appointments\/(\d+)/)[1] : null; }, [time, patient]); };
  const today = new Date().toLocaleDateString('en-CA', { timeZone: 'Africa/Cairo' });
  for (const step of steps) {
    log('== step', step);
    if (step === 'insurer') {   // the seeded insurer is an ordinary customer: rename it through its edit screen
      await go('/master-data/customers/?lang=ar');
      const href = await p.evaluate(n => { const r = Array.from(document.querySelectorAll('main tr')).find(r => r.innerText.includes(n)); const a = r && Array.from(r.querySelectorAll('a')).find(a => /\/edit\/|customers\/\d+/.test(a.getAttribute('href'))); return a ? a.getAttribute('href') : null; }, INSURER_OLD);
      if (!href) { log('insurer row not found (already renamed?)'); continue; }
      const pk = href.match(/(\d+)/)[1]; await go(`/master-data/customers/${pk}/edit/?lang=ar`);
      const f = p.locator('main form[method=post]').filter({ has: p.locator('input[name=name]') }).first();
      log('insurer was', await f.locator('input[name=name]').inputValue()); await f.locator('input[name=name]').fill(INSURER_NEW);
      await click(f.locator('button[type=submit]').last()); log('insurer ->', p.url().replace(BASE, ''), await msgs(), await errors());
    }
    if (step === 'staff') {     // clinic jobs for the two seeded reps, through each employee's page
      for (const [name, title] of [['سمير عادل', 'موظف استقبال'], ['هالة مصطفى', 'ممرضة']]) {
        await go('/staff/?lang=ar&status=all');
        const href = await p.evaluate(n => { const r = Array.from(document.querySelectorAll('main tr')).find(r => r.innerText.includes(n)); const a = r && r.querySelector('a[href*="/staff/"]'); return a ? a.getAttribute('href') : null; }, name);
        if (!href) { log('no row for', name); continue; }
        await go(href.split('?')[0] + '?lang=ar'); const f = p.locator('main form', { has: p.locator('input[name=title]') }).first();
        if (!(await f.count())) { log('no edit form for', name); continue; }
        await f.locator('input[name=title]').evaluate(i => { let e = i; while (e) { if (e.tagName === 'DETAILS') e.open = true; if (e.hidden) e.hidden = false; e = e.parentElement; } });
        const was = await f.locator('input[name=title]').inputValue(); await f.locator('input[name=title]').fill(title);
        await click(f.locator('button[type=submit]').first()); log(`employee ${name}: ${was} -> ${title}`, p.url().replace(BASE, ''), await errors());
      }
    }
    if (step === 'modules') {   // fixed assets are off in the clinic box: switch on at settings -> capabilities
      await go('/settings/capabilities/?lang=ar');
      const f2 = p.locator('main form', { has: p.locator('input[name=capability][value=fixed_assets]') });
      if (await f2.locator('input[name=enabled][value="1"]').count()) { await click(f2.locator('button[type=submit]')); log('fixed_assets on', await errors()); } else log('fixed_assets already on (or form not found)', await f2.count());
    }
    if (step === 'assets') {    // three clinic devices, plain names, in service months back, already owned (no cash moves)
      const A = [['جهاز سونار', '2026-03-01', '180000', '15000', '84'], ['جهاز رسم قلب', '2026-05-01', '45000', '3000', '60'], ['جهاز أشعة', '2026-06-01', '320000', '20000', '120']];
      for (const [name, start, cost, salvage, life] of A) {
        await go('/assets/?lang=ar'); if ((await text()).includes(name)) { log('exists', name); continue; }
        const f = p.locator('main form', { has: p.locator('input[type=submit], button', { hasText: 'تسجيل' }) }).last();
        const fields = await f.evaluate(fm => Array.from(fm.querySelectorAll('input,select,textarea')).map(e => e.name + ':' + e.type));
        const set = async (rx, v) => { const n = fields.map(x => x.split(':')).find(([nm]) => rx.test(nm)); if (!n) { log('no field', rx); return; }
          const el = f.locator(`[name="${n[0]}"]`); if (n[1].startsWith('select')) { const opts = await el.evaluate(s => Array.from(s.options).map(o => o.text)); const o = opts.find(t => t.includes(v)); if (!o) { log('options of', n[0], opts.join(' / ')); throw new Error('no option ' + v); } await el.selectOption({ label: o }); } else await el.fill(v); };
        await set(/^name$/, name); await set(/^cost$/, cost); await set(/^salvage_value$/, salvage); await set(/^useful_months$/, life);
        const cat = await f.locator('select[name=category]').evaluate(s => Array.from(s.options).map(o => o.text)); log('asset categories:', cat.join(' / '));
        await f.locator('select[name=category]').selectOption({ label: cat.find(t => /طبي|أجهزة|معدات/.test(t)) || cat[1] });
        await setDate(f, 'in_service_on', start);
        await set(/^cashbox$/, 'أصل موجود قبل كده');
        await click(f.locator('button[type=submit]').last()); log(name, '->', p.url().replace(BASE, ''), await errors());
      }
    }
    if (step === 'kinds') {     // the two seeded online consultations become ordinary clinic visits (the brief: no online consultation on camera)
      for (const pk of [9, 10]) {
        await go(`/appointments/${pk}/?lang=ar`);
        const f = p.locator('main form', { has: p.locator('select[name=kind]') }).first();
        if (!(await f.count())) { log('no edit form on appointment', pk); continue; }
        log('appointment', pk, 'kind was', await f.locator('select[name=kind]').inputValue());
        await f.locator('select[name=kind]').selectOption('appointment');
        await click(f.locator('button[type=submit]').last()); log('appointment', pk, '->', p.url().replace(BASE, ''), await msgs(), await errors());
      }
    }
    if (step === 'book') {      // today's extra bookings through «ميعاد جديد»
      for (const [time, who, svc, doc, price, mins] of TODAY) {
        if (await apptPk(time, who)) { log('exists', time, who); continue; }
        const f = p.locator('main form[data-appointment-form]');
        await setDate(f, 'day', today); await f.locator('input[name=time]').fill(time);
        await selLabel(f.locator('select[name=customer]'), who); await selLabel(f.locator('select[name=service]'), svc); await selLabel(f.locator('select[name=employee]'), doc);
        await f.locator('select[name=kind]').selectOption('appointment');
        await f.locator('input[name=price]').fill(price); await f.locator('input[name=duration_minutes]').fill(mins);
        await click(f.locator('button[type=submit]').last()); log('book', time, who, svc, doc, '->', p.url().replace(BASE, ''), await msgs(), await errors());
      }
    }
    if (step === 'done') {      // the morning visits are over: «خلص» on each appointment
      for (const [time, who, , , , , st] of TODAY) {
        if (st !== 'done') continue; const pk = await apptPk(time, who); if (!pk) { log('no appointment', time, who); continue; }
        await go(`/appointments/${pk}/?lang=ar`); const btn = p.locator('main button[data-status-action=done]');
        if (!(await btn.count())) { log('no «done» button on', pk, (await text()).slice(0, 120).replace(/\n/g, ' ')); continue; }
        await click(btn); log('done', time, who, 'pk', pk, await msgs(), await errors());
      }
    }
    if (step === 'visit') {     // سارة محمود's visit of today's appointment («سجّل الكشف»), one generic medicine picked from the reference list
      const pk = await apptPk('11:00', 'سارة محمود'); if (!pk) throw new Error('no 11:00 appointment');
      await go(`/appointments/${pk}/?lang=ar`);
      const rec = p.locator('main a', { hasText: 'سجّل الكشف' }).first(); const href = await rec.getAttribute('href'); log('record visit link', href);
      await go(href.includes('lang=') ? href : href + (href.includes('?') ? '&' : '?') + 'lang=ar'); await p.waitForTimeout(600);
      await p.fill('main textarea[name=complaint]', 'حموضة وحرقان بعد الأكل');
      await p.locator('main [data-rx-add]').click(); await p.waitForTimeout(300);
      await p.locator('[data-rx-q]').fill('Omeprazole'); await p.waitForTimeout(1500);
      const hits = await p.evaluate(() => Array.from(document.querySelectorAll('[data-rx-results] li')).map(l => l.innerText.replace(/\s+/g, ' ').slice(0, 90)));
      log('picker hits:', hits.join(' || '));
      const k = hits.findIndex(h => h.includes('أوميبرازول 20') || /Omeprazole 20/.test(h)); if (k < 0) throw new Error('generic row not found');
      await p.locator('[data-rx-results] li').nth(k).locator('button, [role=option], a').first().click().catch(async () => p.locator('[data-rx-results] li').nth(k).click());
      await p.waitForTimeout(500);
      const line = p.locator('main [data-rx-line]').last();
      await line.locator('input[name=rx_dose]').fill('كبسولة'); await line.locator('input[name=rx_frequency]').fill('مرة يوميًا قبل الفطار'); await line.locator('input[name=rx_duration]').fill('14 يوم');
      log('line:', (await line.innerText()).replace(/\s+/g, ' ').slice(0, 200));
      await click(p.locator('main form[data-visit-form] button[type=submit]').last()); log('visit ->', p.url().replace(BASE, ''), await msgs(), await errors());
    }
    if (step === 'queue_fresh') {   // right before the capture: the doctor finishes #1 and calls #2, then ياسر الشناوي arrives (fresh, «0 دقيقة»)
      await go('/medical/queue/?lang=ar'); log('queue before:', (await text()).split('\n').filter(l => l.trim()).slice(4, 24).join(' | '));
      const row = n => p.locator('main tr', { hasText: n }).first();
      if (await row('محمد إبراهيم').locator('button', { hasText: 'خلص' }).count()) { await click(row('محمد إبراهيم').locator('button', { hasText: 'خلص' })); log('#1 done', await errors()); }
      if (await row('أحمد عبد الله').locator('button', { hasText: 'نادي' }).count()) { await click(row('أحمد عبد الله').locator('button', { hasText: 'نادي' })); log('#2 called', await errors()); }
      await go('/appointments/?lang=ar');
      const ci = p.locator('main tr[data-appointment-row]', { hasText: 'ياسر الشناوي' }).locator('button[data-agenda-check-in]');
      if (await ci.count()) { await click(ci); log('ياسر checked in', await msgs(), await errors()); } else log('ياسر: no check-in button');
      await go('/medical/queue/?lang=ar'); log('queue after:', (await text()).split('\n').filter(l => l.trim()).slice(4, 24).join(' | '));
    }
    if (step === 'bill') {      // «اعمل الفاتورة» on سلمى حسن's 10:00 appointment (after the capture of that button)
      const pk = await apptPk('10:00', 'سلمى حسن'); await go(`/appointments/${pk}/?lang=ar`);
      await click(p.locator('main button[data-appointment-bill]')); log('bill ->', p.url().replace(BASE, ''), await msgs(), await errors());
    }
    if (step === 'itemcode') {  // the «كشف» service's seeded code reads «DEMO-ITEM-01» on the invoice line: give it a plain code through its edit screen
      await go('/master-data/items/1/edit/?lang=ar'); const f = p.locator('main form[method=post]').filter({ has: p.locator('input[name=item_code]') }).first();
      const was = await f.locator('input[name=item_code]').inputValue(), nm = await f.locator('input[name=item_name]').inputValue();
      log('item 1', nm, 'code was', was, '| stock tracked box checked:', await f.locator('input[name=is_stock_tracked]').isChecked());
      await f.locator('input[name=item_code]').fill('SRV-001'); await click(f.locator('button[type=submit]').last()); log('item code ->', p.url().replace(BASE, ''), await msgs(), await errors());
    }
    if (step === 'postinv') {   // «ترحيل الفاتورة» on the visit's draft invoice (the next step the product's own message names)
      const pk = process.argv[process.argv.indexOf('postinv') + 1]; await go(`/sales/${pk}/?lang=ar`);
      await click(p.locator(`main form[action*="/sales/${pk}/post/"] button[type=submit]`).first()); log('post invoice', pk, '->', p.url().replace(BASE, ''), await msgs(), await errors());
    }
    if (step === 'look') { await go(process.argv[3]); log(p.url()); fs.writeFileSync('explore/look.txt', await p.evaluate(() => document.body.innerText)); await p.screenshot({ path: 'explore/look.png', fullPage: true }); break; }
  }
  await ctx.storageState({ path: STATE });
  await b.close();
})().catch(e => { console.error(String(e).slice(0, 800)); process.exit(1); });
