#!/usr/bin/env bash
# Cài CRM lên máy chủ Ubuntu 24.04 (Oracle Cloud Always Free). Chạy một lần bằng tài khoản ubuntu:
#   bash setup.sh crm.1-2-3-4.sslip.io
# Trước đó chép file .env (biến môi trường: KiotViet, DATABASE_URL, ADMIN_PASSWORD…) vào /tmp/crm.env.
# Kết quả: CRM chạy ở /opt/crm bằng người dùng hệ thống "crm" (dịch vụ systemd "crm"), Caddy lo HTTPS (Let's Encrypt).
set -euo pipefail
DOMAIN="${1:?Thiếu tên miền, vd crm.1-2-3-4.sslip.io}"
APP=/opt/crm
REPO=https://github.com/TruongMinh2206/CRMKiot.git

echo "== Gói hệ thống"
sudo apt-get update -y
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y python3 python3-venv python3-pip git sqlite3 caddy netfilter-persistent

echo "== Tường lửa trong máy (ảnh Ubuntu của Oracle chặn mọi cổng trừ 22)"
for p in 443 80; do
  if ! sudo iptables -C INPUT -p tcp --dport "$p" -m state --state NEW -j ACCEPT 2>/dev/null; then
    n=$(sudo iptables -L INPUT --line-numbers | awk '/REJECT/{print $1; exit}')
    if [ -n "$n" ]; then sudo iptables -I INPUT "$n" -p tcp --dport "$p" -m state --state NEW -j ACCEPT
    else sudo iptables -A INPUT -p tcp --dport "$p" -m state --state NEW -j ACCEPT; fi
  fi
done
sudo netfilter-persistent save

echo "== Mã nguồn"
id crm >/dev/null 2>&1 || sudo useradd --system --create-home --home-dir /home/crm --shell /usr/sbin/nologin crm
if [ ! -d "$APP/.git" ]; then sudo git clone "$REPO" "$APP"; fi
sudo chown -R crm:crm "$APP"
sudo -u crm git -C "$APP" pull --ff-only
sudo -u crm python3 -m venv "$APP/.venv"
sudo -u crm "$APP/.venv/bin/pip" install -q --upgrade pip
sudo -u crm "$APP/.venv/bin/pip" install -q -r "$APP/requirements.txt"

echo "== Biến môi trường"
if [ -f /tmp/crm.env ]; then sudo install -o crm -g crm -m 600 /tmp/crm.env "$APP/.env"; rm -f /tmp/crm.env; fi
[ -f "$APP/.env" ] || { echo "Chưa có $APP/.env — chép file .env vào /tmp/crm.env rồi chạy lại"; exit 1; }
sudo -u crm mkdir -p "$APP/data"

echo "== Dịch vụ CRM"
sudo install -m 644 "$APP/deploy/crm.service" /etc/systemd/system/crm.service
sudo systemctl daemon-reload
sudo systemctl enable --now crm

echo "== HTTPS (Caddy)"
sed "s/{DOMAIN}/$DOMAIN/" "$APP/deploy/Caddyfile" | sudo tee /etc/caddy/Caddyfile >/dev/null
sudo systemctl reload caddy || sudo systemctl restart caddy

echo "== Xong. Kiểm tra:"
sleep 5
curl -s -o /dev/null -w "CRM nội bộ: %{http_code}\n" http://127.0.0.1:8000/health || true
echo "Mở https://$DOMAIN (lần đầu Caddy cần ~30 giây để lấy chứng chỉ HTTPS; CRM cần vài phút để nạp lại dữ liệu từ bản sao lưu)."
