/* PWA: register the (cache-free) service worker and drive the «نزّل أيقونة حسبة» / "Install Hesba icon" button.
   - Chrome / Edge (Windows, macOS, Linux, Android): capture beforeinstallprompt, show the button, call prompt() on click.
   - iPhone / iPad Safari has no install prompt: the same button shows a short hint about the Share sheet.
   - Hidden once installed, and never shown when already running as an installed app (standalone).
   Texts live in the templates (data-i18n / shell words), not here. */
(function(){
  'use strict';

  if ('serviceWorker' in navigator) {
    window.addEventListener('load', function(){
      navigator.serviceWorker.register('/sw.js', { scope: '/' }).catch(function(){ /* optional enhancement: never block the app */ });
    });
  }

  var wraps = document.querySelectorAll('[data-install-wrap]');
  if (!wraps.length) { return; }

  function standalone(){
    try {
      if (window.matchMedia('(display-mode: standalone)').matches) { return true; }
    } catch (e) { /* old browser */ }
    return window.navigator.standalone === true;
  }
  function isIos(){
    var ua = navigator.userAgent || '';
    return /iphone|ipad|ipod/i.test(ua) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
  }
  function show(visible){
    wraps.forEach(function(w){ w.hidden = !visible; });
  }
  function hideHints(){
    document.querySelectorAll('[data-install-hint]').forEach(function(h){ h.hidden = true; });
  }

  if (standalone()) { show(false); return; }

  var deferred = null;

  window.addEventListener('beforeinstallprompt', function(event){
    event.preventDefault();
    deferred = event;
    show(true);
  });
  window.addEventListener('appinstalled', function(){
    deferred = null;
    hideHints();
    show(false);
  });

  // iOS: no beforeinstallprompt ever fires, so offer the manual hint.
  if (isIos()) { show(true); }

  document.querySelectorAll('[data-install-app]').forEach(function(button){
    button.addEventListener('click', function(){
      if (deferred) {
        var saved = deferred;
        deferred = null;
        saved.prompt();
        // Accepted or dismissed, the saved prompt is spent; a later beforeinstallprompt shows the button again.
        saved.userChoice.then(function(){ show(false); }).catch(function(){ show(false); });
        return;
      }
      var wrap = button.closest('[data-install-wrap]');
      var hint = wrap && wrap.querySelector('[data-install-hint]');
      if (hint) { hint.hidden = !hint.hidden; }
    });
  });

  // Display mode can change while the page is open (install from the browser menu).
  try {
    window.matchMedia('(display-mode: standalone)').addEventListener('change', function(e){ if (e.matches) { show(false); } });
  } catch (e) { /* old browser */ }
})();
