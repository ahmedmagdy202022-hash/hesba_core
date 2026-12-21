/* «أكتر من مصروف»: add a line, and keep the total of the lines in view.
 *
 * The page opens with one line and works without this script (one expense can still be saved); the script adds a line by
 * copying the last one, removes a line, renumbers them so the form's indexes stay 0..n-1, and sums the amounts as they are typed. The server does the real checking. */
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

  function lines() { return box.querySelectorAll('.op-line'); }

  // Keep the lines numbered 0..n-1 in the form's names (the server reads them by index) and 1..n on screen,
  // show «حذف السطر» only while there is more than one line, and keep «+ مصروف جديد» within the limit.
  function renumber() {
    var all = lines();
    var limit = parseInt(max && max.value, 10) || 30;
    all.forEach(function (line, index) {
      line.querySelectorAll('[name], [id], [for]').forEach(function (el) {
        ['name', 'id', 'for'].forEach(function (attr) {
          var value = el.getAttribute(attr);
          if (value) { el.setAttribute(attr, value.replace(/lines-\d+-/, 'lines-' + index + '-')); }
        });
      });
      var number = line.querySelector('[data-line-no]');
      if (number) { number.textContent = String(index + 1); }
      var remove = line.querySelector('[data-remove-expense-line]');
      if (remove) { remove.hidden = all.length < 2; }
    });
    total.value = String(all.length);
    if (addButton) { addButton.disabled = all.length >= limit; }
    sum();
  }

  function addLine() {
    var all = lines();
    var limit = parseInt(max && max.value, 10) || 30;
    var last = all[all.length - 1];
    if (!last || all.length >= limit) { return; }
    var clone = last.cloneNode(true);
    clone.querySelectorAll('select, input, textarea').forEach(function (el) {
      if (el.tagName === 'SELECT') { el.selectedIndex = 0; }
      else { el.value = ''; }
    });
    clone.querySelectorAll('.op-field-error').forEach(function (el) { el.remove(); });
    clone.classList.remove('has-error');
    box.appendChild(clone);
    renumber();
    var first = clone.querySelector('select, input');
    if (first) { first.focus(); }
  }

  function removeLine(line) {
    if (lines().length < 2) { return; }
    line.remove();
    renumber();
  }

  if (addButton) { addButton.addEventListener('click', addLine); }
  form.addEventListener('click', function (event) {
    var button = event.target && event.target.closest ? event.target.closest('[data-remove-expense-line]') : null;
    if (button) { removeLine(button.closest('.op-line')); }
  });
  form.addEventListener('input', function (event) {
    if (event.target && /-amount$/.test(event.target.name || '')) { sum(); }
  });
  renumber();
}());
