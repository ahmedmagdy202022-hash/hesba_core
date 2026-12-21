/* «أكتر من مصروف»: add a line, and keep the total of the lines in view.
 *
 * The page works without this script (it ships three lines); the script adds a line by copying the last one and bumping the
 * formset index, the way the invoice form does, and sums the amounts as they are typed. The server does the real checking. */
(function () {
  'use strict';

  var form = document.querySelector('[data-expense-many-form]');
  if (!form) { return; }
  var box = form.querySelector('[data-expense-lines]');
  var total = form.querySelector('input[name="lines-TOTAL_FORMS"]');
  var max = form.querySelector('input[name="lines-MAX_NUM_FORMS"]');
  var addButton = form.querySelector('[data-add-expense-line]');
  var shown = form.querySelector('[data-lines-total]');

  // Comma for thousands, dot for decimals, like the money filter on the server (AGENTS.md section 3).
  function money(value) {
    var parts = value.toFixed(2).split('.');
    return parts[0].replace(/\B(?=(\d{3})+(?!\d))/g, ',') + '.' + parts[1];
  }

  function sum() {
    var all = 0;
    box.querySelectorAll('input[name$="-amount"]').forEach(function (input) {
      var value = parseFloat((input.value || '').replace(',', '.'));
      if (!isNaN(value)) { all += value; }
    });
    if (shown) { shown.textContent = money(all); }
  }

  function addLine() {
    var n = parseInt(total.value, 10) || 0;
    var limit = parseInt(max && max.value, 10) || 30;
    var last = box.querySelector('.op-line:last-of-type');
    if (!last || n >= limit) { return; }
    var clone = last.cloneNode(true);
    var from = n - 1;
    clone.querySelectorAll('[name], [id], [for]').forEach(function (el) {
      ['name', 'id', 'for'].forEach(function (attr) {
        var value = el.getAttribute(attr);
        if (value) { el.setAttribute(attr, value.replace('lines-' + from + '-', 'lines-' + n + '-')); }
      });
      if (el.tagName === 'SELECT') { el.selectedIndex = 0; }
      else if (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA') { el.value = ''; }
    });
    clone.querySelectorAll('.op-field-error').forEach(function (el) { el.remove(); });
    clone.classList.remove('has-error');
    var number = clone.querySelector('[data-line-no]');
    if (number) { number.textContent = String(n + 1); }
    box.appendChild(clone);
    total.value = String(n + 1);
    var first = clone.querySelector('select, input');
    if (first) { first.focus(); }
    if (n + 1 >= limit && addButton) { addButton.disabled = true; }
  }

  if (addButton) { addButton.addEventListener('click', addLine); }
  form.addEventListener('input', function (event) {
    if (event.target && /-amount$/.test(event.target.name || '')) { sum(); }
  });
  sum();
}());
