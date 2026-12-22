'use strict';

(function () {
  var STORAGE_KEY = 'delayuModuleHintsEnabled:v5';

  function hintsGloballyEnabled() {
    return localStorage.getItem(STORAGE_KEY) !== '0';
  }

  function releaseHint(el) {
    if (el && el.parentNode) el.remove();
    document.dispatchEvent(new CustomEvent('delayu-module-hint-changed'));
  }

  window.delayuModuleHints = {
    STORAGE_KEY: STORAGE_KEY,
    isEnabled: hintsGloballyEnabled,
    setEnabled: function (enabled) {
      localStorage.setItem(STORAGE_KEY, enabled ? '1' : '0');
      document.body.classList.toggle('delayu-module-hints-disabled', !enabled);
      if (!enabled) releaseHint(document.getElementById('delayuModuleHint'));
    },
  };

  document.addEventListener('DOMContentLoaded', function () {
    if (!hintsGloballyEnabled()) {
      document.body.classList.add('delayu-module-hints-disabled');
      releaseHint(document.getElementById('delayuModuleHint'));
      return;
    }

    var el = document.getElementById('delayuModuleHint');
    if (!el) return;
    var code = el.getAttribute('data-hint-code') || 'default';
    var key = 'delayuHintDismiss:v5:' + code;
    if (localStorage.getItem(key) === '1') {
      releaseHint(el);
      return;
    }
    var close = el.querySelector('.delayu-module-hint-close');
    if (close) {
      close.addEventListener('click', function (event) {
        event.preventDefault();
        event.stopPropagation();
        localStorage.setItem(key, '1');
        releaseHint(el);
      });
    }
  });
})();
