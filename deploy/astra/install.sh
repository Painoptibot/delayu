#!/usr/bin/env bash
# Первичная установка «ДелаЮ» с контуром «АИС Имущество» на Astra Linux Special Edition (запуск от root).
#   APP_DIR=/opt/delayu DOMAIN=ais.dmsgz.local bash deploy/astra/install.sh
#
# Поддерживается Astra Linux SE 1.8 (Python 3.11, PostgreSQL 15 из репозитория Astra).
# На 1.7 нужен Python >= 3.10 (PYTHON_BIN=/opt/python3.11/bin/python3.11) и PostgreSQL >= 14
# (Postgres Pro Certified или репозиторий Astra 1.7 extended) — скрипт проверит версии и остановится.
# Без интернета: заранее соберите колёса (pip download -r requirements.txt -d wheelhouse) и передайте
# WHEELHOUSE=/путь/к/wheelhouse.
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/delayu}"
APP_USER="${APP_USER:-delayu}"
DB_NAME="${DB_NAME:-delayu}"
DB_USER="${DB_USER:-delayu}"
PYTHON_BIN="${PYTHON_BIN:-python3}"
WHEELHOUSE="${WHEELHOUSE:-}"
DOMAIN="${DOMAIN:-}"
SETUP_FIREWALL="${SETUP_FIREWALL:-0}"
SRC_DIR="$(cd "$(dirname "$0")/../.." && pwd)"

die() { echo "Ошибка: $*" >&2; exit 1; }
step() { echo "==> $*"; }

[[ $EUID -eq 0 ]] || die "запустите от root"
[[ -f "${SRC_DIR}/manage.py" ]] || die "не найден manage.py в ${SRC_DIR}"

step "Операционная система"
if [[ -f /etc/astra_version ]]; then
  echo "    Astra Linux $(cat /etc/astra_version)"
else
  echo "    /etc/astra_version не найден — установка продолжится как на Debian-совместимой ОС"
fi

step "Пакеты ОС"
if [[ "${SKIP_APT:-0}" != "1" ]]; then
  apt-get update -q
  apt-get install -y -q python3-venv python3-dev build-essential libpq-dev postgresql postgresql-contrib \
    nginx cron gzip curl ca-certificates sudo
fi

step "Python"
"${PYTHON_BIN}" -c 'import sys; assert sys.version_info >= (3, 10), sys.version' \
  || die "нужен Python >= 3.10, укажите PYTHON_BIN"
"${PYTHON_BIN}" --version

step "PostgreSQL"
PG_MAJOR="$(sudo -u postgres psql -tAc 'show server_version_num' | cut -c1-2)"
[[ "${PG_MAJOR}" -ge 14 ]] || die "нужен PostgreSQL >= 14, установлен ${PG_MAJOR}"
echo "    PostgreSQL ${PG_MAJOR}"
if command -v astra-mac-control >/dev/null && astra-mac-control is-enabled 2>/dev/null | grep -q 'ВКЛЮЧЕН\|enabled'; then
  echo "    Включено мандатное управление доступом: учётной записи СУБД назначается уровень 0:0"
  pdpl-user -l 0:0 "${APP_USER}" 2>/dev/null || true
fi

step "Пользователь ${APP_USER} и каталоги"
id "${APP_USER}" >/dev/null 2>&1 || useradd --system --create-home --home-dir "/home/${APP_USER}" --shell /bin/bash "${APP_USER}"
mkdir -p "${APP_DIR}" "${APP_DIR}/media" "${APP_DIR}/logs" /var/backups/delayu
if [[ "${SRC_DIR}" != "${APP_DIR}" ]]; then
  cp -a "${SRC_DIR}/." "${APP_DIR}/"
fi
chown -R "${APP_USER}:${APP_USER}" "${APP_DIR}" /var/backups/delayu
chmod 750 "${APP_DIR}"
chmod 700 /var/backups/delayu
# nginx читает только статику; .env (600) и media ему не выдаются
usermod -a -G "${APP_USER}" www-data

step "База данных ${DB_NAME}"
CRED_FILE="/root/delayu-db-credentials.txt"
if ! sudo -u postgres psql -tAc "select 1 from pg_roles where rolname='${DB_USER}'" | grep -q 1; then
  DB_PASSWORD="$(head -c 32 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 32)"
  sudo -u postgres psql -v ON_ERROR_STOP=1 -c "create role ${DB_USER} login password '${DB_PASSWORD}'"
  printf 'POSTGRES_USER=%s\nPOSTGRES_PASSWORD=%s\n' "${DB_USER}" "${DB_PASSWORD}" > "${CRED_FILE}"
  chmod 600 "${CRED_FILE}"
fi
if ! sudo -u postgres psql -tAc "select 1 from pg_database where datname='${DB_NAME}'" | grep -q 1; then
  sudo -u postgres createdb -O "${DB_USER}" -E UTF8 --locale=ru_RU.UTF-8 -T template0 "${DB_NAME}" \
    || sudo -u postgres createdb -O "${DB_USER}" -E UTF8 -T template0 "${DB_NAME}"
fi
sudo -u postgres psql -d "${DB_NAME}" -c "create extension if not exists pg_trgm" >/dev/null

