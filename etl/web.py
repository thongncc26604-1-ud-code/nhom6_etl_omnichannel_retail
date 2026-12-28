"""Giao diện web: tải file lên, quản lý connector, xem Extract -> Transform -> Load trên từng dòng."""
import itertools
import logging
import os
import re
import tempfile
from collections import deque
from datetime import datetime
from pathlib import Path

import pymysql
from flask import Flask, jsonify, request

from . import connectors, load, pipeline
from .detect import Unknown, detect

log = logging.getLogger("etl")
MAX_ROWS = 200  # số dòng sạch tối đa gửi về trình duyệt; dòng có lỗi luôn được gửi đủ
LABELS = {
    "tiktok_orders": "TikTok Shop", "shopee_orders": "Shopee", "pos_log": "Cửa hàng", "affiliate_orders": "Affiliate", "b2b_orders": "B2B",
    "nhap_hang": "Nhập hàng", "ads_cost": "Quảng cáo", "fixed_cost": "Chi phí cố định", "san_pham_goc": "Danh mục sản phẩm", "gia_doi_thu": "Giá đối thủ",
}
# Các bảng và view được phép xem trên trang Kho dữ liệu
TABLES = ("fact_orders", "fact_cogs", "fact_ads", "fact_fixed_cost", "fact_competitor_price", "dim_product", "dim_channel", "dim_date",
          "dim_partner", "etl_runs", "etl_errors")
VIEWS = ("v_pnl_channel", "v_pnl_monthly", "v_sales_daily", "v_product_sales", "v_ads_performance", "v_price_comparison", "v_partner_sales", "v_data_quality")
# Hai bảng cùng cột để đối chiếu nhưng không có khóa ngoại, vì giá trị lặp lại ở cả hai phía
SOFT_LINKS = [("fact_competitor_price", "group_code", "dim_product", "group_code"), ("fact_fixed_cost", "month_key", "dim_date", "month_key"),
              ("fact_orders", "partner_id", "dim_partner", "partner_id")]
