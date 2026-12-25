"""Tự tạo tài khoản, kết nối MySQL và dashboard trong Metabase qua API, để không phải bấm tay."""
import json
import logging
import os
import time
import urllib.error
import urllib.request
import uuid

log = logging.getLogger("etl")
DATABASE = "Kho dữ liệu bán hàng"
DASHBOARD = "Bán lẻ đa kênh"

# Màu cố định theo kênh, dùng chung cho mọi biểu đồ
CHANNEL_COLORS = {"Affiliate": "#257de0", "B2B": "#f47230", "Cua hang": "#00b894", "Shopee": "#f2a600", "TikTok Shop": "#ee7fac"}
BLUE = "#257de0"


def number(suffix="", decimals=0):
    return {"number_style": "decimal", "number_separators": ",.", "decimals": decimals, "suffix": suffix}


def columns(**settings):
    return {json.dumps(["name", name], separators=(",", ":")): s for name, s in settings.items()}


def by_channel(**extra):
    return {"series_settings": {c: {"color": color} for c, color in CHANNEL_COLORS.items()}, **extra}


# ---------- Bộ lọc ----------
# {{thoi_gian}} và {{so_voi}} được Metabase thay bằng điều kiện trên v_periods.period, bỏ trống thì lấy tất cả
IN_PERIOD = "date_key IN (SELECT date_key FROM v_periods WHERE {{thoi_gian}})"
PERIOD = """CASE {{xem_theo}}
         WHEN 'Ngày' THEN DATE_FORMAT(date_key, '%Y-%m-%d')
         WHEN 'Tuần' THEN DATE_FORMAT(DATE_SUB(date_key, INTERVAL WEEKDAY(date_key) DAY), '%Y-%m-%d')
         WHEN 'Quý' THEN CONCAT(YEAR(date_key), '-Q', QUARTER(date_key))
         WHEN 'Năm' THEN DATE_FORMAT(date_key, '%Y')
         ELSE DATE_FORMAT(date_key, '%Y-%m') END"""
# Hai kỳ cần so sánh; chưa chọn "So với" thì kỳ 2 rỗng
TWO_PERIODS = """WITH ky AS (
  SELECT DISTINCT 1 AS ky, date_key FROM v_periods WHERE {{thoi_gian}}
  UNION ALL
  SELECT DISTINCT 2, date_key FROM v_periods WHERE 1 = 0 [[OR {{so_voi}}]]
)"""
PARAMETERS = [
    {"id": "thoi_gian", "name": "Thời gian", "slug": "thoi_gian", "type": "string/=", "sectionId": "string", "values_query_type": "list"},
    {"id": "so_voi", "name": "So với", "slug": "so_voi", "type": "string/=", "sectionId": "string", "values_query_type": "list"},
    {"id": "xem_theo", "name": "Xem theo", "slug": "xem_theo", "type": "string/=", "sectionId": "string", "isMultiSelect": False,
     "default": ["Tháng"], "required": True, "values_query_type": "list", "values_source_type": "static-list",
     "values_source_config": {"values": ["Ngày", "Tuần", "Tháng", "Quý", "Năm"]}},
]


def total(expression):
    return f"SELECT COALESCE(SUM({expression}), 0) AS gia_tri FROM v_pnl_daily WHERE {IN_PERIOD}"


METRICS = [("Doanh thu (triệu)", "SUM(revenue) / 1e6"), ("Giá vốn (triệu)", "SUM(cogs) / 1e6"), ("Phí, hoa hồng (triệu)", "SUM(fees) / 1e6"),
           ("QC, cố định (triệu)", "SUM(ads_cost + fixed_cost) / 1e6"), ("Lãi cuối (triệu)", "SUM(net_profit) / 1e6"), ("Đơn hoàn thành", "SUM(completed_orders)")]
COMPARE = (TWO_PERIODS + ", tong AS (\n"
           + "\n  UNION ALL\n".join(f"  SELECT {i} AS stt, '{name}' AS chi_tieu, ky, {value} AS so FROM v_pnl_daily JOIN ky USING (date_key) GROUP BY ky"
                                    for i, (name, value) in enumerate(METRICS))
           + """
), ngang AS (
  SELECT stt, chi_tieu, SUM(IF(ky = 1, so, NULL)) AS a, SUM(IF(ky = 2, so, NULL)) AS b FROM tong GROUP BY stt, chi_tieu
)
SELECT chi_tieu AS `Chỉ tiêu`, a AS `Kỳ đang xem`, b AS `Kỳ so sánh`, a - b AS `Chênh lệch`, 100 * (a - b) / NULLIF(ABS(b), 0) AS `Thay đổi`
FROM ngang ORDER BY stt""")

