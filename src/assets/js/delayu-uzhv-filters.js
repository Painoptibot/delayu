'use strict';

/** Фильтры реестров УЖВ. Список договоров обновляется без перезагрузки страницы. */
document.addEventListener('DOMContentLoaded', function () {
  var DELAY = 1450;

  document.querySelectorAll('.uzhv-filter-form').forEach(function (form) {
    var timer = null;
    var requestSeq = 0;
    var region = document.getElementById('uzhvListRegion');

    function formUrl() {
      var params = new URLSearchParams(new FormData(form));
      params.delete('page');
      var action = form.getAttribute('action') || window.location.pathname;
      var query = params.toString();
      return query ? action + '?' + query : action;
    }

    function show(url) {
      if (!region) {
        window.location.assign(url);
        return;
      }
      var seq = ++requestSeq;
      region.style.opacity = '0.55';
      fetch(url, {
        headers: { 'X-Requested-With': 'XMLHttpRequest' },
        credentials: 'same-origin'
      })
        .then(function (response) { return response.ok ? response.text() : Promise.reject(); })
        .then(function (html) {
          if (seq !== requestSeq) return;
          var doc = new DOMParser().parseFromString(html, 'text/html');
          var next = doc.getElementById('uzhvListRegion');
          if (!next) {
            window.location.assign(url);
            return;
          }
          region.innerHTML = next.innerHTML;
          region.style.opacity = '';
          window.history.replaceState({}, '', url);
          if (window.uzhvRefreshListRows) window.uzhvRefreshListRows();
        })
        .catch(function () {
          if (seq !== requestSeq) return;
          region.style.opacity = '';
        });
    }

    function schedule() {
      clearTimeout(timer);
      timer = setTimeout(function () { show(formUrl()); }, DELAY);
    }

    form.addEventListener('submit', function (event) {
      if (!region) return;
      event.preventDefault();
      clearTimeout(timer);
      show(formUrl());
    });

    var textSelector = region
      ? 'input[type="search"], input[type="text"], input:not([type])'
      : 'input[name="q"]';
    form.querySelectorAll(textSelector).forEach(function (input) {
      input.addEventListener('input', schedule);
    });

    if (region) {
      form.querySelectorAll('select, input[type="date"]').forEach(function (control) {
        control.addEventListener('change', function () {
          clearTimeout(timer);
          show(formUrl());
        });
      });
    }

    if (!region) return;
    region.addEventListener('click', function (event) {
      var link = event.target.closest('a.page-link');
      if (!link) return;
      var href = link.getAttribute('href') || '';
      if (!href || href.charAt(0) === '#') return;
      event.preventDefault();
      var url = href.charAt(0) === '?' ? window.location.pathname + href : href;
      clearTimeout(timer);
      show(url);
    });
  });
});
