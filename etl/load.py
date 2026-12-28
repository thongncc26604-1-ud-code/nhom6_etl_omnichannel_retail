"""LOAD: tạo bảng, upsert vào MySQL và ghi nhật ký."""
import os
import re
import time
from calendar import monthrange
from datetime import date
from pathlib import Path

import pymysql
from pymysql.cursors import DictCursor

from .transform import Product

SQL_DIR = Path(__file__).resolve().parent.parent / "sql"
CHANNELS = [
    ("TikTok Shop", "Online", "Excel"), ("Shopee", "Online", "CSV"), ("Cua hang", "Offline", "TXT"),
    ("Affiliate", "Online", "JSON"), ("B2B", "Wholesale", "XML"),
]
CHUNK = 500


def connect(wait_seconds=60):
    deadline = time.monotonic() + wait_seconds
    while True:
        try:
            return pymysql.connect(
                host=os.environ.get("MYSQL_HOST", "127.0.0.1"), port=int(os.environ.get("MYSQL_PORT", "3306")),
                user=os.environ["MYSQL_USER"], password=os.environ["MYSQL_PASSWORD"],
                database=os.environ["MYSQL_DATABASE"], charset="utf8mb4", init_command="SET time_zone = '+07:00'")
        except pymysql.err.OperationalError as e:
            # 2003: MySQL chưa mở cổng. Lỗi khác (sai mật khẩu...) thì báo ngay.
            if e.args[0] != 2003 or time.monotonic() > deadline:
                raise
            time.sleep(2)


def lock(conn):
    """Web, connector và watcher có thể nạp cùng lúc: cho từng file xếp hàng để không tranh nhau khóa bảng."""
    with conn.cursor() as cur:
        cur.execute("SELECT GET_LOCK('etl_load', 60)")
        if cur.fetchone()[0] != 1:
            raise TimeoutError("đang có file khác được nạp, thử lại sau")
    conn.commit()  # bắt đầu transaction mới để thấy dữ liệu lần nạp trước


def unlock(conn):
    with conn.cursor() as cur:
        cur.execute("SELECT RELEASE_LOCK('etl_load')")
    conn.commit()


def count(cur, table):
    cur.execute(f"SELECT COUNT(*) FROM {table}")
    return cur.fetchone()[0]


def init_schema(conn):
    """Chạy lại nhiều lần không sao: CREATE TABLE IF NOT EXISTS, CREATE OR REPLACE VIEW."""
    from .connectors import DEFAULTS, add_defaults
    with conn.cursor() as cur:
        first_time = not cur.execute("SHOW TABLES LIKE 'etl_connectors'")
        for file in sorted(SQL_DIR.glob("*.sql")):
            for statement in re.split(r";[ \t]*$", file.read_text(encoding="utf-8"), flags=re.M):
                if statement.strip():
                    cur.execute(statement)
        upsert(cur, "dim_channel", [dict(zip(("channel", "channel_type", "source_format"), c)) for c in CHANNELS])
        # Kho tạo từ bản cũ chưa có hai cột này
        if not cur.execute("SHOW COLUMNS FROM etl_connectors LIKE 'data_format'"):
            cur.execute("ALTER TABLE etl_connectors ADD COLUMN source_key VARCHAR(30) NULL COMMENT 'Nguồn nhận ra từ dữ liệu API trả về, ví dụ shopee_orders' AFTER api_key, "
                        "ADD COLUMN data_format VARCHAR(10) NULL COMMENT 'Định dạng API trả về: JSON, CSV, TXT, XML, Excel' AFTER source_key")
            for _, url, key, fmt in DEFAULTS:
                cur.execute("UPDATE etl_connectors SET source_key = %s, data_format = %s WHERE url = %s", (key, fmt, url))
        if first_time:
            add_defaults(cur)
        # Kho tạo từ bản cũ chỉ có những ngày có dữ liệu, bổ sung cho đủ tháng
        cur.execute("SELECT month_key FROM dim_date UNION SELECT month_key FROM fact_fixed_cost")
        ensure_months(cur, {month for month, in cur.fetchall()})
    conn.commit()


def clear_data(conn):
    """Đưa warehouse về trạng thái chưa có dữ liệu bán hàng; giữ dim_product và dim_channel."""
    with conn.cursor() as cur:
        for table in ("fact_orders", "fact_cogs", "fact_ads", "fact_fixed_cost", "fact_competitor_price", "dim_date", "etl_errors", "etl_runs"):
            cur.execute(f"DELETE FROM {table}")
    conn.commit()


def upsert(cur, table, rows, guard=None):
    """INSERT ... ON DUPLICATE KEY UPDATE: khóa đã có thì ghi đè, chưa có thì thêm.

    guard: điều kiện SQL; dòng nào thỏa thì giữ nguyên bản đang có trong bảng.
    """
    if not rows:
        return
    columns = list(rows[0])
    updates = ", ".join(f"{c} = IF({guard}, {table}.{c}, new.{c})" if guard else f"{c} = new.{c}" for c in columns)
    placeholder = f"({', '.join(['%s'] * len(columns))})"
    for i in range(0, len(rows), CHUNK):
        chunk = rows[i:i + CHUNK]
        cur.execute(
            f"INSERT INTO {table} ({', '.join(columns)}) VALUES {', '.join([placeholder] * len(chunk))} "
            f"AS new ON DUPLICATE KEY UPDATE {updates}",
            [row[c] for row in chunk for c in columns])


