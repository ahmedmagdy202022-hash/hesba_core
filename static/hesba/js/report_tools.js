/* FB-REPORTS: print (or save as PDF) and download for Excel, on every reading screen.
   Works on what the page shows (its summary figures and its tables, as this viewer sees them),
   and on every page of a long list: the other pages are fetched the same way the screen would show them. */
(function () {
  'use strict';
  var tools = document.querySelector('[data-report-tools]');
  var head = document.querySelector('.hs-print-head');
  var main = document.getElementById('hs-main') || document.querySelector('main');
  if (!tools || !main) return;
  var en = document.body.dataset.lang === 'en';

  function clean(text) { return (text || '').replace(/\s+/g, ' ').trim(); }
  function visible(el) { return !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length); }
  function tablesIn(root, mustShow) {
    return Array.prototype.filter.call(root.querySelectorAll('table'), function (t) {
      return (!mustShow || visible(t)) && !t.closest('form, [data-report-tools], .hs-feedback') && t.querySelector('td, th');
    });
  }
  function summaries() {
    return Array.prototype.filter.call(main.querySelectorAll('.op-summary-grid, .op-aging-summary'), visible);
  }
  if (!tablesIn(main, true).length && !summaries().length) return;  // nothing to print or export on this screen

  var title = clean((main.querySelector('h1') || {}).textContent || document.title);
  var row = main.querySelector('.op-title-row, .md-title-row');
  var slot = main.querySelector('[data-report-tools-slot]');  // UX Wave 2: the header's «⋯» menu holds them on a list screen
  if (slot) {
    slot.appendChild(tools);
    var more = slot.closest('[data-more-actions]');
    if (more) more.hidden = false;  // UX Wave 2: a «⋯» menu with nothing but print and Excel waits hidden until they arrive
  }
  else if (row && row.parentNode) row.parentNode.insertBefore(tools, row.nextSibling);
  else main.insertBefore(tools, main.firstChild);
  if (head) {
    main.insertBefore(head, main.firstChild);
    head.querySelector('[data-print-title]').textContent = title;
  }
  tools.hidden = false;

  /* ---- every page of a long list (whatever the pager looks like: follow "page=" links until there is no next) ---- */
  function hasPage(root, n) {
    return Array.prototype.some.call(root.querySelectorAll('a[href*="page="]'), function (a) {
      return new URL(a.getAttribute('href'), window.location.href).searchParams.get('page') === String(n);
    });
  }
  function pageUrl(n) {
    var url = new URL(window.location.href);
    url.searchParams.set('page', String(n));
    return url.toString();
  }
  /* A report that can give all its rows at once (data-all-rows = how many): one request, one reading. The file and the paper are
     made from that answer alone, its summary with its rows, never the summary on the screen beside rows read later. The rows are
     counted against the answer's own count: fewer is a failure the reader is told about, never a short file. */
  function loadWhole() {
    var url = new URL(window.location.href);
    url.searchParams.set('all', '1');
    url.searchParams.delete('page');
    return fetch(url.toString(), { credentials: 'same-origin', cache: 'no-store' }).then(function (response) {
      if (!response.ok) throw new Error('all rows: ' + response.status);
      return response.text();
    }).then(function (html) {
      var doc = new DOMParser().parseFromString(html, 'text/html');
      var root = doc.getElementById('hs-main') || doc.querySelector('main');
      var table = root && root.querySelector('table[data-paged][data-all-rows]');
      if (!table) throw new Error('all rows: no report in the answer');
      var count = Array.prototype.filter.call(table.tBodies[0].rows, function (tr) { return !tr.querySelector('td.op-empty'); }).length;
      if (count !== Number(table.dataset.allRows)) throw new Error('all rows: ' + count + ' of ' + table.dataset.allRows);
      return { root: root, rows: [], changed: figures(root) !== figures(main) };
    });
  }
  function figures(root) {
    return Array.prototype.map.call(root.querySelectorAll('.op-summary-grid strong, .op-aging-summary strong'), function (el) { return clean(el.textContent); }).join('|');
  }
  function tell(text, mark) {
    var hint = tools.querySelector('.hs-report-tools__hint');
    if (!hint) return;
    hint.setAttribute('role', 'alert');
    hint.setAttribute(mark, '');
    hint.textContent = text;
  }
  function newer(source) {
    if (!source.changed) return;
    tell(en ? 'The data changed after this page was opened. What you got has the newer figures, summary and rows together. Refresh the page to see them here.'
      : 'البيانات اتغيرت بعد ما فتحت الصفحة. اللي طلع لك فيه الأرقام الأحدث، الملخص والبنود مع بعض. حدّث الصفحة عشان تشوفها هنا.', 'data-report-newer');
  }
  function incomplete() {
    tell(en ? 'The full list could not be prepared, so nothing was downloaded or printed. Choose a shorter period and try again.'
      : 'القائمة الكاملة ما اتجهزتش، فمفيش حاجة نزلت أو اتطبعت. اختار فترة أقصر وجرّب تاني.', 'data-report-failed');
  }
  var allRows = null;  // per table index: the body rows of every page (empty: the page already has them all)
  /* What to export: {root: where the summary and tables are read, rows: the rows of the other pages per table, changed}. */
  function load() {
    if (main.querySelector('a[href*="page="]') && main.querySelector('table[data-paged][data-all-rows]')) return loadWhole();
    return loadAll().then(function (rows) { return { root: main, rows: rows, changed: false }; });
  }
  function loadAll() {
    if (allRows) return Promise.resolve(allRows);
    if (!main.querySelector('a[href*="page="]')) {
      allRows = [];
      return Promise.resolve(allRows);
    }
    var collected = [];
    var pagedOnly = !!main.querySelector('table[data-paged]');
    function fetchPage(n) {
      return fetch(pageUrl(n), { credentials: 'same-origin' }).then(function (response) { return response.text(); }).then(function (html) {
        var doc = new DOMParser().parseFromString(html, 'text/html');
        var root = doc.getElementById('hs-main') || doc.querySelector('main') || doc.body;
        tablesIn(root, false).forEach(function (table, index) {
          // UX Wave 2: on a page with one paged table (an item's movements) the other tables are whole on every page: once.
          if (pagedOnly && !table.hasAttribute('data-paged')) return;
          var rows = table.tBodies.length ? table.tBodies[0].rows : table.rows;
          collected[index] = (collected[index] || []).concat(Array.prototype.slice.call(rows));
        });
        return n < 200 && hasPage(root, n + 1) ? fetchPage(n + 1) : collected;
      });
    }
    return fetchPage(1).then(function (rows) { allRows = rows; return rows; });
  }

  /* ---- Excel (CSV, UTF-8 with a byte-order mark so Arabic opens right) ---- */
  /* literal: a name or a description that starts like a formula («=…», «+…», «-…», «@…») opens in a spreadsheet as the text it is,
     behind the apostrophe spreadsheets read as "text". A number stays a number, a negative one too. The same after a «;», which some
     regions' spreadsheets split on even inside our cell. Only what goes to a file passes here; the paper shows the text as written. */
  var INVISIBLE = /^[\u0000-\u0020\u007f-\u00a0\u00ad\u061c\u180e\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff]+/;
  function literal(text) {
    var bare = text.replace(INVISIBLE, '');
    if (/^[=+\-@\uff1d\uff0b\uff0d\uff20]/.test(bare) && !/^[+\-]?(\d[\d,]*(\.\d+)?\s?%?)?$/.test(bare)) text = "'" + text;
    return text.replace(/;(?=\s*[=+\-@])/g, ";'");
  }
  /* end literal */
  function quote(text) {
    text = literal(clean(text));
    return /[",\n;]/.test(text) ? '"' + text.replace(/"/g, '""') + '"' : text;
  }
  function cell(el) {
    var input = el.querySelector('input, select, textarea');
    if (input) return quote(input.value || '');
    if (el.querySelector('.hs-phone-only, br')) {  // UX Wave 2: a word a phone row adds («باقي», «عليه») is not data
      el = el.cloneNode(true);
      Array.prototype.forEach.call(el.querySelectorAll('br'), function (line) { line.replaceWith(' '); });
      Array.prototype.forEach.call(el.querySelectorAll('.hs-phone-only'), function (word) { word.remove(); });
      return quote(el.textContent);
    }
    return quote(el.innerText || el.textContent);
  }
  var FIELD_NAMES = en ? { date_from: 'From', date_to: 'To', q: 'Search', status: 'Status', period: 'Period' }
    : { date_from: 'من', date_to: 'إلى', q: 'بحث', status: 'الحالة', period: 'الفترة' };
  function filterPairs(root) {  // of the same reading: a filter picked but not applied is not what the rows were read with
    var lines = [];
    var form = root.querySelector('form.op-filters, form[method="get"]');
    if (!form) return lines;
    Array.prototype.forEach.call(form.querySelectorAll('input[name], select[name]'), function (field) {
      if (field.type === 'hidden' || field.type === 'submit' || !field.value) return;
      var label = field.id && form.querySelector('label[for="' + field.id + '"]');
      var name = label ? label.textContent : (field.getAttribute('aria-label') || FIELD_NAMES[field.name] || field.placeholder || field.name);
      var value = field.tagName === 'SELECT' ? (field.options[field.selectedIndex] || {}).text : field.value;
      lines.push([clean(name), clean(value)]);
    });
    return lines;
  }
  function headingFor(table) {
    var node = table.closest('.op-table-wrap') || table;
    for (var prev = node.previousElementSibling; prev; prev = prev.previousElementSibling) {
      if (/^H[1-4]$/.test(prev.tagName)) return clean(prev.textContent);
      if (prev.tagName === 'TABLE' || prev.classList.contains('op-table-wrap')) break;
    }
    var caption = table.querySelector('caption');
    return caption ? clean(caption.textContent) : '';
  }
  function bodyRows(table, rows, index) {
    if (rows[index]) return rows[index];
    return Array.prototype.slice.call(table.tBodies.length ? table.tBodies[0].rows : table.rows);
  }
  function csv(source) {
    var rows = source.rows;
    var grids = source.root === main ? summaries() : source.root.querySelectorAll('.op-summary-grid, .op-aging-summary');
    var lines = [quote(title)].concat(filterPairs(source.root).map(function (pair) { return pair.map(quote).join(','); }));
    Array.prototype.forEach.call(grids, function (grid) {
      lines.push('');
      Array.prototype.forEach.call(grid.querySelectorAll('article'), function (card) {
        var label = card.querySelector('small');
        var value = card.querySelector('strong');
        if (label && value) lines.push([cell(label), cell(value)].join(','));
      });
    });
    tablesIn(source.root, false).forEach(function (table, index) {
      lines.push('');
      var heading = headingFor(table);
      if (heading) lines.push(quote(heading));
      var headRows = table.tHead ? Array.prototype.slice.call(table.tHead.rows) : [];
      var footRows = table.tFoot ? Array.prototype.slice.call(table.tFoot.rows) : [];
      // A column with no heading holds buttons and links ("edit", "statement"): not data.
      var header = headRows.length ? headRows[headRows.length - 1] : null;
      var skip = {};
      if (header) Array.prototype.forEach.call(header.cells, function (th, i) { if (!clean(th.textContent)) skip[i] = true; });
      var width = header ? header.cells.length : -1;
      headRows.concat(bodyRows(table, rows, index), footRows).forEach(function (tr) {
        var cells = Array.prototype.filter.call(tr.cells, function (td, i) { return tr.cells.length !== width || !skip[i]; });
        lines.push(cells.map(cell).join(','));
      });
    });
    return '﻿' + lines.join('\r\n');
  }
  function stamp() {
    var d = new Date();
    function two(n) { return (n < 10 ? '0' : '') + n; }
    return d.getFullYear() + '-' + two(d.getMonth() + 1) + '-' + two(d.getDate());
  }
  function busy(button, on) {
    button.disabled = on;
    button.setAttribute('aria-busy', on ? 'true' : 'false');
  }

  var excel = tools.querySelector('[data-report-excel]');
  excel.addEventListener('click', function () {
    busy(excel, true);
    load().then(function (source) {
      var name = title.replace(/[\\/:*?"<>|]+/g, ' ').slice(0, 60) || 'hesba';
      var link = document.createElement('a');
      link.href = URL.createObjectURL(new Blob([csv(source)], { type: 'text/csv;charset=utf-8' }));
      link.download = name + ' ' + stamp() + '.csv';
      document.body.appendChild(link);
      link.click();
      setTimeout(function () { URL.revokeObjectURL(link.href); link.remove(); }, 0);
      newer(source);
    }).catch(incomplete).finally(function () { busy(excel, false); });
  });

  /* ---- print: every page of the list on paper, then the screen as it was ---- */
  var printButton = tools.querySelector('[data-report-print]');
  printButton.addEventListener('click', function () {
    busy(printButton, true);
    var when = head && head.querySelector('[data-print-when]');
    if (when) when.textContent = new Date().toLocaleString(en ? 'en-GB' : 'ar-EG');
    load().then(function (source) {
      var rows = source.rows, swapped = [], screen = null;
      var filters = head && head.querySelector('[data-print-filters]');
      if (filters) filters.textContent = filterPairs(source.root).map(function (pair) { return pair.join(': '); }).join(' · ');
      if (source.root !== main) {  // one reading: the paper is that answer whole, and the screen comes back after it
        screen = document.createDocumentFragment();
        while (main.firstChild) screen.appendChild(main.firstChild);
        if (head) main.appendChild(head);
        Array.prototype.forEach.call(source.root.childNodes, function (node) { main.appendChild(document.importNode(node, true)); });
        Array.prototype.forEach.call(main.querySelectorAll('form, script'), function (el) { el.remove(); });
      }
      tablesIn(main, false).forEach(function (table, index) {
        if (!rows[index] || !table.tBodies.length) return;
        var full = document.createElement('tbody');
        rows[index].forEach(function (tr) { full.appendChild(document.importNode(tr, true)); });
        swapped.push([table, full, table.tBodies[0]]);
        table.replaceChild(full, table.tBodies[0]);
      });
      var restore = function () {
        if (screen) {
          if (head) screen.insertBefore(head, screen.firstChild);
          main.replaceChildren(screen);
          screen = null;
        }
        swapped.forEach(function (entry) { entry[0].replaceChild(entry[2], entry[1]); });
        window.removeEventListener('afterprint', restore);
      };
      window.addEventListener('afterprint', restore);
      window.print();
      newer(source);
    }).catch(incomplete).finally(function () { busy(printButton, false); });
  });
})();