step "Настройки приложения"
if [[ ! -f "${APP_DIR}/.env" ]]; then
  cp "${APP_DIR}/deploy/astra/env.astra.example" "${APP_DIR}/.env"
  SECRET="$("${PYTHON_BIN}" -c 'import secrets; print(secrets.token_urlsafe(48))')"
  sed -i "s|^SECRET_KEY=.*|SECRET_KEY=${SECRET}|; s|^POSTGRES_DB=.*|POSTGRES_DB=${DB_NAME}|" "${APP_DIR}/.env"
  if [[ -f "${CRED_FILE}" ]]; then
    sed -i '/^POSTGRES_USER=/d; /^POSTGRES_PASSWORD=/d' "${APP_DIR}/.env"
    cat "${CRED_FILE}" >> "${APP_DIR}/.env"
  fi
  if [[ -n "${DOMAIN}" ]]; then
    sed -i "s|__DOMAIN__|${DOMAIN}|g" "${APP_DIR}/.env"
  fi
  chown "${APP_USER}:${APP_USER}" "${APP_DIR}/.env"
  chmod 600 "${APP_DIR}/.env"
fi

step "Виртуальное окружение"
sudo -u "${APP_USER}" "${PYTHON_BIN}" -m venv "${APP_DIR}/.venv"
if [[ -n "${WHEELHOUSE}" ]]; then
  sudo -u "${APP_USER}" "${APP_DIR}/.venv/bin/pip" install -q --no-index --find-links "${WHEELHOUSE}" -r "${APP_DIR}/requirements.txt" -c "${APP_DIR}/deploy/astra/constraints.txt"
else
  sudo -u "${APP_USER}" "${APP_DIR}/.venv/bin/pip" install -q --upgrade pip
  sudo -u "${APP_USER}" "${APP_DIR}/.venv/bin/pip" install -q -r "${APP_DIR}/requirements.txt" -c "${APP_DIR}/deploy/astra/constraints.txt"
fi

step "Схема БД, роли контура, статика"
UPDATE_SKIP_BACKUP=1 UPDATE_SKIP_RESTART=1 APP_DIR="${APP_DIR}" APP_USER="${APP_USER}" bash "${APP_DIR}/deploy/astra/update.sh"

step "Служба приложения"
sed "s|/opt/delayu|${APP_DIR}|g; s|^User=.*|User=${APP_USER}|; s|^Group=.*|Group=${APP_USER}|" \
  "${APP_DIR}/deploy/astra/delayu.service" > /etc/systemd/system/delayu.service
systemctl daemon-reload
systemctl enable --now delayu

step "Nginx"
if [[ -n "${DOMAIN}" ]]; then
  sed "s|__DOMAIN__|${DOMAIN}|g; s|/opt/delayu|${APP_DIR}|g" "${APP_DIR}/deploy/astra/nginx-delayu.conf" \
    > /etc/nginx/sites-available/delayu
  ln -sf /etc/nginx/sites-available/delayu /etc/nginx/sites-enabled/delayu
  rm -f /etc/nginx/sites-enabled/default
  if [[ -f "/etc/ssl/delayu/${DOMAIN}.crt" ]]; then
    nginx -t && systemctl reload nginx
  else
    echo "    Положите сертификат и ключ в /etc/ssl/delayu/${DOMAIN}.crt и .key, затем: nginx -t && systemctl reload nginx"
  fi
else
  echo "    DOMAIN не задан — конфигурация nginx не установлена"
fi

step "Регламентные задания и резервное копирование"
sed "s|/opt/delayu|${APP_DIR}|g; s| delayu | ${APP_USER} |g" "${APP_DIR}/deploy/astra/cron.d-delayu" > /etc/cron.d/delayu
chmod 644 /etc/cron.d/delayu
install -m 750 -o root -g root "${APP_DIR}/deploy/astra/backup.sh" /usr/local/sbin/delayu-backup
install -m 750 -o root -g root "${APP_DIR}/deploy/astra/restore.sh" /usr/local/sbin/delayu-restore

if [[ "${SETUP_FIREWALL}" == "1" ]] && command -v ufw >/dev/null; then
  step "Межсетевой экран"
  ufw allow OpenSSH && ufw allow 443/tcp && ufw allow 80/tcp && ufw --force enable
fi

step "Проверка"
sleep 3
curl -sf -o /dev/null -w "    приложение: HTTP %{http_code}\n" http://127.0.0.1:8000/auth/login/ || echo "    приложение не отвечает: journalctl -u delayu"
sudo -u "${APP_USER}" bash -c "cd '${APP_DIR}' && .venv/bin/python manage.py check --deploy" || true

cat <<EOF

Установка завершена. Далее:
  1. Проверьте ${APP_DIR}/.env (ALLOWED_HOSTS, CSRF_TRUSTED_ORIGINS, SMTP).
  2. Администратор: sudo -u ${APP_USER} ${APP_DIR}/.venv/bin/python ${APP_DIR}/manage.py createsuperuser
  3. Адресный реестр: sudo -u ${APP_USER} ${APP_DIR}/.venv/bin/python ${APP_DIR}/manage.py property_gar_import <архив ГАР 23 региона>
  4. Перенос из SAUMI — по инструкции администратора (docs/property/rukovodstvo-administratora.md).
EOF
