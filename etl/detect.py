"""Tự nhận định dạng và nguồn dữ liệu theo NỘI DUNG, không dựa vào tên hay đuôi file."""
import json
import re
import xml.etree.ElementTree as ET

from .extract import SHOPEE_COLUMNS, TIKTOK_COLUMNS, is_excel, read_table

# Bảng (Excel hoặc CSV): có đủ các cột này thì là nguồn đó
TABLE_SIGNATURES = {
    "tiktok_orders": set(TIKTOK_COLUMNS), "shopee_orders": set(SHOPEE_COLUMNS),
    "ads_cost": {"date", "channel", "cost"}, "fixed_cost": {"month", "channel", "item", "amount"},
    "san_pham_goc": {"sku", "ten_sp", "gia_ban", "gia_von", "gia_si"}, "gia_doi_thu": {"doi_thu", "ma_nhom", "trung_vi_gia_ban"},
}


class Unknown(ValueError):
    pass


def detect(path):
    """Trả về (nguồn, định dạng), ví dụ ('shopee_orders', 'CSV')."""
    if is_excel(path):
        return _by_columns(path, "Excel")
    try:
        text = path.read_text(encoding="utf-8-sig").strip()
    except UnicodeDecodeError:
        raise Unknown("File không phải văn bản UTF-8 hay Excel (.xlsx)") from None
    if not text:
        raise Unknown("File trống")
    if text.startswith("<"):
        return _xml(text), "XML"
    if text.startswith(("{", "[{")):
        return _json(text), "JSON"
    if re.match(r"\[[^\]]+\] (INFO|ERROR) POS-", text):
        return "pos_log", "TXT"
    return _by_columns(path, "CSV")


def _by_columns(path, fmt):
    header = read_table(path)[0]
    for source, columns in TABLE_SIGNATURES.items():
        if columns <= set(header):
            return source, fmt
    raise Unknown("Không nhận ra nguồn. Các cột đọc được: " + ", ".join(str(h) for h in header if h)[:200])


def _json(text):
    try:
        data = json.loads(text)
    except ValueError as e:
        raise Unknown(f"JSON sai cú pháp: {e}") from None
    if isinstance(data, dict) and isinstance(data.get("orders"), list) and (
            data.get("source") == "affiliate" or any("affiliate" in o for o in data["orders"] if isinstance(o, dict))):
        return "affiliate_orders"
    raise Unknown("JSON không có danh sách orders của Affiliate")


def _xml(text):
    try:
        root = ET.fromstring(text.encode())
    except ET.ParseError as e:
        raise Unknown(f"XML sai cú pháp: {e}") from None
    # Hai loại hóa đơn cùng cấu trúc: có người mua là bán sỉ, có người bán là nhập hàng
    if root.find(".//NMua") is not None:
        return "b2b_orders"
    if root.find(".//NBan") is not None:
        return "nhap_hang"
    raise Unknown("XML không phải hóa đơn bán sỉ hay phiếu nhập")
