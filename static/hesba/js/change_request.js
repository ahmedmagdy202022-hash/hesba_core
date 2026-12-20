/* HG-156: «طلب تعديل» — the request dialog, and the team's answer, shown once. */
(function () {
  function lang() { return (document.body.dataset.lang || document.documentElement.lang || 'ar').indexOf('en') === 0 ? 'en' : 'ar'; }
  if (!document.body.dataset.lang) document.body.dataset.lang = lang();
  function csrf(form) { var f = form && form.querySelector('[name=csrfmiddlewaretoken]'); return f ? f.value : ((document.cookie.match(/csrftoken=([^;]+)/) || [])[1] || ''); }
  var words = {
    ar: { sending: 'بيتبعت…', empty: 'اكتب الطلب الأول.', thanks: 'وصل طلبك، هنرد عليك هنا.', failed: 'ماوصلش، جرّب تاني.' },
    en: { sending: 'Sending…', empty: 'Write the request first.', thanks: 'Got it, we will reply here.', failed: 'Not sent, please try again.' }
  };
  var dialog = document.querySelector('[data-chreq-dialog]');
  var open = document.querySelector('[data-chreq-open]');
  if (dialog && open && typeof dialog.showModal === 'function') {
    var form = dialog.querySelector('[data-chreq-form]');
    var status = dialog.querySelector('[data-chreq-status]');
    var send = dialog.querySelector('[data-chreq-send]');
    open.addEventListener('click', function () { status.textContent = ''; status.className = 'hs-chreq__status'; dialog.showModal(); form.querySelector('[data-chreq-message]').focus(); });
    dialog.querySelector('[data-chreq-close]').addEventListener('click', function () { dialog.close(); });
    dialog.addEventListener('click', function (event) { if (event.target === dialog) dialog.close(); });
    // Not a <form>: this widget is on every screen, and the report screens must carry no POST form.
    var field = form.querySelector('[data-chreq-message]');
    send.addEventListener('click', function () {
      var current = lang();
      if (!field.value.trim()) { status.textContent = words[current].empty; status.className = 'hs-chreq__status is-error'; field.focus(); return; }
      var body = new FormData();
      body.append('message', field.value);
      body.append('path', window.location.pathname + window.location.search);
      body.append('title', document.title || '');
      body.append('lang', current);
      send.disabled = true;
      status.textContent = words[current].sending;
      fetch(form.dataset.chreqUrl, { method: 'POST', body: body, credentials: 'same-origin', headers: { 'X-Requested-With': 'fetch', 'X-CSRFToken': csrf(form) } })
        .then(function (response) { return response.json().then(function (data) { return { ok: response.ok && data.ok, data: data }; }); })
        .then(function (result) {
          if (result.ok) { status.textContent = words[current].thanks; status.className = 'hs-chreq__status is-ok'; field.value = ''; setTimeout(function () { dialog.close(); }, 1600); }
          else { status.textContent = (result.data && result.data.error) || words[current].failed; status.className = 'hs-chreq__status is-error'; }
        })
        .catch(function () { status.textContent = words[current].failed; status.className = 'hs-chreq__status is-error'; })
        .then(function () { send.disabled = false; });
    });
  }
  var answer = document.querySelector('[data-chreq-answer]');
  if (answer && typeof answer.showModal === 'function') {
    answer.showModal();
    // Shown once: the server is told the moment it is on screen, so it does not come back on the next page.
    fetch(answer.dataset.chreqSeenUrl, { method: 'POST', credentials: 'same-origin', headers: { 'X-Requested-With': 'fetch', 'X-CSRFToken': csrf(answer) } });
    var close = function () { answer.close(); };
    answer.querySelector('[data-chreq-answer-close]').addEventListener('click', close);
    answer.querySelector('[data-chreq-answer-ok]').addEventListener('click', close);
  }
})();