# Câu hỏi kinh doanh (Bảng 3.1 của báo cáo): chỉ chạy đúng các câu SQL viết sẵn ở đây, không nhận SQL từ trình duyệt.
# Mỗi câu: (câu hỏi, view dùng, cột làm nhãn biểu đồ, cột làm giá trị biểu đồ, SQL)
QUESTIONS = [
    ("Doanh thu từng kênh thay đổi thế nào theo tháng?", "v_pnl_monthly", "Tháng", "Tổng", """
SELECT month_key AS `Tháng`,
       SUM(IF(channel = 'TikTok Shop', revenue, 0)) AS `TikTok Shop`,
       SUM(IF(channel = 'Shopee', revenue, 0))      AS `Shopee`,
       SUM(IF(channel = 'Cua hang', revenue, 0))    AS `Cửa hàng`,
       SUM(IF(channel = 'Affiliate', revenue, 0))   AS `Affiliate`,
       SUM(IF(channel = 'B2B', revenue, 0))         AS `B2B`,
       SUM(revenue)                                 AS `Tổng`
FROM v_pnl_monthly
GROUP BY month_key
ORDER BY month_key"""),
    ("Kênh nào mang lại lợi nhuận gộp cao nhất?", "v_pnl_channel", "Kênh", "Lợi nhuận gộp", """
SELECT channel AS `Kênh`, revenue AS `Doanh thu`, ROUND(gross_profit) AS `Lợi nhuận gộp`,
       ROUND(100 * gross_profit / NULLIF(revenue, 0), 1) AS `Biên gộp (%)`
FROM v_pnl_channel
ORDER BY gross_profit DESC"""),
    ("Sau quảng cáo và chi phí cố định, kênh nào còn lãi?", "v_pnl_channel", "Kênh", "Lãi", """
SELECT channel AS `Kênh`, ROUND(gross_profit) AS `Lợi nhuận gộp`, ads_cost AS `Quảng cáo`,
       fixed_cost AS `Chi phí cố định`, ROUND(net_profit) AS `Lãi`, net_margin_pct AS `Tỷ suất lãi (%)`
FROM v_pnl_channel
ORDER BY net_profit DESC"""),
    ("Mười sản phẩm nào bán chạy nhất?", "v_product_sales", "Sản phẩm", "Số lượng bán", """
SELECT product_name AS `Sản phẩm`, category AS `Danh mục`, qty_sold AS `Số lượng bán`, revenue AS `Doanh thu`
FROM v_product_sales
ORDER BY qty_sold DESC, revenue DESC
LIMIT 10"""),
    ("Mỗi đồng quảng cáo trên từng sàn đi kèm bao nhiêu doanh thu?", "v_ads_performance", "Kênh", "ROAS", """
SELECT channel AS `Kênh`, SUM(revenue) AS `Doanh thu`, SUM(ads_cost) AS `Quảng cáo`,
       ROUND(SUM(revenue) / SUM(ads_cost), 2) AS `ROAS`
FROM v_ads_performance
GROUP BY channel
ORDER BY `ROAS` DESC"""),
    ("KOL và đại lý nào đóng góp nhiều doanh thu?", "v_partner_sales", "Đối tác", "Doanh thu", """
SELECT partner_id AS `Mã`, COALESCE(partner_name, partner_id) AS `Đối tác`, partner_type AS `Loại`,
       SUM(revenue) AS `Doanh thu`, SUM(commission) AS `Hoa hồng`
FROM v_partner_sales
GROUP BY partner_id, partner_name, partner_type
ORDER BY `Doanh thu` DESC
LIMIT 10"""),
    ("Giá niêm yết của shop cao hay thấp hơn đối thủ?", "v_price_comparison", "Nhóm hàng", "Chênh lệch (%)", """
SELECT CONCAT(group_code, ' / ', competitor) AS `Nhóm hàng`, ROUND(shop_median_price) AS `Giá shop`,
       competitor_price AS `Giá đối thủ`, shop_vs_competitor_pct AS `Chênh lệch (%)`
FROM v_price_comparison
ORDER BY shop_vs_competitor_pct DESC
LIMIT 12"""),
    ("Dữ liệu nạp vào có những lỗi gì?", "v_data_quality", "Loại lỗi", "Số lỗi", """
SELECT error_type AS `Loại lỗi`, action AS `Cách xử lý`, COUNT(*) AS `Số lỗi`
FROM v_data_quality
GROUP BY error_type, action
ORDER BY `Số lỗi` DESC"""),
]
ORDER_FILES = "tiktok|shopee|pos_log|affiliate|b2b"
# Lần nạp thành công gần nhất của mỗi file giao dịch, để chạy lại không bị cộng đôi
LAST_RUNS = """SELECT MAX(run_id) FROM etl_runs WHERE status = 'SUCCESS'
               AND source_file NOT LIKE '%san\\_pham\\_goc%' AND source_file NOT LIKE '%gia\\_doi\\_thu%' GROUP BY file_hash"""


class BadInput(Exception):
    pass


def _stats(cur):
    cur.execute("SELECT COALESCE(SUM(revenue), 0), COALESCE(SUM(net_profit), 0), COALESCE(SUM(completed_orders), 0) FROM v_pnl_channel")
    revenue, profit, orders = cur.fetchone()
    cur.execute("SELECT (SELECT COUNT(*) FROM fact_orders), (SELECT COUNT(*) FROM v_data_quality)")
    lines, errors = cur.fetchone()
    return {"revenue": float(revenue), "profit": float(profit), "orders": int(orders), "lines": lines, "errors": errors}


def _rows(cur, sql, args=None):
    cur.execute(sql, args)
    names = [c[0] for c in cur.description]
    return [dict(zip(names, map(_text, row))) for row in cur.fetchall()]


def _trace_rows(result):
    """Gộp dòng thô, dòng sạch và lỗi của từng dòng để hiện cạnh nhau."""
    rows, clean_shown = [], 0
    for number, (raw, row, issues) in enumerate(result.trace, 1):
        if not issues:
            clean_shown += 1
            if clean_shown > MAX_ROWS:
                continue
        status = "ok" if not issues else "fixed" if row is not None else "duplicate" if issues[0].action == "DEDUPLICATED" else "rejected"
        rows.append({"number": number, "status": status, "raw": {k: _text(v) for k, v in raw.items()},
                     "clean": row and {k: _text(v) for k, v in row.items()},
                     "issues": [{"type": i.error_type, "detail": i.detail} for i in issues]})
    return rows


