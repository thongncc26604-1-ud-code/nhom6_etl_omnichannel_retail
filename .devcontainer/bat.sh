#!/usr/bin/env bash
# Bật toàn bộ hệ thống. Tắt tạm: docker compose stop
set -euo pipefail
cd "$(dirname "$0")/.."

for _ in $(seq 60); do docker info >/dev/null 2>&1 && break; sleep 1; done
docker info >/dev/null 2>&1 || { echo "Docker chưa chạy, thử lại: bash .devcontainer/bat.sh"; exit 1; }

docker compose up -d --build
echo "Đã bật. Mở tab PORTS: 8000 trang ETL, 3000 Metabase, 8080 Adminer."
echo "Tài khoản Metabase: xem METABASE_EMAIL và METABASE_PASSWORD trong .env"
