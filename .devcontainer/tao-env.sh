#!/usr/bin/env bash
# Tạo .env với mật khẩu ngẫu nhiên. Đã có .env thì giữ nguyên.
set -euo pipefail
cd "$(dirname "$0")/.."
[ -f .env ] && { echo ".env đã có, giữ nguyên."; exit 0; }

random() { od -An -N12 -tx1 /dev/urandom | tr -d ' \n'; }
umask 077
sed -e "s/^MYSQL_PASSWORD=.*/MYSQL_PASSWORD=$(random)/" \
    -e "s/^MYSQL_ROOT_PASSWORD=.*/MYSQL_ROOT_PASSWORD=$(random)/" \
    -e "s/^METABASE_PASSWORD=.*/METABASE_PASSWORD=Mb1$(random)/" .env.example > .env
echo "Đã tạo .env với mật khẩu ngẫu nhiên."
