'use strict';

(function () {
  function digits(value) {
    return String(value || '').replace(/\D/g, '');
  }

  function formatCadastral(value) {
    var raw = digits(value).slice(0, 21);
    var parts = [];
    if (raw.length) parts.push(raw.slice(0, 2));
    if (raw.length > 2) parts.push(raw.slice(2, 4));
    if (raw.length > 4) parts.push(raw.slice(4, 11));
    if (raw.length > 11) parts.push(raw.slice(11));
    return parts.join(':');
  }

  function formatSnils(value) {
    var raw = digits(value).slice(0, 11);
    if (raw.length <= 3) return raw;
    if (raw.length <= 6) return raw.slice(0, 3) + '-' + raw.slice(3);
    if (raw.length <= 9) return raw.slice(0, 3) + '-' + raw.slice(3, 6) + '-' + raw.slice(6);
    return raw.slice(0, 3) + '-' + raw.slice(3, 6) + '-' + raw.slice(6, 9) + ' ' + raw.slice(9);
  }

  function formatPhone(value) {
    var raw = digits(value);
    if (raw.charAt(0) === '8') raw = '7' + raw.slice(1);
    if (raw.charAt(0) !== '7' && raw.length) raw = '7' + raw;
    raw = raw.slice(0, 11);
    var local = raw.slice(1);
    var out = raw.length ? '+7' : '';
    if (local.length) out += ' (' + local.slice(0, 3);
    if (local.length >= 3) out += ')';
    if (local.length > 3) out += ' ' + local.slice(3, 6);
    if (local.length > 6) out += '-' + local.slice(6, 8);
    if (local.length > 8) out += '-' + local.slice(8, 10);
    return out;
  }

  var FORMATTERS = {
    inn: function (value) { return digits(value).slice(0, 12); },
    kpp: function (value) { return digits(value).slice(0, 9); },
    ogrn: function (value) { return digits(value).slice(0, 15); },
    snils: formatSnils,
    cadastral: formatCadastral,
    oktmo: function (value) { return digits(value).slice(0, 11); },
    kbk: function (value) { return digits(value).slice(0, 20); },
    bik: function (value) { return digits(value).slice(0, 9); },
    uin: function (value) { return digits(value).slice(0, 25); },
    account: function (value) { return digits(value).slice(0, 20); },
    phone: formatPhone
  };

  var PLACEHOLDERS = {
    inn: '10 или 12 цифр',
    kpp: '9 цифр',
    ogrn: '13 или 15 цифр',
    snils: '000-000-000 00',
    cadastral: '23:43:0000000:123',
    oktmo: '8 или 11 цифр',
    kbk: '20 цифр',
    bik: '9 цифр',
    uin: '20 или 25 цифр',
    account: '20 цифр',
    phone: '+7 (___) ___-__-__'
  };

  var NAME_MASKS = {
    inn: 'inn', payer_inn: 'inn', payee_inn: 'inn', subject_inn: 'inn',
    kpp: 'kpp', payer_kpp: 'kpp', payee_kpp: 'kpp',
    ogrn: 'ogrn', snils: 'snils', cadastral_number: 'cadastral',
    oktmo: 'oktmo', default_oktmo: 'oktmo', kbk: 'kbk', gisgmp_kbk: 'kbk', bik: 'bik', uin: 'uin',
    phone: 'phone', treasury_account: 'account', corr_account: 'account'
  };

  function maskKind(input) {
    return input.getAttribute('data-mask') || NAME_MASKS[input.getAttribute('name') || ''] || '';
  }

  function bindMask(input) {
    if (input._delayuMaskBound) return;
    var kind = maskKind(input);
    var format = FORMATTERS[kind];
    if (!format) return;
    input.setAttribute('data-mask', kind);
    input._delayuMaskBound = true;
    if (!input.getAttribute('placeholder') && PLACEHOLDERS[kind]) {
      input.setAttribute('placeholder', PLACEHOLDERS[kind]);
    }
    if (input.value) input.value = format(input.value);
    input.addEventListener('input', function () {
      input.value = format(input.value);
    });
  }

  function showError(input, message) {
    input.classList.add('is-invalid');
    var box = input.parentNode.querySelector('.delayu-mask-error');
    if (!box) {
      box = document.createElement('div');
      box.className = 'invalid-feedback d-block delayu-mask-error';
      input.parentNode.appendChild(box);
    }
    box.textContent = message;
  }

  function clearError(input) {
    input.classList.remove('is-invalid');
    var box = input.parentNode.querySelector('.delayu-mask-error');
    if (box) box.remove();
  }

  function checkInput(input) {
    var kind = input.getAttribute('data-mask');
    var value = (input.value || '').trim();
    if (!kind || !value) {
      clearError(input);
      return true;
    }
    var raw = digits(value);
    var message = '';
    if (kind === 'inn' && raw.length !== 10 && raw.length !== 12) message = 'ИНН — 10 или 12 цифр.';
    if (kind === 'kpp' && raw.length !== 9) message = 'КПП — 9 цифр.';
    if (kind === 'ogrn' && raw.length !== 13 && raw.length !== 15) message = 'ОГРН — 13 цифр, ОГРНИП — 15 цифр.';
    if (kind === 'snils' && raw.length !== 11) message = 'СНИЛС — 11 цифр.';
    if (kind === 'cadastral' && (value.match(/:/g) || []).length >= 3 && !/^\d{2}:\d{2}:\d{6,7}:\d{1,9}$/.test(value)) message = 'Кадастровый номер: 23:43:0000000:123.';
    if (kind === 'oktmo' && raw.length !== 8 && raw.length !== 11) message = 'ОКТМО — 8 или 11 цифр.';
    if (kind === 'kbk' && raw.length !== 20) message = 'КБК — 20 цифр.';
    if (kind === 'bik' && raw.length !== 9) message = 'БИК — 9 цифр.';
    if (kind === 'uin' && raw.length !== 20 && raw.length !== 25) message = 'УИН — 20 или 25 цифр.';
    if (kind === 'account' && raw.length !== 20) message = 'Счёт — 20 цифр.';
    if (kind === 'phone' && raw.length !== 10 && raw.length !== 11) message = 'Телефон — 10 или 11 цифр.';
    if (message) {
      showError(input, message);
      return false;
    }
    clearError(input);
    return true;
  }

  function init(root) {
    var scope = root && root.querySelectorAll ? root : document;
    scope.querySelectorAll('input').forEach(bindMask);
  }

  document.addEventListener('submit', function (event) {
    var form = event.target;
    if (!form || !form.querySelectorAll) return;
    var ok = true;
    form.querySelectorAll('input[data-mask]').forEach(function (input) {
      if (!checkInput(input)) ok = false;
    });
    if (!ok) {
      event.preventDefault();
      event.stopPropagation();
    }
  }, true);

  window.delayuInitFieldMasks = init;

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', function () { init(document); });
  } else {
    init(document);
  }
})();
