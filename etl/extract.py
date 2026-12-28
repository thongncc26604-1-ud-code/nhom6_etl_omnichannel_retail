"""EXTRACT: đọc 5 định dạng (Excel, CSV, TXT, JSON, XML), trả về các dòng thô cùng tên trường.

Ở bước này chưa sửa gì: giá trị giữ nguyên như trong file để Transform kiểm tra và ghi log.
"""
import csv
import json
import re
import xml.etree.ElementTree as ET

from openpyxl import load_workbook

# Tên cột mỗi sàn -> tên trường chung
TIKTOK_COLUMNS = {
    "Order ID": "order_id", "Order Status": "status", "Seller SKU": "sku", "Quantity": "quantity",
    "SKU Unit Original Price": "unit_price", "SKU Seller Discount": "discount", "Created Time": "order_datetime",
    "Platform Commission Fee": "fee_category", "Transaction Fee": "fee_transaction",
    "Order Processing Fee": "fee_order", "Seller Shipping Fee": "fee_return_ship", "Total Fees": "fee_total",
}
SHOPEE_COLUMNS = {
    "Mã đơn hàng": "order_id", "Trạng thái đơn hàng": "status", "SKU phân loại hàng": "sku", "Số lượng": "quantity",
    "Giá gốc": "unit_price", "Người bán trợ giá": "discount", "Ngày đặt hàng": "order_datetime",
    "Phí cố định": "fee_category", "Phí giao dịch": "fee_transaction", "Phí hạ tầng": "fee_order",
    "Phí vận chuyển trả hàng": "fee_return_ship", "Tổng phí": "fee_total",
}
POS_SALE = re.compile(
    r"^\[(?P<order_datetime>[^\]]+)\] INFO \S+ SALE \| INV=(?P<order_id>\S+) \| SKU=(?P<sku>.*?) \| "
    r"QTY=(?P<quantity>\S+) \| PRICE=(?P<unit_price>\S*) \| DISC=(?P<discount>\S*)$"
)


def _rename(row, columns, path):
    missing = [c for c in columns if c not in row]
    if missing:
        raise ValueError(f"{path.name} thiếu cột: {', '.join(missing)}")
    return {field: row[column] for column, field in columns.items()}


def is_excel(path):
    with open(path, "rb") as f:
        return f.read(4) == b"PK\x03\x04"


def read_table(path):
    """Đọc bảng từ Excel hoặc CSV, trả về (tên cột, các dòng). Nhận định dạng theo nội dung."""
    if is_excel(path):
        wb = load_workbook(path, read_only=True, data_only=True)
        try:
            rows = [r for r in wb.worksheets[0].iter_rows(values_only=True) if any(v is not None for v in r)]
        finally:
            wb.close()
        header = [h.strip() if isinstance(h, str) else h for h in (rows[0] if rows else [])]
        return header, [dict(zip(header, r)) for r in rows[1:]]
    with open(path, encoding="utf-8-sig", newline="") as f:
        first = f.readline()
        f.seek(0)
        # Excel tiếng Việt xuất CSV bằng dấu chấm phẩy
        reader = csv.DictReader(f, delimiter=max(",;\t", key=first.count))
        return reader.fieldnames or [], [{k: v for k, v in row.items() if k is not None} for row in reader]


def read_csv(path):
    return read_table(path)[1]


def read_tiktok(path):  # thường là Excel
    return [_rename(r, TIKTOK_COLUMNS, path) for r in read_table(path)[1]]


def read_shopee(path):  # thường là CSV
    return [_rename(r, SHOPEE_COLUMNS, path) for r in read_table(path)[1]]


def read_pos(path):  # TXT (log)
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or " SYSTEM " in line:  # dòng mở ca, không phải giao dịch
            continue
        m = POS_SALE.match(line)
        # Quầy chỉ ghi giao dịch đã bán xong nên không có cột trạng thái
        rows.append({**m.groupdict(), "status": "Completed"} if m else {"broken_line": line})
    return rows


def read_affiliate(path):  # JSON
    rows = []
    for o in json.loads(path.read_text(encoding="utf-8"))["orders"]:
        item, fee = o["item"], o["platform_fee"]
        rows.append({
            "order_id": o["order_id"], "status": o["status"], "order_datetime": o["created_at"],
            "platform": o["platform"], "partner_id": o["affiliate"]["id"],
            "sku": item["sku"], "quantity": item["quantity"], "unit_price": item["unit_price"], "discount": item["discount"],
            "commission": o["commission"]["amount"], "fee_category": fee["category"], "fee_transaction": fee["transaction"],
            "fee_order": fee["order"], "fee_return_ship": fee["return_shipping"], "fee_total": fee["total"],
        })
    return rows


def _invoice_lines(path):
    """Hai file XML dùng chung cấu trúc hóa đơn: HDon > HHDVu."""
    for invoice in ET.parse(path).getroot().iter("HDon"):
        for line in invoice.iter("HHDVu"):
            yield invoice, {"sku": line.findtext("MHHDVu"), "quantity": line.findtext("SLuong"), "unit_price": line.findtext("DGia")}


def read_b2b(path):  # XML bán ra
    return [{**line, "order_id": inv.findtext(".//SHDon"), "order_datetime": inv.findtext(".//NLap"),
             "status": inv.findtext(".//TThai"), "partner_id": inv.findtext(".//MKHang"),
             "partner_name": inv.findtext(".//NMua/Ten"), "tax_code": inv.findtext(".//NMua/MST")}
            for inv, line in _invoice_lines(path)]


def read_purchases(path):  # XML mua vào
    return [{**line, "receipt_id": inv.findtext(".//SHDon"), "date": inv.findtext(".//NLap"),
             "supplier": inv.findtext(".//NBan/Ten")}
            for inv, line in _invoice_lines(path)]