# (tên, loại biểu đồ, (cột, hàng, rộng, cao) trên lưới 24 cột, SQL, cài đặt hiển thị)
CARDS = [
    ("Doanh thu (triệu đồng)", "scalar", (0, 0, 5, 3),
     total("revenue / 1e6"),
     {"column_settings": columns(gia_tri=number(decimals=1))}),
    ("Lãi cuối (triệu đồng)", "scalar", (5, 0, 5, 3),
     total("net_profit / 1e6"),
     {"column_settings": columns(gia_tri=number(decimals=1))}),
    ("Đơn hoàn thành", "scalar", (10, 0, 5, 3),
     total("completed_orders"),
     {"column_settings": columns(gia_tri=number())}),
    ("Dòng đơn trong kho", "scalar", (15, 0, 5, 3),
     f"SELECT COUNT(*) AS gia_tri FROM fact_orders WHERE {IN_PERIOD}",
     {"column_settings": columns(gia_tri=number())}),
    ("Lỗi dữ liệu đã xử lý", "scalar", (20, 0, 4, 3),
     "SELECT COUNT(*) AS gia_tri FROM v_data_quality",
     {"column_settings": columns(gia_tri=number())}),

    ("So sánh hai kỳ (chọn kỳ thứ hai ở ô So với)", "table", (0, 3, 13, 8), COMPARE,
     {"column_settings": columns(**{"Thay đổi": number("%", 1), **{c: number(decimals=1) for c in ("Kỳ đang xem", "Kỳ so sánh", "Chênh lệch")}})}),
    ("Doanh thu từng kênh trong hai kỳ (triệu đồng)", "bar", (13, 3, 11, 8),
     TWO_PERIODS + "\nSELECT channel AS kenh, IF(ky = 1, 'Kỳ đang xem', 'Kỳ so sánh') AS ky_xem, SUM(revenue) / 1e6 AS doanh_thu\n"
     "FROM v_pnl_daily JOIN ky USING (date_key) GROUP BY 1, 2 ORDER BY 1, 2",
     {"graph.dimensions": ["kenh", "ky_xem"], "graph.metrics": ["doanh_thu"], "graph.show_values": True,
      "graph.x_axis.labels_enabled": False, "graph.y_axis.labels_enabled": False,
      "series_settings": {"Kỳ đang xem": {"color": BLUE}, "Kỳ so sánh": {"color": "#a5b1c1"}}, "column_settings": columns(doanh_thu=number(decimals=1))}),

    ("Doanh thu theo thời gian và kênh (triệu đồng)", "bar", (0, 11, 15, 7),
     f"SELECT {PERIOD} AS ky, channel AS kenh, SUM(revenue) / 1e6 AS doanh_thu\n"
     f"FROM v_pnl_daily WHERE {IN_PERIOD} GROUP BY 1, 2 ORDER BY 1, 2",
     by_channel(**{"graph.dimensions": ["ky", "kenh"], "graph.metrics": ["doanh_thu"], "stackable.stack_type": "stacked",
                   "graph.x_axis.scale": "ordinal", "graph.x_axis.labels_enabled": False, "graph.y_axis.labels_enabled": False,
                   "column_settings": columns(doanh_thu=number(decimals=1))})),
    ("Lãi cuối theo kênh (triệu đồng)", "row", (15, 11, 9, 7),
     f"SELECT channel AS kenh, SUM(net_profit) / 1e6 AS lai_cuoi FROM v_pnl_daily WHERE {IN_PERIOD} GROUP BY 1 ORDER BY 2 DESC",
     {"graph.dimensions": ["kenh"], "graph.metrics": ["lai_cuoi"], "graph.show_values": True,
      "graph.x_axis.labels_enabled": False, "graph.y_axis.labels_enabled": False,
      "series_settings": {"lai_cuoi": {"color": BLUE, "title": "Lãi cuối"}}, "column_settings": columns(lai_cuoi=number(decimals=1))}),

    ("Top 10 sản phẩm bán chạy (số lượng)", "row", (0, 18, 9, 8),
     "SELECT CONCAT(product_name, ' (', sku, ')') AS san_pham, SUM(quantity) AS so_luong\n"
     f"FROM v_order_lines WHERE status = 'COMPLETED' AND {IN_PERIOD} GROUP BY 1 ORDER BY 2 DESC LIMIT 10",
     {"graph.dimensions": ["san_pham"], "graph.metrics": ["so_luong"], "graph.show_values": True,
      "graph.x_axis.labels_enabled": False, "graph.y_axis.labels_enabled": False,
      "series_settings": {"so_luong": {"color": BLUE, "title": "Số lượng"}}, "column_settings": columns(so_luong=number())}),
    ("Lãi lỗ theo kênh (triệu đồng)", "table", (9, 18, 15, 8),
     "SELECT channel AS `Kênh`, SUM(revenue) / 1e6 AS `Doanh thu`, SUM(cogs) / 1e6 AS `Giá vốn`,\n"
     "       SUM(fees) / 1e6 AS `Phí, hoa hồng`, SUM(ads_cost + fixed_cost) / 1e6 AS `QC, cố định`,\n"
     "       SUM(net_profit) / 1e6 AS `Lãi cuối`, 100 * SUM(net_profit) / NULLIF(SUM(revenue), 0) AS `Tỷ lệ lãi`\n"
     f"FROM v_pnl_daily WHERE {IN_PERIOD} GROUP BY 1 ORDER BY SUM(net_profit) DESC",
     {"column_settings": columns(**{"Tỷ lệ lãi": number("%", 1),
                                    **{c: number(decimals=1) for c in ("Doanh thu", "Giá vốn", "Phí, hoa hồng", "QC, cố định", "Lãi cuối")}})}),

    ("Doanh thu trên mỗi đồng quảng cáo (ROAS)", "bar", (0, 26, 8, 6),
     f"SELECT {PERIOD} AS ky, channel AS kenh, SUM(revenue) / SUM(ads_cost) AS roas\n"
     f"FROM v_pnl_daily WHERE {IN_PERIOD} GROUP BY 1, 2 HAVING SUM(ads_cost) > 0 ORDER BY 1, 2",
     by_channel(**{"graph.dimensions": ["ky", "kenh"], "graph.metrics": ["roas"], "graph.x_axis.scale": "ordinal", "graph.show_values": True,
                   "graph.x_axis.labels_enabled": False, "graph.y_axis.labels_enabled": False,
                   "column_settings": columns(roas=number(decimals=1))})),
    ("Lỗi dữ liệu theo loại", "row", (8, 26, 7, 6),
     "SELECT error_type AS loai_loi, COUNT(*) AS so_loi FROM v_data_quality GROUP BY 1 ORDER BY 2 DESC",
     {"graph.dimensions": ["loai_loi"], "graph.metrics": ["so_loi"], "graph.show_values": True,
      "graph.x_axis.labels_enabled": False, "graph.y_axis.labels_enabled": False,
      "series_settings": {"so_loi": {"color": BLUE, "title": "Số lỗi"}}, "column_settings": columns(so_loi=number())}),
    ("File vừa nạp", "table", (15, 26, 9, 6),
     "SELECT DATE_FORMAT(finished_at, '%H:%i:%s') AS `Lúc`, source_file AS `File`, rows_loaded AS `Nạp`, status AS `Trạng thái`\n"
     "FROM etl_runs ORDER BY run_id DESC LIMIT 30", {}),
]
RENAMED = {"Doanh thu theo thời gian và kênh (triệu đồng)": "Doanh thu theo tuần và kênh (triệu đồng)"}  # tên mới -> tên ở bản chưa có bộ lọc


