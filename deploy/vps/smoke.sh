#!/bin/bash
set -euo pipefail
name="lb-smoke-$$"
trap 'docker rm -f "$name" >/dev/null 2>&1 || true' EXIT
docker run -d --name "$name" --network none --user 10001:10001 --read-only \
  --tmpfs /tmp:mode=1777,size=128m --tmpfs /app/data:uid=10001,gid=10001,size=256m \
  --cap-drop ALL --security-opt no-new-privileges --memory 1g --pids-limit 128 \
  -e CRM_ENV=test -e DATABASE_URL= -e DB_PATH=/app/data/crm.db \
  -e SECRET_KEY="$(openssl rand -hex 32)" -e ADMIN_PASSWORD="$(openssl rand -hex 24)" "$1"
for i in {1..45}; do
  if docker exec "$name" python -c '
import json, urllib.request as u
h=json.load(u.urlopen("http://127.0.0.1:8000/health",timeout=3))
assert h["ok"] is True and h["test"] is True
assert u.urlopen("http://127.0.0.1:8000/",timeout=3).status == 200
' 2>/dev/null; then echo "Isolated CRM smoke OK"; exit 0; fi
  test "$(docker inspect -f '{{.State.Running}}' "$name")" = true || break
  sleep 2
done
docker logs --tail 20 "$name"
exit 1
