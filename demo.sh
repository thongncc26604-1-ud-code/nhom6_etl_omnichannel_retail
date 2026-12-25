#!/usr/bin/env bash
# Demo xuyên suốt: file nguồn -> ETL -> MySQL -> Metabase
#   ./demo.sh reset      đưa warehouse về trống
#   ./demo.sh 09         thả dữ liệu tháng 9 vào inbox (tương tự 10, 11)
#   ./demo.sh auto       reset rồi tự thả lần lượt 3 tháng, cách nhau 20 giây
set -euo pipefail
cd "$(dirname "$0")"

reset() {
  # Dọn inbox trước để watcher không nạp lại file cũ
  rm -rf inbox/thang_09 inbox/thang_10 inbox/thang_11
  docker compose run --rm etl reset
  echo "Warehouse đã trống, sẵn sàng demo."
}

drop() {
  mkdir -p "inbox/thang_$1"
  cp "data/du_lieu/thang_$1/"* "inbox/thang_$1/"
  echo "Đã thả tháng $1 vào inbox, dashboard sẽ đổi số sau vài giây."
}

case "${1:-}" in
  reset) reset ;;
  09|10|11) drop "$1" ;;
  auto)
    reset
    for month in 09 10 11; do sleep "${DEMO_DELAY:-20}"; drop "$month"; done ;;
  *) sed -n '2,5p' "$0"; exit 1 ;;
esac