class Metabase:
    def __init__(self, url):
        self.url, self.session = url.rstrip("/"), None

    def __call__(self, method, path, body=None):
        headers = {"Content-Type": "application/json"}
        if self.session:
            headers["X-Metabase-Session"] = self.session
        request = urllib.request.Request(f"{self.url}/api/{path}", method=method, headers=headers,
                                         data=None if body is None else json.dumps(body).encode())
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                text = response.read()
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"Metabase {method} /api/{path}: {e.code} {e.read().decode()[:500]}") from None
        return json.loads(text) if text else None

    def login(self, email, password):
        properties = self("GET", "session/properties")
        if properties["has-user-setup"]:
            self.session = self("POST", "session", {"username": email, "password": password})["id"]
        else:
            self.session = self("POST", "setup", {
                "token": properties["setup-token"],
                "user": {"email": email, "password": password, "first_name": "Nhóm", "last_name": "6", "site_name": "Đề tài 26"},
                "prefs": {"site_name": "Đề tài 26", "site_locale": "vi", "allow_tracking": False},
            })["id"]


PERIOD_LIST = "Danh sách kỳ cho bộ lọc"


def period_field(api, database_id):
    """Mã của cột v_periods.period trong Metabase; kho mới kết nối thì phải chờ Metabase quét bảng xong."""
    for attempt in range(60):
        for table in api("GET", f"database/{database_id}/metadata")["tables"]:
            if table["name"] == "v_periods":
                for field in table["fields"]:
                    if field["name"] == "period":
                        return field["id"]
        if attempt % 10 == 0:
            api("POST", f"database/{database_id}/sync_schema")
        time.sleep(2)
    raise RuntimeError("Metabase chưa đọc được view v_periods")


