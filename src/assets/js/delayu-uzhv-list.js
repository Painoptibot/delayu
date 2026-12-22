'use strict';

document.addEventListener('DOMContentLoaded', function () {
  var moreFilters = document.querySelector('.uzhv-fund-more-filters');
  if (moreFilters && window.matchMedia('(max-width: 767.98px)').matches && moreFilters.getAttribute('data-keep-open') !== '1') {
    moreFilters.open = false;
  }

  var modalEl = document.getElementById('uzhvModal');
  var bodyEl = document.getElementById('uzhvModalBody');
  var titleEl = document.getElementById('uzhvModalTitle');
  if (!modalEl || !bodyEl) return;
  var modal = bootstrap.Modal.getOrCreateInstance(modalEl);
  var rows = [];
  var activeIdx = -1;

  function refreshRows() {
    rows = Array.from(document.querySelectorAll('tbody tr[data-modal-url]'));
    rows.forEach(function (row) {
      row.classList.add('cursor-pointer');
    });
  }

  window.uzhvRefreshListRows = refreshRows;
  refreshRows();

  function isInteractive(target) {
    return target.closest('a, button, input:not(.uzhv-row-check):not(.uzhv-select-all), select, textarea, label, .form-check, .btn');
  }

  function modalPath(url) {
    return url ? String(url).split('?')[0] : '';
  }

  function openIdFromUrl(url) {
    var path = modalPath(url);
    if (path && /\/uzhv\/fund\/premises\/\d+\/modal\/?$/.test(path)) {
      try {
        return new URL(window.location.href).searchParams.get('open');
      } catch (e) {
        return null;
      }
    }
    var m = path && path.match(/\/(\d+)\/modal\/?$/);
    return m ? m[1] : null;
  }

  function syncBackButton() {
    var backBtn = document.getElementById('uzhvModalBack');
    if (!backBtn) return;
    var src = bodyEl.querySelector('[data-uzhv-modal-back]');
    if (src) {
      backBtn.classList.remove('d-none');
      backBtn.setAttribute('data-modal-url', src.getAttribute('data-modal-url') || '');
      backBtn.setAttribute('data-modal-title', src.getAttribute('data-modal-title') || '');
    } else {
      backBtn.classList.add('d-none');
      backBtn.removeAttribute('data-modal-url');
      backBtn.removeAttribute('data-modal-title');
    }
  }

  function syncOpenParam(id) {
    try {
      var u = new URL(window.location.href);
      if (id) {
        u.searchParams.set('open', id);
      } else {
        u.searchParams.delete('open');
      }
      window.history.replaceState({}, '', u.toString());
    } catch (e) { /* ignore */ }
  }

  function setActiveRow(idx) {
    rows.forEach(function (row, i) {
      row.classList.toggle('table-active', i === idx);
    });
    activeIdx = idx;
    if (idx >= 0 && rows[idx]) {
      rows[idx].scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    }
  }

  function load(url, title) {
    if (!url) return;
    if (titleEl && title) titleEl.textContent = title;
    bodyEl.innerHTML = '<div class="text-center py-5 text-muted">Загрузка…</div>';
    syncBackButton();
    modal.show();
    syncOpenParam(openIdFromUrl(url));
    fetch(url, { headers: { 'X-Requested-With': 'XMLHttpRequest' } })
      .then(function (r) { return r.ok ? r.text() : Promise.reject(); })
      .then(function (h) {
        bodyEl.innerHTML = h;
        syncBackButton();
        if (window.uzhvInitMapsIn) {
          window.uzhvInitMapsIn(bodyEl);
        }
        bodyEl.querySelectorAll('.uzhv-qr-details').forEach(function (el) {
          el.addEventListener('toggle', function () {
            if (!el.open) return;
            bodyEl.querySelectorAll('.uzhv-qr-details[open]').forEach(function (other) {
              if (other !== el) other.open = false;
            });
          });
        });
      })
      .catch(function () {
        bodyEl.innerHTML = '<div class="alert alert-danger mb-0">Ошибка загрузки карточки</div>';
        syncBackButton();
      });
  }

  window.uzhvOpenModal = load;

  document.addEventListener('input', function (e) {
    var input = e.target;
    if (!input || !input.matches || !input.matches('[data-uzhv-premise-filter]')) return;
    var query = (input.value || '').trim().toLowerCase();
    var root = input.closest('.uzhv-modal-section, .card, .uzhv-card-full') || document;
    root.querySelectorAll('[data-premise-number]').forEach(function (row) {
      var number = (row.getAttribute('data-premise-number') || '').toLowerCase();
      row.style.display = !query || number.indexOf(query) !== -1 ? '' : 'none';
    });
  });

  document.addEventListener('click', function (e) {
    var origin = e.target;
    if (!origin) return;
    if (origin.nodeType !== 1) origin = origin.parentElement;
    if (!origin || !origin.closest) return;
    var link = origin.closest('.uzhv-modal-link');
    if (!link) return;
    e.preventDefault();
    e.stopPropagation();
    load(link.getAttribute('data-modal-url'), link.getAttribute('data-modal-title'));
  }, true);

  document.addEventListener('click', function (e) {
    var copyBtn = e.target.closest('[data-uzhv-copy]');
    if (!copyBtn) return;
    var sel = copyBtn.getAttribute('data-uzhv-copy');
    var input = sel ? document.querySelector(sel) : null;
    var text = input ? input.value : copyBtn.getAttribute('data-uzhv-copy-text');
    if (!text) return;
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(function () {
        copyBtn.classList.add('btn-success');
        setTimeout(function () { copyBtn.classList.remove('btn-success'); }, 1200);
      });
    } else if (input) {
      input.select();
      document.execCommand('copy');
    }
  });

  document.addEventListener('click', function (e) {
    var origin = e.target;
    if (!origin) return;
    if (origin.nodeType !== 1) origin = origin.parentElement;
    if (!origin || !origin.closest) return;
    var btn = origin.closest('.uzhv-open');
    if (btn) {
      e.stopPropagation();
      var buttonRow = btn.closest('tr[data-modal-url]');
      if (buttonRow) {
        activeIdx = rows.indexOf(buttonRow);
        setActiveRow(activeIdx);
      }
      load(
        btn.getAttribute('data-modal-url'),
        buttonRow ? buttonRow.getAttribute('data-modal-title') : btn.getAttribute('data-modal-title')
      );
      return;
    }
    var row = origin.closest('tbody tr[data-modal-url]');
    if (!row || isInteractive(origin)) return;
    activeIdx = rows.indexOf(row);
    setActiveRow(activeIdx);
    load(row.getAttribute('data-modal-url'), row.getAttribute('data-modal-title'));
  });

  modalEl.addEventListener('hidden.bs.modal', function () {
    syncOpenParam(null);
  });

  document.addEventListener('keydown', function (e) {
    if (!rows.length) return;
    var tag = (e.target && e.target.tagName) || '';
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
    if (modalEl.classList.contains('show')) {
      if (e.key === 'Escape') return;
      return;
    }
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      var next = activeIdx < 0 ? 0 : Math.min(activeIdx + 1, rows.length - 1);
      setActiveRow(next);
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      var prev = activeIdx <= 0 ? 0 : activeIdx - 1;
      setActiveRow(prev);
    } else if (e.key === 'Enter' && activeIdx >= 0) {
      e.preventDefault();
      var row = rows[activeIdx];
      load(row.getAttribute('data-modal-url'), row.getAttribute('data-modal-title'));
    }
  });

  var listModals = {
    '/uzhv/cases/': '/uzhv/cases/{id}/modal/',
    '/uzhv/citizens/': '/uzhv/citizens/{id}/modal/',
    '/uzhv/appeals/': '/uzhv/appeals/{id}/modal/',
    '/uzhv/fund/': '/uzhv/fund/{id}/modal/',
    '/uzhv/contracts/': '/uzhv/contracts/{id}/modal/',
    '/uzhv/inspections/': '/uzhv/inspections/{id}/modal/',
    '/uzhv/prescriptions/': '/uzhv/prescriptions/{id}/modal/',
    '/uzhv/interagency/': '/uzhv/interagency/{id}/modal/',
    '/uzhv/court-cases/': '/uzhv/court-cases/{id}/modal/',
    '/uzhv/admin-protocols/': '/uzhv/admin-protocols/{id}/modal/',
    '/uzhv/young-families/': '/uzhv/young-families/{id}/modal/',
    '/uzhv/orphans/': '/uzhv/orphans/{id}/modal/'
  };

  var auto = document.querySelector('[data-auto-open-modal]');
  if (!auto) {
    var openId = '';
    try {
      openId = new URL(window.location.href).searchParams.get('open') || '';
    } catch (err) {
      openId = '';
    }
    if (/^\d+$/.test(openId)) {
      var path = window.location.pathname;
      if (path.length > 1 && path.charAt(path.length - 1) !== '/') path += '/';
      var pattern = listModals[path] || '';
      var modalUrl = pattern ? pattern.replace('{id}', openId) : '';
      if (!modalUrl && rows[0]) {
        var sampleUrl = rows[0].getAttribute('data-modal-url') || '';
        var replaced = sampleUrl.replace(/\/\d+(\/modal\/?)/, '/' + openId + '$1');
        if (replaced && replaced !== sampleUrl) modalUrl = replaced;
      }
      if (modalUrl) load(modalUrl, '');
    }
  } else {
    activeIdx = rows.indexOf(auto);
    if (activeIdx >= 0) setActiveRow(activeIdx);
    load(auto.getAttribute('data-modal-url'), auto.getAttribute('data-modal-title'));
  }
});
