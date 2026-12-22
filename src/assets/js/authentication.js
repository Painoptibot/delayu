/**
 *  Pages Authentication
 * This Used in all authentication pages
 */

'use strict';
const formAuthentication = document.querySelector('#formAuthentication');
const btnSubmit = document.getElementById('btnSubmit');
const btnText = document.getElementById('btnText');
const btnLoader = document.getElementById('btnLoader');

document.addEventListener('DOMContentLoaded', function (e) {
  (function () {
    // Validate the form using FormValidation library
    if (formAuthentication) {
      const fv = FormValidation.formValidation(formAuthentication, {
        fields: {
          username: {
            validators: {
              notEmpty: {
                message: 'Введите логин'
              }
            }
          },
          email: {
            validators: {
              notEmpty: {
                message: 'Введите email'
              },
              emailAddress: {
                message: 'Введите корректный email'
              }
            }
          },
          'email-username': {
            validators: {
              notEmpty: {
                message: 'Введите логин'
              }
            }
          },
          password: {
            validators: {
              notEmpty: {
                message: 'Введите пароль'
              }
            }
          },
          'confirm-password': {
            validators: {
              notEmpty: {
                message: 'Повторите пароль'
              },
              identical: {
                compare: function () {
                  return formAuthentication.querySelector('[name="password"]').value;
                },
                message: 'Пароли не совпадают'
              }
            }
          },
          terms: {
            validators: {
              notEmpty: {
                message: 'Нужно принять условия'
              }
            }
          }
        },
        plugins: {
          trigger: new FormValidation.plugins.Trigger(),
          bootstrap5: new FormValidation.plugins.Bootstrap5({
            eleValidClass: '',
            rowSelector: '.form-control-validation'
          }),
          submitButton: new FormValidation.plugins.SubmitButton(),

          defaultSubmit: new FormValidation.plugins.DefaultSubmit(),
          autoFocus: new FormValidation.plugins.AutoFocus()
        },
        init: instance => {
          instance.on('plugins.message.placed', function (e) {
            if (e.element.parentElement.classList.contains('input-group')) {
              e.element.parentElement.insertAdjacentElement('afterend', e.messageElement);
            }
          });
        }
      });

      if (btnSubmit && btnText && btnLoader) {
        // Show loading state on form submission
        btnSubmit.addEventListener('click', function (event) {
          event.preventDefault(); // Prevent default form submission

          // Check if the form is valid
          fv.validate().then(function (status) {
            if (status === 'Valid') {
              // If the form is valid, show loading state
              btnSubmit.classList.add('disabled');
              btnText.textContent = 'Отправка... ';
              btnLoader.classList.remove('visually-hidden');
            }
          });
        });
      }
    }
  })();
});