def used_filters(sql):
    return [p for p in PARAMETERS if "{{%s}}" % p["id"] in sql]


def is_period(parameter):
    return parameter["id"] != "xem_theo"


def template_tag(parameter, field_id):
    tag = {"id": str(uuid.uuid5(uuid.NAMESPACE_URL, parameter["id"])), "name": parameter["id"], "display-name": parameter["name"]}
    if is_period(parameter):
        return {**tag, "type": "dimension", "dimension": ["field", field_id, None], "widget-type": parameter["type"]}
    return {**tag, "type": "text", "required": True, "default": parameter["default"][0]}


def create_dashboard():
    api = Metabase(os.environ["METABASE_URL"])
    api.login(os.environ["METABASE_EMAIL"], os.environ["METABASE_PASSWORD"])

    existing = next((d for d in api("GET", "dashboard") if d["name"] == DASHBOARD and not d.get("archived")), None)
    old = api("GET", f"dashboard/{existing['id']}") if existing else {"dashcards": [], "parameters": []}
    if old["dashcards"] and old["parameters"]:
        log.info("Dashboard đã có, giữ nguyên: /dashboard/%s", existing["id"])
        return

    database = next((d for d in api("GET", "database")["data"] if d["name"] == DATABASE), None) or api("POST", "database", {
        "name": DATABASE, "engine": "mysql", "details": {
            "host": os.environ["MYSQL_HOST"], "port": int(os.environ["MYSQL_PORT"]), "dbname": os.environ["MYSQL_DATABASE"],
            "user": os.environ["MYSQL_USER"], "password": os.environ["MYSQL_PASSWORD"], "ssl": False,
            # MySQL 8 trở lên dùng caching_sha2_password nên cần tùy chọn này khi không bật SSL
            "additional-options": "allowPublicKeyRetrieval=true"}})
    dashboard_id = (existing or api("POST", "dashboard", {"name": DASHBOARD}))["id"]
    field_id = period_field(api, database["id"])
    # Dashboard bản cũ chưa có bộ lọc: cập nhật đúng các thẻ do ETL tạo, thẻ người dùng tự thêm thì dời xuống dưới
    old_cards = {d["card"]["name"]: d for d in old["dashcards"] if d.get("card_id")}
    dashcards, kept = [], set()
    for i, (name, display, (col, row, width, height), sql, settings) in enumerate(CARDS, 1):
        filters = used_filters(sql)
        body = {"name": name, "display": display, "visualization_settings": settings, "dataset_query": {
            "type": "native", "database": database["id"],
            "native": {"query": sql, "template-tags": {p["id"]: template_tag(p, field_id) for p in filters}}}}
        current = old_cards.get(name) or old_cards.get(RENAMED.get(name))
        if current:
            kept.add(current["id"])
            card = api("PUT", f"card/{current['card_id']}", body)
        else:
            card = api("POST", "card", {**body, "dashboard_id": dashboard_id})
        dashcards.append({"id": current["id"] if current else -i, "card_id": card["id"], "col": col, "row": row, "size_x": width, "size_y": height,
                          "parameter_mappings": [{"parameter_id": p["id"], "card_id": card["id"], "target": [
                              "dimension" if is_period(p) else "variable", ["template-tag", p["id"]]]} for p in filters]})
    # Danh sách chọn lấy trực tiếp từ kho, nên có thêm tháng mới là chọn được ngay
    listing = next((c for c in api("GET", "card") if c["name"] == PERIOD_LIST and not c.get("archived")), None) or api("POST", "card", {
        "name": PERIOD_LIST, "display": "table", "visualization_settings": {}, "dataset_query": {
            "type": "native", "database": database["id"], "native": {"query": "SELECT DISTINCT period FROM v_periods ORDER BY period"}}})
    source = {"values_source_type": "card", "values_source_config": {"card_id": listing["id"], "value_field": ["field", "period", {"base-type": "type/Text"}]}}
    parameters = [{**p, **source} if is_period(p) else p for p in PARAMETERS]
    bottom = max(d["row"] + d["size_y"] for d in dashcards)
    dashcards += [{**d, "row": d["row"] + bottom} for d in old["dashcards"] if d["id"] not in kept]
    api("PUT", f"dashboard/{dashboard_id}", {"dashcards": dashcards, "parameters": parameters, "width": "full"})
    # Mở trang chủ Metabase là vào thẳng dashboard
    api("PUT", "setting", {"custom-homepage": True, "custom-homepage-dashboard": dashboard_id})
    log.info("Đã tạo dashboard: /dashboard/%s", dashboard_id)
