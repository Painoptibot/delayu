#!/usr/bin/env bash
# Деплой prod (git pull + migrate + restart). Запуск от root:
#   sudo bash /opt/delayu/deploy/run-deploy.sh
set -euo pipefail

APP_DIR="/opt/delayu"
cd "${APP_DIR}"

sudo -u delayu git config --global --add safe.directory "${APP_DIR}"
sudo -u delayu git fetch origin main
sudo -u delayu git checkout -B main origin/main
bash "${APP_DIR}/deploy/deploy-app.sh"
sudo -u delayu bash -c "cd '${APP_DIR}' && .venv/bin/python manage.py link_superusers"
systemctl is-active delayu
if ! systemctl is-active --quiet nginx; then
  echo "==> nginx не активен, запускаем"
  systemctl restart nginx
fi
systemctl is-active nginx
echo "==> listeners"
ss -lnt | awk 'NR==1 || /:80 |:443 /' || true
echo "==> tiles"
find "${APP_DIR}/media/mnp_store/tiles" -name '*.png' 2>/dev/null | wc -l
echo "==> local https"
curl -skI --max-time 10 -H 'Host: delau.tech' https://127.0.0.1/auth/login/ | head -n 1 || true
