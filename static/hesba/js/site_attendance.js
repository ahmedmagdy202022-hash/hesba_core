/* HG-150: clocking in from the site.
 *
 * «My attendance»: register the phone once (a WebAuthn platform credential), then each punch is signed by the phone after
 * its own unlock, carries the phone's location and, when the manager asks for it, a small photo of the face. The server
 * checks everything again (signature, distance, accuracy); nothing decided here is trusted.
 * The manager's site screen: «Use my current location» fills a project's latitude and longitude.
 *
 * The options (and their one-use challenge) are fetched when the page opens and refreshed every few minutes, so the
 * button can call the phone's prompt straight away inside the tap (Safari wants that).
 */
(function () {
  'use strict';

  var REFRESH_MS = 4 * 60 * 1000;

  function toBuffer(text) {
    var base = String(text).replace(/-/g, '+').replace(/_/g, '/');
    while (base.length % 4) { base += '='; }
    var raw = atob(base), out = new Uint8Array(raw.length);
    for (var i = 0; i < raw.length; i += 1) { out[i] = raw.charCodeAt(i); }
    return out.buffer;
  }

  function toText(buffer) {
    if (!buffer) { return null; }
    var bytes = new Uint8Array(buffer), raw = '';
    for (var i = 0; i < bytes.length; i += 1) { raw += String.fromCharCode(bytes[i]); }
    return btoa(raw).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  }

  function creationOptions(json) {
    var options = Object.assign({}, json);
    options.challenge = toBuffer(json.challenge);
    options.user = Object.assign({}, json.user, { id: toBuffer(json.user.id) });
    options.excludeCredentials = (json.excludeCredentials || []).map(function (item) { return Object.assign({}, item, { id: toBuffer(item.id) }); });
    return options;
  }

  function requestOptions(json) {
    var options = Object.assign({}, json);
    options.challenge = toBuffer(json.challenge);
    options.allowCredentials = (json.allowCredentials || []).map(function (item) { return Object.assign({}, item, { id: toBuffer(item.id) }); });
    return options;
  }

  function registrationJson(credential) {
    var response = credential.response;
    return JSON.stringify({
      id: credential.id, rawId: toText(credential.rawId), type: credential.type,
      authenticatorAttachment: credential.authenticatorAttachment || null, clientExtensionResults: {},
      response: { clientDataJSON: toText(response.clientDataJSON), attestationObject: toText(response.attestationObject),
                  transports: response.getTransports ? response.getTransports() : [] }
    });
  }

  function assertionJson(credential) {
    var response = credential.response;
    return JSON.stringify({
      id: credential.id, rawId: toText(credential.rawId), type: credential.type,
      authenticatorAttachment: credential.authenticatorAttachment || null, clientExtensionResults: {},
      response: { clientDataJSON: toText(response.clientDataJSON), authenticatorData: toText(response.authenticatorData),
                  signature: toText(response.signature), userHandle: toText(response.userHandle) }
    });
  }

  function once(options) {
    return new Promise(function (resolve, reject) {
      navigator.geolocation.getCurrentPosition(resolve, reject, options);
    });
  }

  /* The phone's GPS can take longer than a screen is willing to wait (indoors, a cold start, power saving), while the
   * network's location (Wi-Fi and towers) answers in seconds. So: a precise fix first; if it times out or is unavailable,
   * the network's, which the server then accepts or refuses on its own accuracy limit. "Denied" is never retried.
   * The error keeps its code (1 denied, 2 unavailable, 3 timeout) so the screen can say which one it was. */
  function locate() {
    if (!navigator.geolocation) { return Promise.reject({ code: 0 }); }
    return once({ enableHighAccuracy: true, timeout: 15000, maximumAge: 0 }).catch(function (error) {
      if (error && error.code === 1) { throw error; }
      return once({ enableHighAccuracy: false, timeout: 15000, maximumAge: 30000 });
    });
  }

  function locationMessage(element, error) {
    var code = error && error.code;
    var key = code === 1 ? 'data-location-denied' : (code === 2 || code === 3 ? 'data-location-weak' : 'data-no-location');
    return element.getAttribute(key) || element.getAttribute('data-no-location');
  }

  function shrink(file) {
    /* About 640 px on the long side, JPEG: a selfie of a few tens of KB instead of several MB. */
    return new Promise(function (resolve) {
      if (!file || !window.createImageBitmap) { resolve(file); return; }
      createImageBitmap(file).then(function (bitmap) {
        var scale = Math.min(1, 640 / Math.max(bitmap.width, bitmap.height));
        var canvas = document.createElement('canvas');
        canvas.width = Math.round(bitmap.width * scale);
        canvas.height = Math.round(bitmap.height * scale);
        canvas.getContext('2d').drawImage(bitmap, 0, 0, canvas.width, canvas.height);
        canvas.toBlob(function (blob) { resolve(blob || file); }, 'image/jpeg', 0.72);
      }).catch(function () { resolve(file); });
    });
  }

  function setupPunch(box) {
    var lang = box.getAttribute('data-lang') || 'ar';
    var csrf = (box.querySelector('input[name="csrfmiddlewaretoken"]') || {}).value || '';
    var errorBox = box.querySelector('[data-site-error]');
    var statusBox = box.querySelector('[data-site-status]');
    var registerButton = box.querySelector('[data-phone-register-button]');
    var checkButton = box.querySelector('[data-site-check]');
    var selfieInput = box.querySelector('[data-selfie]');
    var cached = null;
    var busy = false;      // a phone prompt is open or a signed answer is on its way
    var fetching = false;  // an options request is on its way to the server

    function show(element, text) { if (element) { element.textContent = text || ''; element.hidden = !text; } }
    function lock(disabled) { [registerButton, checkButton].forEach(function (button) { if (button) { button.disabled = disabled; } }); }
    function fail(text) { show(statusBox, ''); show(errorBox, text || box.getAttribute('data-retry')); setBusy(false); prefetch(); }
    function setBusy(state) {
      busy = state;
      lock(busy || fetching);
      if (busy) { show(errorBox, ''); show(statusBox, box.getAttribute('data-busy')); }
    }

    function post(url, data) {
      data.append('lang', lang);
      return fetch(url, { method: 'POST', body: data, credentials: 'same-origin', headers: { 'X-CSRFToken': csrf, 'X-Requested-With': 'XMLHttpRequest' } })
        .then(function (response) { return response.json().catch(function () { return { error: '' }; }); });
    }

    // New options replace the challenge the server keeps, so they are never fetched while a registration or a punch
    // is under way, and the buttons stay locked while a fetch is on its way, so a tap never signs a challenge that is
    // about to be replaced.
    function prefetch() {
      if (busy || fetching) { return; }
      var url = registerButton ? box.getAttribute('data-phone-options') : (checkButton ? box.getAttribute('data-punch-options') : null);
      if (!url) { return; }
      fetching = true;
      lock(true);
      post(url, new FormData()).then(function (reply) {
        if (reply.error) { cached = null; show(errorBox, reply.error); return; }
        cached = reply.options;
      }).catch(function () { cached = null; }).then(function () {
        fetching = false;
        lock(busy);
      });
    }

    if (!window.PublicKeyCredential || !navigator.credentials) {
      show(errorBox, box.getAttribute('data-no-webauthn'));
      [registerButton, checkButton].forEach(function (button) { if (button) { button.disabled = true; } });
      return;
    }

    if (registerButton) {
      registerButton.addEventListener('click', function () {
        if (busy || fetching) { return; }
        if (!cached) { fail(); return; }
        var options = creationOptions(cached);
        cached = null;
        setBusy(true);
        navigator.credentials.create({ publicKey: options }).then(function (credential) {
          var data = new FormData();
          data.append('credential', registrationJson(credential));
          return post(box.getAttribute('data-phone-register'), data);
        }).then(function (reply) {
          if (reply && reply.redirect) { window.location.href = reply.redirect; return; }
          fail(reply && reply.error);
        }).catch(function () { fail(); });
      });
    }

    if (checkButton) {
      checkButton.addEventListener('click', function () {
        if (busy || fetching) { return; }
        if (!cached) { fail(); return; }
        if (selfieInput && selfieInput.required && !(selfieInput.files && selfieInput.files[0])) { selfieInput.reportValidity(); return; }
        var options = requestOptions(cached);
        cached = null;
        setBusy(true);
        var signed;
        navigator.credentials.get({ publicKey: options }).then(function (credential) {
          signed = assertionJson(credential);
          return locate().catch(function (error) { var failure = new Error('location'); failure.code = error && error.code; throw failure; });
        }).then(function (position) {
          var selfie = selfieInput && selfieInput.files ? selfieInput.files[0] : null;
          return shrink(selfie).then(function (photo) {
            var data = new FormData();
            data.append('credential', signed);
            data.append('latitude', position.coords.latitude.toFixed(6));
            data.append('longitude', position.coords.longitude.toFixed(6));
            data.append('accuracy', String(Math.round(position.coords.accuracy)));
            if (photo) { data.append('selfie', photo, 'selfie.jpg'); }
            return post(box.getAttribute('data-punch'), data);
          });
        }).then(function (reply) {
          if (reply && reply.redirect) { window.location.href = reply.redirect; return; }
          fail(reply && reply.error);
        }).catch(function (error) {
          fail(error && error.message === 'location' ? locationMessage(box, error) : null);
        });
      });
    }

    prefetch();
    window.setInterval(prefetch, REFRESH_MS);
  }

  function setupHere() {
    var errorBox = document.querySelector('[data-here-error]');
    document.querySelectorAll('[data-here]').forEach(function (button) {
      button.addEventListener('click', function () {
        var form = button.closest('form');
        button.disabled = true;
        locate().then(function (position) {
          form.querySelector('[data-lat]').value = position.coords.latitude.toFixed(6);
          form.querySelector('[data-lng]').value = position.coords.longitude.toFixed(6);
          var link = form.querySelector('[data-map-link]');
          if (link) { link.value = ''; }
          if (errorBox) { errorBox.hidden = true; }
        }).catch(function (error) {
          if (errorBox) { errorBox.textContent = locationMessage(errorBox, error); errorBox.hidden = false; }
        }).then(function () { button.disabled = false; });
      });
    });
  }

  document.querySelectorAll('[data-site-punch]').forEach(setupPunch);
  setupHere();
}());
