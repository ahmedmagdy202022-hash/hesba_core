/* R-CALLER-001 (HG-143): «مين بيتصل؟». Polls the call feed every 4 seconds (it pauses while the tab is hidden) and shows one card per call
   that nobody has chosen for yet. Nothing routes by itself: a card's buttons post the cashier's choice, and only then does the page move.
   A card is built once per call id (a poll never re-renders it, so a screen reader hears each call once); the × only hides it on this
   screen (the call stays «new» and is in the calls list). It stops for good if the session ended or the feed is no longer allowed. */
(function () {
  'use strict';
  /* Set-up page: «انسخ» copies the address that is shown once; a form with data-confirm asks first. Both work on any page this file is on. */
  document.addEventListener('click', function (event) {
    var button = event.target.closest ? event.target.closest('[data-copy-target]') : null;
    if (!button) { return; }
    var field = document.getElementById(button.getAttribute('data-copy-target'));
    if (!field) { return; }
    var done = function () {
      var label = button.getAttribute('data-copied');
      if (label) { button.textContent = label; }
    };
    field.focus();
    field.select();
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(field.value).then(done, function () { try { document.execCommand('copy'); done(); } catch (error) { /* the text is selected: copy by hand */ } });
    } else {
      try { document.execCommand('copy'); done(); } catch (error) { /* the text is selected: copy by hand */ }
    }
  });
  document.addEventListener('submit', function (event) {
    var form = event.target;
    var ask = form && form.getAttribute ? form.getAttribute('data-confirm') : null;
    if (ask && !window.confirm(ask)) { event.preventDefault(); }
  });
  var stack = document.querySelector('[data-call-stack]');
  var template = stack && stack.querySelector('[data-call-template]');
  if (!stack || !template || !window.fetch || !window.FormData) { return; }
  var feedUrl = stack.getAttribute('data-feed-url');
  var lang = stack.getAttribute('data-lang') || 'ar';
  var interval = parseInt(stack.getAttribute('data-poll-ms'), 10) || 4000;
  var tokenInput = stack.querySelector('input[name="csrfmiddlewaretoken"]');
  var KEY = 'hesba-call-hidden';
  var cards = {};
  var timer = null;
  var stopped = false;
  var busy = false;

  var hidden = function () {
    try { return JSON.parse(window.sessionStorage.getItem(KEY) || '[]'); } catch (error) { return []; }
  };
  var hide = function (id) {
    var list = hidden();
    if (list.indexOf(id) === -1) { list.push(id); }
    try { window.sessionStorage.setItem(KEY, JSON.stringify(list.slice(-50))); } catch (error) { /* private mode: it only comes back */ }
  };
  var text = function (node, selector, value) {
    var one = node.querySelector(selector);
    if (!one) { return null; }
    one.textContent = value || '';
    one.hidden = !value;
    return one;
  };
  var remove = function (id) {
    var node = cards[id];
    if (node && node.parentNode) { node.parentNode.removeChild(node); }
    delete cards[id];
  };
  var note = function (node, message) { text(node, '[data-call-note]', message); };

  var choose = function (node, call, choice, button) {
    var buttons = node.querySelectorAll('[data-call-choice]');
    Array.prototype.forEach.call(buttons, function (one) { one.disabled = true; });
    var body = new FormData();
    body.append('action', choice);
    body.append('lang', lang);
    window.fetch(call.act_url, {
      method: 'POST', credentials: 'same-origin', body: body,
      headers: { 'X-Requested-With': 'XMLHttpRequest', 'X-CSRFToken': tokenInput ? tokenInput.value : '', 'Accept': 'application/json' }
    }).then(function (response) {
      return response.json().catch(function () { return {}; }).then(function (data) { return { status: response.status, data: data }; });
    }).then(function (result) {
      if (result.status === 200 && result.data.ok) {
        hide(call.id);
        if (result.data.go) { window.location.href = result.data.go; } else { remove(call.id); }
        return;
      }
      /* 409: another cashier chose first. The card says who, then goes away; anything else re-enables the buttons. */
      if (result.status === 409) {
        note(node, result.data.message);
        hide(call.id);
        window.setTimeout(function () { remove(call.id); }, 5000);
        return;
      }
      note(node, result.data.message || template.getAttribute('data-network'));
      Array.prototype.forEach.call(buttons, function (one) { one.disabled = false; });
    }).catch(function () {
      note(node, template.getAttribute('data-network'));
      Array.prototype.forEach.call(buttons, function (one) { one.disabled = false; });
    });
  };

  var build = function (call) {
    var node = template.content.firstElementChild.cloneNode(true);
    node.setAttribute('data-call-id', call.id);
    var phone = node.querySelector('[data-call-phone]');
    if (phone) { phone.textContent = call.phone; }
    text(node, '[data-call-name]', call.name || template.getAttribute('data-unknown'));
    var last = call.last_order ? template.getAttribute('data-last') + ': ' + call.last_order.number + ' · ' + call.last_order.date + ' · ' + call.last_order.total : '';
    text(node, '[data-call-last]', last);
    text(node, '[data-call-address]', call.address ? template.getAttribute('data-address') + ': ' + call.address : '');
    var repeat = node.querySelector('[data-call-choice="repeat"]');
    if (repeat && !call.last_order) { repeat.parentNode.removeChild(repeat); }
    node.addEventListener('click', function (event) {
      var target = event.target.closest ? event.target.closest('button') : null;
      if (!target) { return; }
      if (target.hasAttribute('data-call-close')) { hide(call.id); remove(call.id); return; }
      var choice = target.getAttribute('data-call-choice');
      if (choice) { choose(node, call, choice, target); }
    });
    return node;
  };

  var show = function (rows) {
    var skip = hidden();
    var live = {};
    rows.forEach(function (call) {
      live[call.id] = true;
      if (cards[call.id] || skip.indexOf(call.id) !== -1) { return; }
      cards[call.id] = build(call);
      stack.appendChild(cards[call.id]);
    });
    Object.keys(cards).forEach(function (id) { if (!live[id]) { remove(id); } });  /* chosen elsewhere, or older than 15 minutes now */
  };

  var stop = function () { stopped = true; if (timer) { window.clearTimeout(timer); timer = null; } };
  var schedule = function () {
    if (stopped) { return; }
    if (timer) { window.clearTimeout(timer); }
    timer = window.setTimeout(poll, interval);
  };

  function poll() {
    if (timer) { window.clearTimeout(timer); timer = null; }
    if (stopped) { return; }
    if (document.hidden) { return; }  /* visibilitychange starts it again */
    if (busy) { schedule(); return; }
    busy = true;
    window.fetch(feedUrl, { credentials: 'same-origin', headers: { 'Accept': 'application/json', 'X-Requested-With': 'XMLHttpRequest' } })
      .then(function (response) {
        var type = response.headers.get('Content-Type') || '';
        if (response.redirected || response.status === 401 || response.status === 403 || type.indexOf('json') === -1) { stop(); return null; }
        return response.json();
      })
      .then(function (data) { if (data && data.calls) { show(data.calls); } })
      .catch(function () { /* offline for a moment: try again next time */ })
      .then(function () { busy = false; schedule(); });
  }

  document.addEventListener('visibilitychange', function () { if (!document.hidden && !stopped) { poll(); } });
  poll();
})();
