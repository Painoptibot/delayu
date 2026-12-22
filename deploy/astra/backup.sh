#!/usr/bin/env bash
# Резервная копия «АИС Имущество»: БД (pg_dump, формат custom) и файлы (media) с контрольными суммами.
# Хранение: ежедневные — KEEP_DAILY дней, копии 1-го числа — KEEP_MONTHLY месяцев.
# Копирование на внешний носитель или СХД: OFFSITE_DIR (смонтированный каталог) — копируется последний набор.
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/delayu}"
APP_USER="${APP_USER:-delayu}"
BACKUP_ROOT="${BACKUP_ROOT:-/var/backups/delayu}"
KEEP_DAILY="${KEEP_DAILY:-14}"
KEEP_MONTHLY="${KEEP_MONTHLY:-12}"
OFFSITE_DIR="${OFFSITE_DIR:-}"
TAG="${BACKUP_TAG:-daily}"

eval "$(grep -E '^POSTGRES_[A-Z]+=' "${APP_DIR}/.env" | sed 's/^/export /')"

STAMP="$(date +%Y%m%d-%H%M%S)"
KIND="daily"
[[ "$(date +%d)" == "01" ]] && KIND="monthly"
[[ "${TAG}" != "daily" ]] && KIND="${TAG}"
DEST="${BACKUP_ROOT}/${KIND}/${STAMP}"
mkdir -p "${DEST}"
chmod 700 "${BACKUP_ROOT}" "${DEST}"

echo "$(date '+%F %T') копия ${DEST}"
PGPASSWORD="${POSTGRES_PASSWORD}" pg_dump -h "${POSTGRES_HOST:-127.0.0.1}" -p "${POSTGRES_PORT:-5432}" \
  -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" -Fc -Z 6 -f "${DEST}/db.dump"
tar -C "${APP_DIR}" -czf "${DEST}/media.tar.gz" media
cp "${APP_DIR}/.env" "${DEST}/env" && chmod 600 "${DEST}/env"
(cd "${DEST}" && sha256sum db.dump media.tar.gz env > SHA256SUMS)

# проверка читаемости дампа
pg_restore -l "${DEST}/db.dump" > /dev/null

if [[ -n "${OFFSITE_DIR}" ]]; then
  mkdir -p "${OFFSITE_DIR}/${KIND}"
  cp -a "${DEST}" "${OFFSITE_DIR}/${KIND}/"
fi

find "${BACKUP_ROOT}/daily" -mindepth 1 -maxdepth 1 -type d -mtime "+${KEEP_DAILY}" -exec rm -rf {} + 2>/dev/null || true
find "${BACKUP_ROOT}/monthly" -mindepth 1 -maxdepth 1 -type d -mtime "+$((KEEP_MONTHLY * 31))" -exec rm -rf {} + 2>/dev/null || true
find "${BACKUP_ROOT}/pre-update" -mindepth 1 -maxdepth 1 -type d -mtime +90 -exec rm -rf {} + 2>/dev/null || true

# владелец — пользователь приложения: property_health проверяет свежесть копии
chown -R "${APP_USER}:${APP_USER}" "${BACKUP_ROOT}"
du -sh "${DEST}" | awk '{print "    размер " $1}'
