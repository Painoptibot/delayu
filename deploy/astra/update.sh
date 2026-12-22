#!/usr/bin/env bash
# Обновление версии (запуск от root после выкладки нового кода в APP_DIR).
#   bash /opt/delayu/deploy/astra/update.sh
# Порядок: резервная копия -> зависимости -> миграции -> роли контура -> статика -> перезапуск -> проверка.
# При ошибке миграции восстановление: delayu-restore <каталог копии, созданной на первом шаге>.
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/delayu}"
APP_USER="${APP_USER:-delayu}"
WHEELHOUSE="${WHEELHOUSE:-}"

step() { echo "==> $*"; }
as_app() { sudo -u "${APP_USER}" bash -c "cd '${APP_DIR}' && $*"; }

cd "${APP_DIR}"

if [[ "${UPDATE_SKIP_BACKUP:-0}" != "1" ]]; then
  step "Резервная копия перед обновлением"
  BACKUP_TAG=pre-update /usr/local/sbin/delayu-backup
fi

step "Зависимости"
if [[ -n "${WHEELHOUSE}" ]]; then
  as_app ".venv/bin/pip install -q --no-index --find-links '${WHEELHOUSE}' -r requirements.txt -c deploy/astra/constraints.txt"
else
  as_app ".venv/bin/pip install -q -r requirements.txt -c deploy/astra/constraints.txt"
fi

step "Миграции"
as_app ".venv/bin/python manage.py migrate --noinput"

step "Служебные таблицы платформы (создаются до запуска, чтобы первые параллельные запросы не создавали их наперегонки)"
as_app ".venv/bin/python manage.py shell -c 'from delayu import module_hints; from delayu.services import cabinet_fields, uzhv_documents; cabinet_fields.ensure_cabinet_field_storage(); module_hints.ensure_module_hint_table(); uzhv_documents.ensure_print_template_columns()'"

step "Роли и справочники контура «АИС Имущество» (без демонстрационных данных)"
as_app ".venv/bin/python manage.py seed_property --no-users --no-demo-data"

step "Статика"
as_app ".venv/bin/python manage.py collectstatic --noinput -v 0"

step "Проверка конфигурации"
as_app ".venv/bin/python manage.py check --deploy --fail-level ERROR"

if [[ "${UPDATE_SKIP_RESTART:-0}" != "1" ]]; then
  step "Перезапуск"
  systemctl restart delayu
  for _ in $(seq 1 30); do
    if curl -sf -o /dev/null http://127.0.0.1:8000/auth/login/; then
      echo "    приложение отвечает"
      exit 0
    fi
    sleep 2
  done
  echo "Приложение не ответило за 60 с: journalctl -u delayu -n 100" >&2
  exit 1
fi