def load_orders(cur, rows):
    # Đơn đã có kết quả thì không cho trạng thái "đang giao" của file cũ ghi đè.
    # MySQL gán từ trái sang phải nên cột status phải đứng cuối, nếu không guard sẽ đọc giá trị đã đổi.
    rows = [{**{k: v for k, v in r.items() if k != "status"}, "status": r["status"]} for r in rows]
    ensure_dates(cur, {r["order_datetime"].date() for r in rows})
    upsert(cur, "fact_orders", rows, guard="new.status = 'SHIPPING' AND fact_orders.status <> 'SHIPPING'")


def load_partners(cur, partners):
    """Đối tác mới thì thêm, đã có thì cập nhật. File không ghi tên hay mã số thuế thì giữ giá trị đang có."""
    for p in partners:
        cur.execute(
            "INSERT INTO dim_partner (partner_id, partner_type, partner_name, tax_code) "
            "VALUES (%(partner_id)s, %(partner_type)s, COALESCE(%(partner_name)s, %(partner_id)s), %(tax_code)s) "
            "ON DUPLICATE KEY UPDATE partner_type = %(partner_type)s, "
            "partner_name = COALESCE(%(partner_name)s, partner_name), tax_code = COALESCE(%(tax_code)s, tax_code)", p)


def load_dated(table):
    def load(cur, rows):
        ensure_dates(cur, {r["date_key"] for r in rows})
        upsert(cur, table, rows)
    return load


def load_fixed_cost(cur, rows):
    ensure_months(cur, {r["month_key"] for r in rows})
    upsert(cur, "fact_fixed_cost", rows)


def load_plain(table):
    return lambda cur, rows: upsert(cur, table, rows)


def ensure_dates(cur, dates):
    ensure_months(cur, {f"{d:%Y-%m}" for d in dates})


def ensure_months(cur, months):
    """Lịch luôn đủ ngày của tháng, để chia chi phí cố định theo ngày mà cộng lại vẫn đúng."""
    dates = [date(int(m[:4]), int(m[5:]), day) for m in months for day in range(1, monthrange(int(m[:4]), int(m[5:]))[1] + 1)]
    upsert(cur, "dim_date", [{
        "date_key": d, "day_of_month": d.day, "month_num": d.month, "quarter_num": (d.month - 1) // 3 + 1, "year_num": d.year,
        "month_key": f"{d:%Y-%m}", "iso_weekday": d.isoweekday(), "is_weekend": d.isoweekday() >= 6, "is_mega_sale": d.day == d.month,
    } for d in sorted(dates)])


def get_products(conn):
    with conn.cursor() as cur:
        cur.execute("SELECT sku, list_price, wholesale_price FROM dim_product")
        return {sku: Product(int(price), int(wholesale)) for sku, price, wholesale in cur}


# ---------- Nhật ký ----------

def start_run(conn, batch_id, source_file, file_hash):
    with conn.cursor() as cur:
        cur.execute("INSERT INTO etl_runs (batch_id, source_file, file_hash, status) VALUES (%s, %s, %s, 'RUNNING')",
                    (batch_id, source_file, file_hash))
        run_id = cur.lastrowid
    conn.commit()
    return run_id


def finish_run(cur, run_id, rows_read, result):
    if result.issues:
        cur.executemany(
            "INSERT INTO etl_errors (run_id, error_type, action, record_id, sku, detail) VALUES (%s, %s, %s, %s, %s, %s)",
            [(run_id, i.error_type, i.action, i.record_id and i.record_id[:40], i.sku and i.sku[:40], i.detail[:500]) for i in result.issues])
    cur.execute(
        "UPDATE etl_runs SET status = 'SUCCESS', finished_at = NOW(), rows_read = %s, rows_loaded = %s, "
        "rows_duplicated = %s, rows_fixed = %s, rows_rejected = %s WHERE run_id = %s",
        (rows_read, len(result.rows), result.count("DEDUPLICATED"), result.count("FIXED"), result.count("REJECTED"), run_id))


def fail_run(conn, run_id, message):
    with conn.cursor() as cur:
        cur.execute("UPDATE etl_runs SET status = 'FAILED', finished_at = NOW(), message = %s WHERE run_id = %s", (message[:5000], run_id))
    conn.commit()


def warehouse_since(conn):
    """Thời điểm (giây Unix) kho được tạo hoặc xóa gần nhất, tức là lần nạp đầu tiên còn trong nhật ký."""
    with conn.cursor() as cur:
        cur.execute("SELECT COALESCE(UNIX_TIMESTAMP(MIN(started_at)), 0) FROM etl_runs")
        return float(cur.fetchone()[0])


def is_loaded(conn, file_hash):
    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM etl_runs WHERE file_hash = %s AND status = 'SUCCESS' LIMIT 1", (file_hash,))
        found = cur.fetchone() is not None
    conn.commit()  # kết thúc transaction để lần hỏi sau thấy dữ liệu mới
    return found
