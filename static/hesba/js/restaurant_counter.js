/* R-COUNTER-001: «كاشير سريع». A tap on a dish (or a sheet's add, or a ticket's + / − / remove) is posted with fetch and the
   server answers with the ticket as an HTML fragment, so the page never reloads. Every one of these is an ordinary form that works
   without JavaScript (a plain post, then a redirect back); this only takes over the submit. restaurant.js keeps doing the menu filter and
   the choice sheets (it runs first and cancels a submit whose required choice is missing, which is why this checks defaultPrevented). */
(function () {
  'use strict';
  var root = document.querySelector('[data-counter]');
  if (!root || !window.fetch || !window.FormData) { return; }
  var ticket = root.querySelector('[data-counter-ticket]');
  var kinds = document.querySelector('[data-counter-kinds]');
  var jump = document.querySelector('[data-counter-jump]');
  var box = document.querySelector('[data-counter-error]');
  var busy = false;
  var ACTIONS = ['add', 'combo', 'qty', 'void'];

  // fail(text): show the server's refusal, or the network notice when there is no text; clear(): hide the box after a success.
  var clear = function () { if (box) { box.textContent = ''; box.hidden = true; } };
  var fail = function (text) {
    if (!box) { return; }
    box.textContent = text || root.getAttribute('data-network-error') || '';
    box.hidden = !box.textContent;
    if (!box.hidden && box.scrollIntoView) { box.scrollIntoView({ block: 'nearest' }); }
  };
  var summary = function () {
    var one = ticket.querySelector('[data-ticket-summary]');
    if (!one || !jump) { return; }
    var count = one.getAttribute('data-count') || '0';
    var number = jump.querySelector('[data-jump-count]');
    var total = jump.querySelector('[data-jump-total]');
    if (number) { number.textContent = count; }
    if (total) { total.textContent = one.getAttribute('data-total') || ''; }
    jump.hidden = count === '0';
  };
  var settle = function (form) {  /* a sheet goes back to its first state, and its groups re-read (restaurant.js listens for change) */
    var sheet = form.closest('dialog');
    form.reset();
    Array.prototype.forEach.call(form.querySelectorAll('input[type=checkbox]'), function (input) { input.disabled = false; });
    Array.prototype.forEach.call(form.querySelectorAll('[data-combo-slot] [data-combo-choice], [data-group-max] input'), function (input) {
      input.dispatchEvent(new Event('change', { bubbles: true }));
    });
    if (sheet && sheet.open) { sheet.close(); }
  };
  var flash = function (form) {
    var tile = form.closest('[data-dish]');
    if (!tile) { return; }
    tile.classList.add('is-added');
    window.setTimeout(function () { tile.classList.remove('is-added'); }, 500);
  };

  document.addEventListener('submit', function (event) {
    if (event.defaultPrevented) { return; }
    var form = event.target;
    if (!form || !form.matches) { return; }
    var confirmText = form.getAttribute('data-counter-confirm');
    if (confirmText && !window.confirm(confirmText)) { event.preventDefault(); return; }
    var named = form.querySelector('input[name="action"]');
    if (!named || ACTIONS.indexOf(named.value) === -1) { return; }
    if (!root.contains(form) && !form.closest('dialog')) { return; }
    event.preventDefault();
    if (busy) { return; }
    /* R-WEIGHT-001: a plain tile of a dish sold by the kilo asks for the weight first, then posts it as the quantity. A tile that
       opens a choice or size sheet keeps its own sheet (its quantity box takes a decimal). */
    var weigh = window.HesbaWeight;
    if (named.value === 'add' && form.hasAttribute('data-weighed') && !form.closest('dialog') && !form.querySelector('[data-opens-sheet]') && weigh && weigh.ready()) {
      weigh.open({
        name: form.getAttribute('data-weigh-name') || '', price: form.getAttribute('data-weigh-price') || '0',
        restore: function () { var tap = form.querySelector('button'); if (tap) { tap.focus(); } },
        onConfirm: function (text) { send(form, named, text); }
      });
      return;
    }
    send(form, named, null);
  });

  /* The weight is added to this one post only (never left in the tile's form), so the next tap asks again. */
  function send(form, named, quantity) {
    if (busy) { return; }
    busy = true;
    var body = new FormData(form);
    if (quantity !== null) { body.set('quantity', quantity); }
    fetch(form.getAttribute("action") || window.location.href, {  // not form.action: the hidden input named "action" shadows it
      method: 'POST', body: body, credentials: 'same-origin', headers: { 'X-Requested-With': 'XMLHttpRequest' }
    }).then(function (response) {
      return response.json().then(function (data) { return { ok: response.ok, data: data }; });
    }).then(function (result) {
      if (typeof result.data.ticket === 'string') { ticket.innerHTML = result.data.ticket; summary(); }
      if (result.data.locked && kinds) { kinds.classList.add('is-locked'); }
      if (result.ok) {
        clear();
        if (named.value === 'add' || named.value === 'combo') { flash(form); }
        if (form.closest('dialog')) { settle(form); }
      } else {
        fail(result.data.error);
        var sheet = form.closest('dialog');
        if (sheet && sheet.open) { sheet.close(); }
      }
    }).catch(function () { fail(''); }).then(function () { busy = false; });
  }

  /* R-BUTCHER-001: the hidden frames of the «ادفع وابعت للمطبخ» banner print the kitchen ticket (and, when switched on, the receipt) by
     themselves: each page asks the browser to print when it loads. Two prints at once can lose one, so the next frame loads a little after
     the one before it has loaded. Without JavaScript only the first frame prints; the banner's links stay for the rest. */
  var frames = Array.prototype.slice.call(document.querySelectorAll('[data-counter-autoprint]'));
  frames.forEach(function (frame, index) {
    var next = frames[index + 1];
    if (!next) { return; }
    frame.addEventListener('load', function () {
      window.setTimeout(function () { next.setAttribute('src', next.getAttribute('data-src') || ''); }, 2500);
    });
  });
})();