def _text(value):
    return value if value is None or isinstance(value, (int, str)) else str(value)


class Recent:
    """Giữ kết quả các lần chạy gần đây trong bộ nhớ để giao diện xem lại từng dòng."""

    def __init__(self):
        self.items, self.ids = deque(maxlen=24), itertools.count(1)

    def add(self, name, key, fmt, outcome, via):
        result = outcome.result
        item = {"id": next(self.ids), "time": datetime.now().strftime("%H:%M:%S"), "name": name, "via": via, "source": LABELS[key], "format": fmt,
                "table": pipeline.SOURCES[key].table, "read": len(outcome.raw), "clean": len(result.rows),
                "fixed": sum(bool(i) and r is not None for _, r, i in result.trace), "duplicated": result.count("DEDUPLICATED"),
                "rejected": result.count("REJECTED"), "inserted": outcome.inserted}
        self.items.appendleft((item, _trace_rows(result)))
        return item


def create_app(data_dir):
    app = Flask(__name__, static_folder="static", static_url_path="/static")
    recent = Recent()
    app.json.sort_keys = False  # giữ thứ tự cột như trong file
    app.config["MAX_CONTENT_LENGTH"] = 20 * 1024 * 1024

    @app.before_request
    def only_from_this_page():
        # Trang web khác không gửi được header này, nên không thể lén gọi lệnh nạp hay xóa
        if request.method != "GET" and request.headers.get("X-ETL") != "1":
            return jsonify(error="Yêu cầu không hợp lệ"), 403

    @app.errorhandler(BadInput)
    def bad_input(e):
        return jsonify(error=str(e)), 400

    @app.errorhandler(413)
    def too_large(e):
        return jsonify(error="Dữ liệu quá 20 MB"), 413

    @app.errorhandler(pymysql.err.OperationalError)
    def database_down(e):
        log.error("MySQL: %s", e)
        return jsonify(error="Không kết nối được MySQL, thử lại sau ít giây"), 503

    @app.get("/")
    def index():
        return app.send_static_file("index.html")

    def query(work):
        conn = load.connect(wait_seconds=5)
        try:
            with conn.cursor() as cur:
                return jsonify(work(cur))
        finally:
            conn.close()

    @app.get("/api/status")
    def status():
        def work(cur):
            pipeline_totals = _rows(cur, f"""SELECT COUNT(*) AS files, COALESCE(SUM(rows_read), 0) AS rows_read, COALESCE(SUM(rows_loaded), 0) AS clean,
                COALESCE(SUM(rows_fixed), 0) AS fixed, COALESCE(SUM(rows_duplicated), 0) AS duplicated, COALESCE(SUM(rows_rejected), 0) AS rejected
                FROM etl_runs WHERE run_id IN (SELECT * FROM ({LAST_RUNS}) t)""")[0]
            connector_rows = _rows(cur, """SELECT connector_id AS id, name, url, source_key, data_format, interval_seconds, enabled, last_ok, last_message,
                TIME_FORMAT(FROM_UNIXTIME(last_run_ts), '%H:%i:%s') AS last_run FROM etl_connectors ORDER BY connector_id""")
            for c in connector_rows:
                c["source"] = LABELS.get(c["source_key"])
            errors = _rows(cur, "SELECT error_type, COUNT(*) AS total FROM v_data_quality GROUP BY error_type")
            return {
                "dashboard_port": os.environ.get("DASHBOARD_PORT", "3000"), "adminer_port": os.environ.get("ADMINER_PORT", "8080"),
                "missing_defaults": len({url for _, url, *_ in connectors.DEFAULTS} - {c["url"] for c in connector_rows}),
                "recent": [item for item, _ in list(recent.items)],
                "connectors": connector_rows,
                "stats": _stats(cur), "pipeline": {k: int(v) for k, v in pipeline_totals.items()},
                "errors": {e["error_type"]: e["total"] for e in errors},
                "tables": {t: load.count(cur, t) for t in TABLES},
                "runs": _rows(cur, """SELECT run_id, DATE_FORMAT(started_at, '%H:%i:%s') AS time, source_file, status, rows_read, rows_loaded,
                    rows_fixed, rows_duplicated, rows_rejected, message FROM etl_runs ORDER BY run_id DESC LIMIT 40"""),
            }
        return query(work)

    @app.get("/api/runs/<int:run_id>/errors")
    def run_errors(run_id):
        return query(lambda cur: _rows(cur, """SELECT error_type, action, record_id, sku, detail FROM etl_errors
            WHERE run_id = %s ORDER BY error_id LIMIT 300""", (run_id,)))

    @app.get("/api/tables/<name>")
    def table_rows(name):
        if name not in TABLES + VIEWS:
            raise BadInput("Không có bảng này")
        newest = {"fact_orders": "ORDER BY loaded_at DESC", "etl_runs": "ORDER BY run_id DESC", "etl_errors": "ORDER BY error_id DESC"}.get(name, "")
        return query(lambda cur: _rows(cur, f"SELECT * FROM {name} {newest} LIMIT 30"))

    @app.get("/api/schema")
    def schema():
        """Đọc cấu trúc thật từ MySQL, nên sửa bảng thì sơ đồ tự đổi theo."""
        def work(cur):
            tables = {t["name"]: {**t, "columns": []} for t in _rows(cur, """SELECT table_name AS name, table_comment AS comment
                FROM information_schema.tables WHERE table_schema = DATABASE() AND table_type = 'BASE TABLE'""")}
            for c in _rows(cur, """SELECT table_name AS tbl, column_name AS name, column_type AS type, column_comment AS comment,
                    column_key = 'PRI' AS pk, is_nullable = 'YES' AS nullable, extra LIKE '%%GENERATED%%' AND extra NOT LIKE 'DEFAULT%%' AS computed
                    FROM information_schema.columns WHERE table_schema = DATABASE() ORDER BY table_name, ordinal_position""", ()):
                if c["tbl"] in tables:
                    tables[c.pop("tbl")]["columns"].append(c)
            links = _rows(cur, """SELECT table_name AS `from`, column_name AS from_column, referenced_table_name AS `to`, referenced_column_name AS to_column
                FROM information_schema.key_column_usage WHERE table_schema = DATABASE() AND referenced_table_name IS NOT NULL""")
            soft = [dict(zip(("from", "from_column", "to", "to_column"), link), soft=True) for link in SOFT_LINKS]
            for name, table in tables.items():
                table["rows"] = load.count(cur, name)
            return {"tables": tables, "links": links + soft}
        return query(work)

    @app.get("/api/questions")
    def questions():
        return jsonify([{"id": i, "question": q, "view": v} for i, (q, v, *_rest) in enumerate(QUESTIONS)])

    @app.get("/api/questions/<int:qid>")
    def answer(qid):
        if not 0 <= qid < len(QUESTIONS):
            raise BadInput("Không có câu hỏi này")
        question, view_name, label, value, sql = QUESTIONS[qid]
        return query(lambda cur: {"question": question, "view": view_name, "label": label, "value": value,
                                  "sql": sql.strip(), "rows": _rows(cur, sql)})

    @app.get("/api/trace")
    def trace():
        """Truy một mã đơn về file nguồn: dòng nào vào kho, dòng nào bị sửa hoặc loại."""
        order_id = (request.args.get("order_id") or "").strip()[:40]

        def work(cur):
            examples = _rows(cur, f"""SELECT error_type, MIN(record_id) AS record_id FROM v_data_quality
                WHERE record_id IS NOT NULL AND error_type <> 'DONG_HONG' AND source_file REGEXP %s GROUP BY error_type""", (ORDER_FILES,))
            if not order_id:
                return {"examples": examples, "rows": [], "errors": []}
            rows = _rows(cur, """SELECT channel, sku, order_datetime, status, quantity, unit_price, discount,
                IF(status = 'COMPLETED', line_amount, 0) AS revenue, fee_total, commission, price_imputed, source_file
                FROM fact_orders WHERE order_id = %s ORDER BY channel, sku""", (order_id,))
            errors = _rows(cur, """SELECT source_file, error_type, action, sku, detail FROM v_data_quality
                WHERE record_id = %s""", (order_id,))
            return {"examples": examples, "rows": rows, "errors": errors}
        return query(work)

    @app.get("/api/recent/<int:item_id>")
    def recent_rows(item_id):
        rows = next((rows for item, rows in list(recent.items) if item["id"] == item_id), None)
        if rows is None:
            raise BadInput("Kết quả này không còn được lưu")
        return jsonify(rows)

    @app.post("/api/upload")
    def upload():
        file, loading = request.files.get("file"), request.form.get("mode") == "load"
        if not file or not file.filename:
            raise BadInput("Chưa chọn file")
        name = re.sub(r"[^\w.() -]+", "_", Path(file.filename).name)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "web" / name  # nhật ký sẽ ghi nguồn là web/<tên file>
            path.parent.mkdir()
            file.save(path)
            try:
                key, fmt = detect(path)
            except Unknown as e:
                raise BadInput(str(e)) from None
            conn = load.connect(wait_seconds=5)
            try:
                if loading:
                    outcome = pipeline.process_file(conn, path, Path(tmp), pipeline.new_batch_id(), key)
                else:
                    outcome = pipeline.preview_file(path, load.get_products(conn), key)
            finally:
                conn.close()
        if outcome.error:
            raise BadInput(outcome.error)
        return jsonify((recent if loading else Recent()).add(name, key, fmt, outcome, "file"))

    def execute(sql, args):
        conn = load.connect(wait_seconds=5)
        try:
            with conn.cursor() as cur:
                found = cur.execute(sql, args)
            conn.commit()
            return found
        finally:
            conn.close()

    @app.post("/api/connectors")
    def add_connector():
        body = request.get_json()
        name, url = str(body.get("name") or "").strip()[:80], str(body.get("url") or "").strip()
        if not name:
            raise BadInput("Chưa đặt tên kết nối")
        if not re.match(r"https?://[^\s/]+", url) or len(url) > 1000:
            raise BadInput("Địa chỉ API phải bắt đầu bằng http:// hoặc https://")
        try:
            interval = min(max(int(body.get("interval") or 10), 5), 86400)
        except ValueError:
            raise BadInput("Chu kỳ phải là số giây") from None
        try:  # gọi thử để báo lỗi ngay, tránh lưu một kết nối không dùng được
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "data"
                path.write_bytes(connectors.fetch(url, body.get("api_key"), None))
                key, fmt = detect(path)
        except ValueError as e:
            raise BadInput(str(e)) from None
        execute("INSERT INTO etl_connectors (name, url, api_key, interval_seconds, source_key, data_format, enabled) VALUES (%s, %s, %s, %s, %s, %s, TRUE)",
                (name, url, body.get("api_key") or None, interval, key, fmt))
        return jsonify(source=LABELS[key], format=fmt)

    @app.post("/api/connectors/defaults")
    def restore_connectors():
        conn = load.connect(wait_seconds=5)
        try:
            with conn.cursor() as cur:
                connectors.add_defaults(cur)
            conn.commit()
        finally:
            conn.close()
        return jsonify(ok=True)

    @app.patch("/api/connectors/<int:connector_id>")
    def toggle_connector(connector_id):
        # Bật lại thì lấy từ lúc này, không kéo dồn đơn của thời gian đã tắt
        execute("UPDATE etl_connectors SET enabled = %s, since_ts = NULL, last_run_ts = NULL WHERE connector_id = %s",
                (bool(request.get_json().get("enabled")), connector_id))
        return jsonify(ok=True)

    @app.delete("/api/connectors/<int:connector_id>")
    def delete_connector(connector_id):
        execute("DELETE FROM etl_connectors WHERE connector_id = %s", (connector_id,))
        return jsonify(ok=True)

    @app.post("/api/reset")
    def reset():
        conn = load.connect(wait_seconds=5)
        try:
            with conn.cursor() as cur:  # tắt connector, nếu không kho sẽ có dữ liệu trở lại ngay
                cur.execute("UPDATE etl_connectors SET enabled = FALSE")
            load.lock(conn)
            try:
                load.clear_data(conn)
            finally:
                load.unlock(conn)
            pipeline.run_master(conn, data_dir)
        finally:
            conn.close()
        recent.items.clear()
        return jsonify(ok=True)

    connectors.start(lambda name, key, fmt, outcome: recent.add(name, key, fmt, outcome, "api"))
    return app


def serve(app, port):
    from waitress import serve as waitress_serve
    log.info("Đang chạy ở cổng %d", port)
    waitress_serve(app, host="0.0.0.0", port=port, threads=8)
