'use strict';

function delayuDressForms(root) {
  var scope = root && root.querySelectorAll ? root : document;

  scope.querySelectorAll('select').forEach(function (el) {
    if (el.multiple || (el.size && el.size > 1)) return;
    if (el.classList.contains('select2-hidden-accessible')) return;
    if (el.closest('.select2-container, .flatpickr-calendar, #template-customizer')) return;
    if (!el.classList.contains('form-select')) el.classList.add('form-select');
  });

  scope.querySelectorAll('textarea').forEach(function (el) {
    if (el.closest('#template-customizer')) return;
    if (!el.classList.contains('form-control')) el.classList.add('form-control');
  });

  scope.querySelectorAll('input').forEach(function (el) {
    if (el.closest('#template-customizer, .flatpickr-calendar')) return;
    var type = (el.getAttribute('type') || 'text').toLowerCase();
    if (type === 'checkbox' || type === 'radio') {
      if (!el.classList.contains('form-check-input') && !el.classList.contains('btn-check')) {
        el.classList.add('form-check-input');
      }
      return;
    }
    if (type === 'file') {
      if (!el.classList.contains('form-control')) el.classList.add('form-control');
      return;
    }
    if (
      type === 'hidden' ||
      type === 'button' ||
      type === 'submit' ||
      type === 'reset' ||
      type === 'color' ||
      type === 'range' ||
      type === 'image' ||
      type === 'date' ||
      type === 'datetime-local' ||
      type === 'time'
    ) {
      return;
    }
    if (
      el.classList.contains('form-control') ||
      el.classList.contains('form-check-input') ||
      el.classList.contains('btn') ||
      el.classList.contains('flatpickr-input')
    ) {
      return;
    }
    el.classList.add('form-control');
  });

  if (window.delayuInitDatePickers) window.delayuInitDatePickers(scope);
}

window.delayuDressForms = delayuDressForms;

function delayuBootForms() {
  delayuDressForms(document);
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', delayuBootForms);
} else {
  delayuBootForms();
}

document.addEventListener('shown.bs.modal', function (event) {
  delayuDressForms(event.target);
});
document.addEventListener('shown.bs.offcanvas', function (event) {
  delayuDressForms(event.target);
});
