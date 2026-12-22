'use strict';

document.addEventListener('DOMContentLoaded', function () {
  var bar = document.getElementById('uzhvBulkBar');
  var form = document.getElementById('uzhvBulkForm');
  var idsWrap = document.getElementById('uzhvBulkIds');
  var countEl = document.getElementById('uzhvBulkCount');
  var table = document.querySelector('.uzhv-bulk-table');
  if (!bar || !form || !idsWrap || !table) return;

  var actionSelect = form.querySelector('.uzhv-bulk-action');
  var statusSelect = form.querySelector('.uzhv-bulk-status');
  function currentTable() {
    return document.querySelector('.uzhv-bulk-table');
  }

  function selected() {
    var live = currentTable();
    if (!live) return [];
    return Array.from(live.querySelectorAll('.uzhv-row-check')).filter(function (c) { return c.checked; });
  }

  function syncBar() {
    var sel = selected();
    if (countEl) countEl.textContent = String(sel.length);
    idsWrap.innerHTML = '';
    sel.forEach(function (cb) {
      var input = document.createElement('input');
      input.type = 'hidden';
      input.name = 'ids';
      input.value = cb.value;
      idsWrap.appendChild(input);
    });
    if (sel.length) {
      bar.classList.remove('d-none');
      bar.classList.add('d-flex');
    } else {
      bar.classList.add('d-none');
      bar.classList.remove('d-flex');
    }
  }

  if (actionSelect) {
    actionSelect.addEventListener('change', function () {
      var action = actionSelect.value;
      if (statusSelect) {
        statusSelect.classList.toggle('d-none', action !== 'status');
      }
      var assigneeSelect = form.querySelector('.uzhv-bulk-assignee');
      if (assigneeSelect) {
        assigneeSelect.classList.toggle('d-none', action !== 'assign');
      }
      var meetsSelect = form.querySelector('.uzhv-bulk-meets');
      if (meetsSelect) {
        meetsSelect.classList.toggle('d-none', action !== 'meets_criteria');
      }
      var programSelect = form.querySelector('.uzhv-bulk-program');
      if (programSelect) {
        programSelect.classList.toggle('d-none', action !== 'program');
      }
    });
  }

  document.addEventListener('click', function (e) {
    if (e.target && e.target.classList && e.target.classList.contains('uzhv-row-check')) {
      e.stopPropagation();
    }
  }, true);

  document.addEventListener('change', function (e) {
    var target = e.target;
    if (!target || !target.classList) return;
    if (target.classList.contains('uzhv-select-all')) {
      var live = target.closest('table');
      if (!live) return;
      live.querySelectorAll('.uzhv-row-check').forEach(function (cb) { cb.checked = target.checked; });
      syncBar();
    } else if (target.classList.contains('uzhv-row-check')) {
      syncBar();
    }
  });

  syncBar();
});
