'use strict';

document.addEventListener('DOMContentLoaded', function () {
  if (!window.jQuery || !window.jQuery.fn.select2) return;
  var $ = window.jQuery;

  function visible(el) {
    return !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  }

  function initOne(el) {
    if (el.dataset.lookupReady || !visible(el) || el.disabled) return;
    var kind = el.getAttribute('data-lookup');
    var url = el.getAttribute('data-lookup-url');
    if (!kind || !url) return;
    el.dataset.lookupReady = '1';
    var parent = el.getAttribute('data-lookup-parent');
    $(el).select2({
      width: '100%',
      allowClear: !el.required,
      dropdownParent: parent ? $(parent) : undefined,
      placeholder: el.getAttribute('data-placeholder') || 'Начните вводить для поиска',
      minimumInputLength: 2,
      language: {
        errorLoading: function () { return 'Не удалось загрузить список'; },
        inputTooShort: function (args) {
          var text = (args && args.input) || '';
          var minimum = (args && args.minimum) || 2;
          var left = Math.max(1, minimum - text.length);
          return 'Введите ещё ' + left + ' символ(а)';
        },
        noResults: function () { return 'Ничего не найдено'; },
        searching: function () { return 'Поиск…'; },
        loadingMore: function () { return 'Загрузка…'; }
      },
      ajax: {
        url: url,
        dataType: 'json',
        delay: 250,
        data: function (params) {
          return { q: params.term || '', kind: kind };
        },
        processResults: function (data) {
          return { results: (data && data.results) || [] };
        }
      }
    });
  }

  function initAll() {
    document.querySelectorAll('select.uzhv-lookup').forEach(initOne);
  }

  initAll();
  $(document).on('select2:open', function () {
    window.setTimeout(function () {
      var field = document.querySelector('.select2-container--open .select2-search__field');
      if (!field) return;
      field.style.width = '100%';
      field.focus();
    }, 0);
  });
  document.addEventListener('change', function (event) {
    if (event.target && event.target.name === 'citizen_mode') {
      window.setTimeout(initAll, 0);
    }
  });
  document.addEventListener('click', function (event) {
    var trigger = event.target && event.target.closest
      ? event.target.closest('.btn-next, .btn-prev, .step-trigger')
      : null;
    if (trigger) window.setTimeout(initAll, 60);
  });
  document.addEventListener('uzhv-lookup-refresh', function () {
    window.setTimeout(initAll, 0);
  });
});
