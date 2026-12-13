#!/usr/bin/env bash
# Cập nhật CRM lên bản mới nhất trên GitHub (nhánh main) rồi khởi động lại. Chạy trên máy chủ: bash /opt/crm/deploy/update.sh
set -euo pipefail
APP=/opt/crm
sudo -u crm git -C "$APP" pull --ff-only
sudo -u crm "$APP/.venv/bin/pip" install -q -r "$APP/requirements.txt"
sudo systemctl restart crm
sleep 4
curl -s -o /dev/null -w "CRM: %{http_code}\n" http://127.0.0.1:8000/health
sudo -u crm git -C "$APP" log --oneline -1
