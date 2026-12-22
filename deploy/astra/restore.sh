#!/usr/bin/env bash
# Восстановление из копии backup.sh (root):  delayu-restore /var/backups/delayu/daily/20261112-023000
# Проверяет контрольные суммы, останавливает приложение, пересоздаёт БД, возвращает файлы, запускает.
# RESTORE_DB=имя — восстановить в другую базу для проверки копии, не трогая рабочую.
set -euo pipefail

SRC="${1:?укажите каталог копии}"
APP_DIR="${APP_DIR:-/opt/delayu}"
APP_USER="${APP_USER:-delayu}"

eval "$(grep -E '^POSTGRES_[A-Z]+=' "${APP_DIR}/.env" | sed 's/^/export /')"
TARGET_DB="${RESTORE_DB:-${POSTGRES_DB}}"

echo "==> Контрольные суммы"
(cd "${SRC}" && sha256sum -c SHA256SUMS)

if [[ "${TARGET_DB}" == "${POSTGRES_DB}" ]]; then
  read -r -p "Рабочая база ${TARGET_DB} будет заменена копией ${SRC}. Продолжить? [yes/N] " answer
  [[ "${answer}" == "yes" ]] || exit 1
  systemctl stop delayu
fi

echo "==> База ${TARGET_DB}"
sudo -u postgres dropdb --if-exists "${TARGET_DB}"
sudo -u postgres createdb -O "${POSTGRES_USER}" -E UTF8 -T template0 "${TARGET_DB}"
PGPASSWORD="${POSTGRES_PASSWORD}" pg_restore -h "${POSTGRES_HOST:-127.0.0.1}" -p "${POSTGRES_PORT:-5432}" \
  -U "${POSTGRES_USER}" -d "${TARGET_DB}" --no-owner -j 4 "${SRC}/db.dump"

if [[ "${TARGET_DB}" == "${POSTGRES_DB}" ]]; then
  echo "==> Файлы"
  mv "${APP_DIR}/media" "${APP_DIR}/media.before-restore.$(date +%Y%m%d%H%M%S)"
  tar -C "${APP_DIR}" -xzf "${SRC}/media.tar.gz"
  chown -R "${APP_USER}:${APP_USER}" "${APP_DIR}/media"
  systemctl start delayu
  echo "Восстановлено. Прежние файлы сохранены рядом с ${APP_DIR}/media — удалите после проверки."
else
  echo "Копия развёрнута в ${TARGET_DB}; рабочая база не изменялась."
fi
