"""Connector: gọi API theo chu kỳ, đưa dữ liệu lấy được qua đúng luồng ETL như file tải lên."""
import logging
import re
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

from . import load, pipeline
from .detect import detect
from .transform import VN_TZ

log = logging.getLogger("etl")
MAX_BYTES = 20 * 1024 * 1024
EXTENSIONS = {"Excel": ".xlsx", "CSV": ".csv", "TXT": ".txt", "JSON": ".json", "XML": ".xml"}
# Tạo sẵn ở lần chạy đầu, đang tắt. {since} là thời điểm lấy dữ liệu lần trước.
DEFAULTS = [
    ("Affiliate (giả lập)", "http://mock-api:9000/affiliate/orders?since={since}", "affiliate_orders", "JSON"),
    ("Shopee (giả lập)", "http://mock-api:9000/shopee/orders?since={since}", "shopee_orders", "CSV"),
    ("Máy POS (giả lập)", "http://mock-api:9000/pos/log?since={since}", "pos_log", "TXT"),
]


def add_defaults(cur):
    """Thêm các API giả lập còn thiếu, giữ nguyên những kết nối đang có."""
    cur.execute("SELECT url FROM etl_connectors")
    existing = {url for url, in cur.fetchall()}
    for name, url, key, fmt in DEFAULTS:
        if url not in existing:
            cur.execute("INSERT INTO etl_connectors (name, url, source_key, data_format) VALUES (%s, %s, %s, %s)", (name, url, key, fmt))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):  # tránh gửi nhầm API key sang máy chủ khác
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def fetch(url, api_key, since):
    since = datetime.fromtimestamp(since, VN_TZ).isoformat() if since else ""
    request = urllib.request.Request(url.replace("{since}", urllib.parse.quote(since)), headers={"User-Agent": "etl-connector"})
    if api_key:
        request.add_header("Authorization", f"Bearer {api_key}")
    try:
        with _opener.open(request, timeout=10) as response:
            body = response.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as e:
        raise ValueError(f"API trả về lỗi {e.code}") from None
    except OSError as e:
        raise ValueError(f"Không gọi được API: {getattr(e, 'reason', e)}") from None
    if len(body) > MAX_BYTES:
        raise ValueError("API trả về quá 20 MB")
    return body


def run_connector(conn, connector, on_result):
    """Lấy dữ liệu một lần. Chỉ dời mốc since khi nạp thành công, nên lỗi giữa chừng không mất đơn."""
    started, message, ok = int(time.time()), "Chưa có dữ liệu mới", False
    key, fmt = connector["source_key"], connector["data_format"]
    try:
        body = fetch(connector["url"], connector["api_key"], connector["since_ts"])
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "api"
            folder.mkdir()
            path = folder / "data"
            path.write_bytes(body)
            if body.strip():
                key, fmt = detect(path)
                if pipeline.SOURCES[key].read(path):
                    slug = re.sub(r"\W+", "_", connector["name"]).strip("_")
                    path = path.rename(folder / (slug + EXTENSIONS[fmt]))
                    outcome = pipeline.process_file(conn, path, Path(tmp), pipeline.new_batch_id(), key)
                    if outcome.error:
                        raise ValueError(outcome.error)
                    on_result(connector["name"], key, fmt, outcome)
                    message = f"{len(outcome.raw)} dòng, thêm {outcome.inserted}"
        ok = True
    except Exception as e:
        conn.rollback()
        message = str(e)[:250]
        log.warning("Connector %s: %s", connector["name"], message)
    with conn.cursor() as cur:
        cur.execute("UPDATE etl_connectors SET last_run_ts = %s, since_ts = IF(%s, %s, since_ts), last_ok = %s, last_message = %s, source_key = %s, data_format = %s WHERE connector_id = %s",
                    (started, ok, started, ok, message, key, fmt, connector["connector_id"]))
    conn.commit()


def due_connectors(conn):
    with conn.cursor(load.DictCursor) as cur:
        cur.execute("SELECT * FROM etl_connectors WHERE enabled AND (last_run_ts IS NULL OR last_run_ts + interval_seconds <= %s) ORDER BY connector_id",
                    (int(time.time()),))
        rows = cur.fetchall()
    conn.commit()
    return rows


def start(on_result):
    def loop():
        while True:
            try:
                conn = load.connect(wait_seconds=5)
                try:
                    for connector in due_connectors(conn):
                        run_connector(conn, connector, on_result)
                finally:
                    conn.close()
            except Exception as e:
                log.warning("Connector tạm dừng: %s", e)
                time.sleep(5)
            time.sleep(1)
    threading.Thread(target=loop, daemon=True, name="connectors").start()
