/* R-WEIGHT-001 «البيع بالوزن»: the weight sheet and the scale-label reader, shared by the till (pos.js) and the quick counter
   (restaurant_counter.js). window.HesbaWeight.open({name, price, restore, onConfirm}) asks for a weight in kilos or an amount of
   money, shows the weight AND the real total (weight x price) before confirming, and hands the weight back as text ("0.526").
   The price is never changed to hit an amount. All sums are whole numbers (milli-kilos, piastres) with half-up rounding, the same
   as barcode/weighing.py, so the screen and the server agree to the piastre. The reading of a scale's EAN-13 (parseScale) is the
   same rules as barcode.weighing.parse_scale_barcode. */
(function () {
  'use strict';
  var MAX_MILLI = 999000;  // restaurant.services.MAX_QUANTITY (999 kg): the counter refuses more

  function digits(text) {  // Arabic-Indic digits and the Arabic decimal mark, as the till's fields accept them
    return String(text || '').replace(/[٠-٩]/g, function (d) { return String(d.charCodeAt(0) - 1632); }).replace(/[٫,،]/g, '.').replace(/\s+/g, '');
  }
  // "1.250" with 3 places -> 1250; null when it is not a plain number, 'places' when it has more decimals than allowed.
  function units(text, places) {
    var value = digits(text);
    var match = /^(\d*)(?:\.(\d*))?$/.exec(value);
    if (!match || (!match[1] && !match[2])) { return null; }
    var fraction = match[2] || '';
    if (fraction.length > places) { return 'places'; }
    while (fraction.length < places) { fraction += '0'; }
    return parseInt((match[1] || '0') + fraction, 10);
  }
  // round half up of num / den, whole numbers only
  function ratio(num, den) { return Math.floor((2 * num + den) / (2 * den)); }
  function milliText(milli) { var p = String(milli % 1000); return Math.floor(milli / 1000) + '.' + '000'.slice(p.length) + p; }
  function cents(value) { return Math.round(parseFloat(String(value).replace(',', '.')) * 100) || 0; }
  function totalCents(milli, priceCents) { return ratio(milli * priceCents, 1000); }
  function moneyText(c) { return (c / 100).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 }); }

  var sheet = document.querySelector('[data-weight-sheet]');
  var api = { ready: function () { return !!sheet; }, milliText: milliText, ratio: ratio, units: units, cents: cents, totalCents: totalCents, moneyText: moneyText };
  window.HesbaWeight = api;

  // ---- scale labels: 2 PP PLU VALUE C (prefix, item number, weight or price, EAN-13 check digit) --------------------------------
  function eanValid(code) {
    if (!/^\d{13}$/.test(code)) { return false; }
    var sum = 0;
    for (var i = 0; i < 12; i++) { sum += (code.charCodeAt(i) - 48) * (i % 2 ? 3 : 1); }
    return (10 - sum % 10) % 10 === code.charCodeAt(12) - 48;
  }
  // The label's parts, or null when the code is not a label (the caller then looks it up as an ordinary barcode).
  // value is whole numbers: raw (the digits) and decimals, so a weight is ratio(raw*1000, 10^decimals) milli-kilos.
  api.parseScale = function (code, config) {
    code = String(code || '').trim();
    if (!config || !config.enabled || !config.prefixes || !config.prefixes.length || !eanValid(code)) { return null; }
    var prefixLength = config.prefixes[0].length, pluDigits = config.plu_digits, valueDigits = config.value_digits;
    if (prefixLength + pluDigits + valueDigits + 1 !== 13) { return null; }
    var prefix = code.slice(0, prefixLength);
    if (config.prefixes.indexOf(prefix) === -1) { return null; }
    var raw = parseInt(code.slice(prefixLength + pluDigits, prefixLength + pluDigits + valueDigits), 10);
    if (!(raw > 0)) { return null; }
    var plu = code.slice(prefixLength, prefixLength + pluDigits);
    return { prefix: prefix, plu: plu, key: prefix + plu, kind: config.value, raw: raw, decimals: config.value_decimals };
  };
  // milli-kilos for a label: its weight, or its price divided by the item's price per kilo (price in piastres). 0 when it cannot be worked out.
  api.scaleMilli = function (label, priceCents) {
    var scale = Math.pow(10, label.decimals);
    var milli;
    if (label.kind === 'weight') { milli = ratio(label.raw * 1000, scale); }
    else { if (!(priceCents > 0)) { return 0; } milli = ratio(label.raw * 100000, scale * priceCents); }
    return milli > 0 && milli <= MAX_MILLI ? milli : 0;
  };

  if (!sheet) { return; }
  var words = {};
  try { words = JSON.parse(sheet.getAttribute('data-words') || '{}'); } catch (error) { words = {}; }
  var form = sheet.querySelector('[data-weight-form]');
  var input = sheet.querySelector('[data-weight-input]');
  var title = sheet.querySelector('[data-weight-title]');
  var priceNode = sheet.querySelector('[data-weight-price]');
  var fieldLabel = sheet.querySelector('[data-weight-field-label]');
  var outNode = sheet.querySelector('[data-weight-out]');
  var totalNode = sheet.querySelector('[data-weight-total]');
  var errorNode = sheet.querySelector('[data-weight-error]');
  var noteNode = sheet.querySelector('[data-weight-note]');
  var add = sheet.querySelector('[data-weight-add]');
  var modes = sheet.querySelectorAll('[data-weight-mode]');
  var current = null;  // {name, priceCents, restore, onConfirm}
  var result = null;   // {milli, total}

  function mode() { var on = sheet.querySelector('[data-weight-mode]:checked'); return on ? on.value : 'weight'; }

  function refresh() {
    var kind = mode();
    var text = input.value.trim();
    result = null;
    errorNode.hidden = true; errorNode.textContent = '';
    outNode.textContent = '—'; totalNode.textContent = '—';
    function fail(key) { errorNode.textContent = words[key] || ''; errorNode.hidden = !errorNode.textContent; }
    if (noteNode) { noteNode.hidden = kind !== 'amount'; }
    if (text) {
      var value = units(text, kind === 'weight' ? 3 : 2);
      if (value === 'places') { fail('err_places'); }
      else if (value === null || value <= 0) { fail('err_number'); }
      else {
        var milli;
        if (kind === 'weight') { milli = value; }
        else if (!(current.priceCents > 0)) { fail('err_price'); milli = 0; }
        else { milli = ratio(value * 1000, current.priceCents); if (milli <= 0) { fail('err_small'); } }
        if (milli > MAX_MILLI) { fail('err_big'); }
        else if (milli > 0) {
          result = { milli: milli, total: totalCents(milli, current.priceCents) };
          outNode.textContent = milliText(milli);
          totalNode.textContent = moneyText(result.total);
        }
      }
    }
    add.disabled = !result;
  }

  function confirm() {
    refresh();
    if (!result) { if (!errorNode.textContent) { errorNode.textContent = words.err_number || ''; errorNode.hidden = false; } input.focus(); return; }
    var done = current.onConfirm, text = milliText(result.milli);
    sheet.close();
    if (done) { done(text); }
  }

  api.open = function (options) {
    current = { name: options.name || '', priceCents: cents(options.price), restore: options.restore || null, onConfirm: options.onConfirm || null };
    title.textContent = current.name || words.title || '';
    priceNode.textContent = moneyText(current.priceCents);
    modes[0].checked = true;
    input.value = '';
    fieldLabel.textContent = words.weight_field || '';
    input.placeholder = words.weight_hint || '';
    refresh();
    if (sheet.showModal) { sheet.showModal(); } else { sheet.setAttribute('open', ''); }
    input.focus();
  };

  Array.prototype.forEach.call(modes, function (radio) {
    radio.addEventListener('change', function () {
      var kind = mode();
      fieldLabel.textContent = (kind === 'weight' ? words.weight_field : words.amount_field) || '';
      input.placeholder = (kind === 'weight' ? words.weight_hint : words.amount_hint) || '';
      input.value = '';
      refresh();
      input.focus();
    });
  });
  input.addEventListener('input', refresh);
  form.addEventListener('submit', function (event) { event.preventDefault(); confirm(); });
  sheet.querySelector('[data-weight-close]').addEventListener('click', function () { sheet.close(); });
  sheet.addEventListener('click', function (event) { if (event.target === sheet) { sheet.close(); } });  // the backdrop
  // Esc, the × and the backdrop all end here: the focus goes back where the cashier was (the till's scan field)
  sheet.addEventListener('close', function () {
    var back = current && current.restore;
    current = null; result = null;
    if (back) { back(); }
  });
})();
