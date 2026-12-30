// off camera: sign in to the same demo sandbox as another seeded user (cookies of explore/state-clinic.json select the box)
// usage: node login.js manager  -> explore/state-manager.json
const { chromium } = require('playwright'); const fs = require('fs');
const BASE = process.env.BASE || 'http://127.0.0.1:8089'; const user = process.argv[2]; const pw = process.argv[3] || 'Demo-pass-1';
(async () => {
  const b = await chromium.launch();
  const st = JSON.parse(fs.readFileSync('explore/state-clinic.json', 'utf8'));
  st.cookies = st.cookies.filter(c => c.name !== 'sessionid');   // keep the sandbox cookie, drop the owner's session
  const ctx = await b.newContext({ locale: 'ar-EG', storageState: st }); const p = await ctx.newPage();
  await p.goto(BASE + '/login/?lang=ar', { waitUntil: 'load' });
  await p.fill('input[name=username]', user); await p.fill('input[name=password]', pw);
  await Promise.all([p.waitForNavigation({ waitUntil: 'load' }), p.locator('form button[type=submit]').first().click()]);
  console.log('after login', p.url().replace(BASE, ''), (await p.evaluate(() => document.body.innerText)).slice(0, 200).replace(/\n+/g, ' | '));
  await ctx.storageState({ path: `explore/state-${user}.json` });
  await b.close();
})().catch(e => { console.error(String(e).slice(0, 500)); process.exit(1); });
