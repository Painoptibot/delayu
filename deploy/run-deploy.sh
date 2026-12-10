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
echo "==> firewall before"
ufw status verbose 2>/dev/null || true
iptables -S INPUT 2>/dev/null | head -40 || true
if command -v fail2ban-client >/dev/null 2>&1; then
  fail2ban-client status 2>/dev/null || true
  fail2ban-client banned 2>/dev/null || true
  fail2ban-client unban --all 2>/dev/null || true
fi
echo "==> open 80 and 443"
iptables -C INPUT -p tcp --dport 80 -j ACCEPT 2>/dev/null || iptables -I INPUT 1 -p tcp --dport 80 -j ACCEPT || true
iptables -C INPUT -p tcp --dport 443 -j ACCEPT 2>/dev/null || iptables -I INPUT 1 -p tcp --dport 443 -j ACCEPT || true
if command -v ufw >/dev/null 2>&1; then
  ufw allow 80/tcp || true
  ufw allow 443/tcp || true
  ufw allow OpenSSH || true
fi
echo "==> firewall after"
ufw status 2>/dev/null || true
iptables -S INPUT 2>/dev/null | head -20 || true
systemctl restart nginx
systemctl is-active nginx
echo "==> listeners"
ss -lnt | awk 'NR==1 || /:80 |:443 /' || true
echo "==> tiles"
find "${APP_DIR}/media/mnp_store/tiles" -name '*.png' 2>/dev/null | wc -l
echo "==> local https"
curl -skI --max-time 10 -H 'Host: delau.tech' https://127.0.0.1/auth/login/ | head -n 1 || true
echo "==> public https from server"
curl -skI --max-time 15 https://delau.tech/auth/login/ | head -n 1 || true
