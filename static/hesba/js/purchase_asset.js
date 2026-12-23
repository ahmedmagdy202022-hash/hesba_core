/* HG-159: a purchase line bought as a fixed asset. Choosing it opens the dialog; the figures are the server's
   (fixed_assets.purchase_preview), never worked out here. "Save" keeps what was typed on the line, with the seal of the figures seen when the writer is the one
   who approves; the server compares it when the draft is saved, and again when the invoice is posted. */
(function () {
  'use strict';
  var form = document.querySelector('[data-invoice-form]');
  var dialog = document.querySelector('[data-asset-dialog]');
  if (!form || !dialog || !window.fetch) return;
  var en = document.documentElement.lang === 'en';
  var linesBox = form.querySelector('.op-lines');
  var mode = dialog.getAttribute('data-mode'), writer = mode === 'writer', details = mode !== 'accountant';  // details: a line is not saved without them
  var waits = mode === 'colleague' ? (en ? ' · waiting for the invoice\'s writer' : ' · مستنية اعتماد كاتب الفاتورة') : (en ? ' · waiting for the accountant' : ' · مستنية اعتماد المحاسب');
  var current = null, seq = 0, timer = null, chipTimer = null, saving = false;

  function pick(name) { return dialog.querySelector('[data-pa="' + name + '"]'); }
  function fill(el, value) {  // a date goes through the shell's own picker (datepicker.js), so its text shows it too
    var wrap = el.closest('.hs-date');
    if (wrap && wrap.hsPicker) wrap.hsPicker.set(value ? window.HesbaDate.parse(value) || null : null); else el.value = value;
  }
  function out(name, value) { dialog.querySelector('[data-pa-out="' + name + '"]').textContent = value; }
  function parts(row) {
    return { row: row, choice: row.querySelector('[data-asset-treatment]'), plan: row.querySelector('[data-asset-plan]'), open: row.querySelector('[data-asset-open]'), chip: row.querySelector('[data-asset-chip]') };
  }
  function rows() { return Array.prototype.slice.call(linesBox.querySelectorAll('.op-line')); }
  function number(row) { return /lines-(\d+)-/.exec(row.querySelector('[data-asset-treatment]').name)[1]; }
  function read(line) { try { return JSON.parse(line.plan.value || 'null'); } catch (error) { return null; } }
  function typed() {
    var data = {};
    dialog.querySelectorAll('[data-pa]').forEach(function (el) { data[el.getAttribute('data-pa')] = el.value; });
    data.tags = Array.prototype.map.call(dialog.querySelectorAll('[data-pa-tag]'), function (el) { return el.value; });
    return data;
  }
  function ask(row, data) {
    var body = new FormData(form);
    body.set('lang', en ? 'en' : 'ar');
    body.set('asset', JSON.stringify(data));
    body.set('line', number(row));
    return fetch(dialog.getAttribute('data-url'), { method: 'POST', body: body, credentials: 'same-origin' }).then(function (response) {
      if (!response.ok) throw new Error(String(response.status));
      return response.json();
    }).catch(function () { return { ok: false, error: en ? 'The figures could not be worked out. Try again.' : 'الحساب ما اتعملش. جرّب تاني.' }; });
  }

  /* ---- on the line ---- */
  function chip(line, text, bad) { line.chip.textContent = text; line.chip.hidden = !text; line.chip.classList.toggle('is-bad', !!bad); }
  function draw(row) {
    var line = parts(row), on = line.choice.value === 'asset', data = on ? read(line) : null;
    line.open.hidden = !on;
    if (!data) { if (!line.chip.hasAttribute('data-refused')) chip(line, on && !details ? (en ? 'Waiting for the accountant' : 'مستنية بيانات المحاسب') : ''); return; }
    ask(row, data).then(function (answer) {  // the line or the invoice discount may have changed since: always the cost of now
      if (line.choice.value !== 'asset' || !line.plan.value) return;
      if (!answer.ok) { chip(line, (en ? 'Check the asset: ' : 'راجع بيانات الأصل: ') + answer.error, true); return; }
      var same = answer.seal === data.seal;
      if (writer && !same) { chip(line, en ? 'The figures changed: open the details and save them again' : 'الأرقام اتغيرت: افتح بيانات الإهلاك واحفظها تاني', true); return; }
      var wait = same ? '' : waits;
      chip(line, (en ? answer.monthly + ' a month for ' + answer.months + ' months' : answer.monthly + ' شهريًا لمدة ' + answer.months + ' شهر') + wait);
    });
  }
  function drawAll() { clearTimeout(chipTimer); chipTimer = setTimeout(function () { rows().forEach(draw); }, 350); }

  /* ---- the dialog ---- */
  function fail(message) {
    var box = dialog.querySelector('[data-pa-error]');
    box.textContent = message || '';
    box.hidden = !message;
    if (message) dialog.querySelector('[data-pa-result]').hidden = true;
  }
  function table(name, list) {
    var body = dialog.querySelector('[data-pa-' + name + ']');
    body.textContent = '';
    list.forEach(function (cells) {
      var tr = document.createElement('tr');
      cells.forEach(function (text) { var td = document.createElement('td'), bdi = document.createElement('bdi'); bdi.textContent = text; td.appendChild(bdi); tr.appendChild(td); });
      body.appendChild(tr);
    });
  }
  function show(answer) {
    fail('');
    ['cost', 'monthly', 'total', 'months', 'salvage'].forEach(function (name) { out(name, answer[name]); });
    var box = dialog.querySelector('[data-pa-project]');
    box.hidden = !answer.project;
    if (answer.project) { out('project_total', answer.project.total); out('project_months', answer.project.months); out('project_rest', answer.project.rest); }
    var warnings = dialog.querySelector('[data-pa-warnings]');
    warnings.textContent = answer.warnings.join(' ');
    warnings.hidden = !answer.warnings.length;
    table('units', answer.units.map(function (one) { return [one.number, one.tag || '—', one.cost, one.monthly]; }));
    table('schedule', answer.schedule.map(function (one) { return [one.month, one.amount, one.project, one.book_value]; }));
    dialog.querySelector('[data-pa-result]').hidden = false;
  }
  function refresh() {
    if (!current) return Promise.resolve(null);
    var mine = ++seq;
    return ask(current.row, typed()).then(function (answer) {
      if (mine !== seq || !current) return null;
      if (answer.ok) show(answer); else fail(answer.error);
      return answer;
    });
  }
  function use() {
    var project = pick('project'), on = !!(project && project.value);
    dialog.querySelectorAll('[data-pa-use]').forEach(function (el) { el.hidden = !on; });
    if (on && !pick('project_from').value) fill(pick('project_from'), pick('in_service_on').value);
  }
  function tags(count, values) {
    var box = dialog.querySelector('[data-pa-tags]');
    box.textContent = '';
    for (var i = 0; i < count; i += 1) {
      var field = document.createElement('div'), label = document.createElement('label'), input = document.createElement('input');
      field.className = 'op-field';
      input.id = 'pa-tag-' + i; label.htmlFor = input.id; label.textContent = box.getAttribute('data-label') + ' ' + (i + 1);
      input.maxLength = 60; input.dir = 'ltr'; input.setAttribute('data-pa-tag', ''); input.value = (values || [])[i] || '';
      field.appendChild(label); field.appendChild(input); box.appendChild(field);
    }
    dialog.querySelector('[data-pa-tags-box]').hidden = !count;
  }
  function header(name) { return form.querySelector('[name="' + name + '"]'); }
  function open(row) {
    var line = parts(row), data = read(line), item = row.querySelector('select[name$="-item"]');
    ask(row, { cost_only: true }).then(function (cost) {
      if (!cost.ok) { line.choice.value = data ? 'asset' : 'consumable'; line.chip.setAttribute('data-refused', ''); draw(row); chip(line, cost.error, true); return; }
      line.chip.removeAttribute('data-refused');
      current = line;
      var project = header('project'), date = header('invoice_date');
      var life = pick('category').querySelector('option[value="equipment"]').getAttribute('data-life');
      var start = data || { name: item.value ? item.options[item.selectedIndex].text : '', category: 'equipment', in_service_on: date ? date.value : '', life: life, life_unit: 'months',
        salvage_value: '0', project: project ? project.value : '', project_from: '', project_to: '', project_share: '100' };
      dialog.querySelectorAll('[data-pa]').forEach(function (el) { var name = el.getAttribute('data-pa'); fill(el, start[name] === undefined ? '' : start[name]); });
      out('cost', cost.cost); out('quantity', cost.quantity || '—');
      tags(Math.min(parseInt(cost.quantity, 10) || 0, 100), start.tags);
      dialog.querySelector('[data-pa-result]').hidden = true;
      fail(''); use();
      dialog.showModal();
      refresh();
    });
  }
  function close() { seq += 1; current = null; clearTimeout(timer); if (dialog.open) dialog.close(); }
  function cancel() {
    var line = current;
    close();
    if (!line) return;
    if (details && !read(line)) line.choice.value = 'consumable';  // nothing was kept for it: the line stays an ordinary one
    draw(line.row);
  }

  dialog.addEventListener('input', function (event) {
    if (event.target.matches('[data-pa="category"]')) { pick('life').value = event.target.selectedOptions[0].getAttribute('data-life'); pick('life_unit').value = 'months'; }
    use();
    clearTimeout(timer);
    timer = setTimeout(refresh, 300);
  });
  dialog.querySelectorAll('[data-asset-cancel]').forEach(function (button) { button.addEventListener('click', cancel); });
  dialog.addEventListener('cancel', function (event) { event.preventDefault(); cancel(); });
  dialog.querySelector('[data-asset-save]').addEventListener('click', function () {
    if (saving || !current) return;
    saving = true;
    clearTimeout(timer);
    var line = current, data = typed();
    refresh().then(function (answer) {
      saving = false;
      if (!answer || !answer.ok) return;
      if (writer) data.seal = answer.seal;
      line.plan.value = JSON.stringify(data);
      close();
      draw(line.row);
    });
  });

  form.addEventListener('change', function (event) {
    if (event.target.matches('[data-asset-treatment]')) {
      var row = event.target.closest('.op-line');
      if (event.target.value === 'asset') open(row); else { parts(row).plan.value = ''; draw(row); }
      return;
    }
    if (event.target.matches('select[name$="-item"]')) {  // another item is another asset
      var line = parts(event.target.closest('.op-line'));
      if (line.plan.value) { line.plan.value = ''; line.choice.value = 'consumable'; }
    }
    drawAll();
  });
  form.addEventListener('input', function (event) {  // the reason an asset was refused stays until its line is edited
    if (event.target.matches('[data-asset-treatment]')) return;
    var row = event.target.closest('.op-line');
    if (row) parts(row).chip.removeAttribute('data-refused');
    drawAll();
  });
  form.addEventListener('click', function (event) {
    var opener = event.target.closest('[data-asset-open]');
    if (opener) { open(opener.closest('.op-line')); return; }
    if (event.target.closest('[data-clear-line], [data-add-line]')) drawAll();
  });
  new MutationObserver(function (records) {  // a new line is a copy of the last one: its asset is not copied
    records.forEach(function (record) { record.addedNodes.forEach(function (row) { if (row.nodeType === 1 && row.matches('.op-line')) { var line = parts(row); line.plan.value = ''; line.choice.value = 'consumable'; line.chip.removeAttribute('data-refused'); draw(row); } }); });
  }).observe(linesBox, { childList: true });
  drawAll();
})();
