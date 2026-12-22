'use strict';

function delayuInitDatePickers(root) {
  if (typeof flatpickr === 'undefined') return;
  var scope = root || document;
  var ru = {
    weekdays: {
      shorthand: ['Вс', 'Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб'],
      longhand: ['Воскресенье', 'Понедельник', 'Вторник', 'Среда', 'Четверг', 'Пятница', 'Суббота']
    },
    months: {
      shorthand: ['Янв', 'Фев', 'Мар', 'Апр', 'Май', 'Июн', 'Июл', 'Авг', 'Сен', 'Окт', 'Ноя', 'Дек'],
      longhand: [
        'Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь',
        'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь'
      ]
    },
    firstDayOfWeek: 1,
    rangeSeparator: ' — ',
    weekAbbreviation: 'Нед',
    scrollTitle: 'Прокрутите для выбора',
    toggleTitle: 'Нажмите для переключения'
  };

  scope.querySelectorAll('input[type="date"], input[type="datetime-local"], input[type="time"], .delayu-date').forEach(function (el) {
    if (el._flatpickr || el.classList.contains('flatpickr-input')) return;
    var kind = (el.getAttribute('type') || '').toLowerCase();
    var value = el.value;
    var compact = el.classList.contains('form-control-sm');
    var withTime = kind === 'datetime-local';
    var timeOnly = kind === 'time';
    if (kind === 'date' || withTime || timeOnly) {
      el.type = 'text';
      if (value) el.value = value;
    }
    el.classList.add('form-control');
    var altClass = 'form-control' + (compact ? ' form-control-sm' : '');
    var picker = flatpickr(el, {
      locale: ru,
      enableTime: withTime || timeOnly,
      noCalendar: timeOnly,
      dateFormat: timeOnly ? 'H:i' : (withTime ? 'Y-m-d\\TH:i' : 'Y-m-d'),
      altInput: true,
      altFormat: timeOnly ? 'H:i' : (withTime ? 'd.m.Y H:i' : 'd.m.Y'),
      altInputClass: altClass,
      allowInput: true,
      monthSelectorType: 'static',
      static: !compact,
      time_24hr: true
    });
    if (picker.altInput) {
      if (el.style.width) picker.altInput.style.width = el.style.width;
      if (el.style.minWidth) picker.altInput.style.minWidth = el.style.minWidth;
      if (el.title) picker.altInput.title = el.title;
      picker._delayuAnnounced = picker.input ? (picker.input.value || '') : '';
      var replaceOnType = false;
      picker.altInput.addEventListener('focus', function () {
        var input = picker.altInput;
        replaceOnType = /^\d{1,2}\.\d{1,2}\.\d{4}$/.test((input.value || '').trim());
        if (!replaceOnType) return;
        setTimeout(function () {
          if (document.activeElement === input) input.select();
        }, 0);
      });
      picker.altInput.addEventListener('mouseup', function (event) {
        if (!replaceOnType) return;
        event.preventDefault();
        picker.altInput.select();
        replaceOnType = false;
      });
      picker.altInput.addEventListener('input', function () {
        delayuFollowPicker(picker);
      });
      picker.altInput.addEventListener('change', function () {
        delayuCommitPicker(picker);
      });
      picker.altInput.addEventListener('blur', function () {
        delayuCommitPicker(picker);
      });
    }
  });
}

function delayuReadTypedDate(text) {
  var full = text.match(/^(\d{1,2})\.(\d{1,2})\.(\d{4})$/);
  var partial = text.match(/^(\d{1,2})\.(\d{1,2})/);
  var match = full || partial;
  if (!match) return null;
  var day = Number(match[1]);
  var month = Number(match[2]);
  var year = full ? Number(full[3]) : new Date().getFullYear();
  if (month < 1 || month > 12 || day < 1 || day > 31) return null;
  var date = new Date(year, month - 1, day);
  if (date.getMonth() !== month - 1 || date.getDate() !== day) return null;
  return date;
}

function delayuFollowPicker(picker) {
  if (!picker || !picker.altInput || picker._delayuLock) return;
  var text = (picker.altInput.value || '').trim();
  if (!text) return;
  var parsed = delayuReadTypedDate(text);
  if (!parsed || typeof picker.jumpToDate !== 'function') return;
  picker.jumpToDate(parsed);
}

function delayuCommitPicker(picker) {
  if (!picker || !picker.altInput || picker._delayuLock) return;
  var text = (picker.altInput.value || '').trim();
  if (!text) {
    picker.clear(false);
    delayuAnnouncePicker(picker);
    return;
  }
  if (!/^\d{1,2}\.\d{1,2}\.\d{4}$/.test(text)) return;
  var parsed = picker.parseDate(text, picker.config.altFormat);
  if (!parsed) return;
  var iso = picker.formatDate(parsed, picker.config.dateFormat);
  if ((picker.input.value || '') !== iso) {
    picker._delayuLock = true;
    picker.setDate(parsed, false);
    picker._delayuLock = false;
  }
  delayuAnnouncePicker(picker);
}

function delayuAnnouncePicker(picker) {
  if (!picker.input) return;
  var iso = picker.input.value || '';
  if (picker._delayuAnnounced === iso) return;
  picker._delayuAnnounced = iso;
  picker.input.dispatchEvent(new Event('change', { bubbles: true }));
}
window.delayuInitDatePickers = delayuInitDatePickers;

function delayuBootPickers() {
  delayuInitDatePickers(document);
}

document.addEventListener('submit', function (event) {
  var form = event.target;
  if (!form || !form.querySelectorAll) return;
  form.querySelectorAll('input').forEach(function (el) {
    if (el._flatpickr) delayuCommitPicker(el._flatpickr);
  });
}, true);

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', delayuBootPickers);
} else {
  delayuBootPickers();
}
