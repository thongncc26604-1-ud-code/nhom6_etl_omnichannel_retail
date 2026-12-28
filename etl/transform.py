"""TRANSFORM: chuẩn hóa ngày/tiền/SKU/trạng thái, loại trùng, đưa mọi nguồn về một schema chung.

Mỗi hàm transform_* nhận dòng thô và trả về Result gồm dòng sạch và danh sách lỗi đã bắt được.
"""
import re
from collections import namedtuple
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

VN_TZ = timezone(timedelta(hours=7))
MONEY = re.compile(r"-?(\d+|\d{1,3}([.,]\d{3})+)")

STATUS = {
    "completed": "COMPLETED", "hoàn thành": "COMPLETED", "approved": "COMPLETED", "đã giao": "COMPLETED",
    "canceled": "CANCELLED", "cancelled": "CANCELLED", "đã hủy": "CANCELLED",
    "returned": "RETURNED", "trả hàng/hoàn tiền": "RETURNED",
    "shipped": "SHIPPING", "đang giao": "SHIPPING", "pending": "SHIPPING",
}
# Ghi rõ định dạng ngày từng kênh, không để máy đoán: 01/09 của TikTok là ngày 1 tháng 9
DATE_FORMAT = {
    "TikTok Shop": "%d/%m/%Y %H:%M:%S", "Shopee": "%Y-%m-%d %H:%M", "Cua hang": "%Y-%m-%d %H:%M:%S",
    "Affiliate": "%Y-%m-%dT%H:%M:%S%z", "B2B": "%Y-%m-%d",
}
PARTNER_TYPE = {"Affiliate": "KOL", "B2B": "Dai ly"}
FEE_FIELDS = ("fee_category", "fee_transaction", "fee_order", "fee_return_ship", "fee_total")

Issue = namedtuple("Issue", "error_type action record_id sku detail")
Product = namedtuple("Product", "list_price wholesale_price")


class Reject(Exception):
    """Dòng không cứu được: bỏ và ghi log."""

    def __init__(self, error_type, detail):
        super().__init__(detail)
        self.error_type, self.detail = error_type, detail


@dataclass
class Result:
    rows: list = field(default_factory=list)
    issues: list = field(default_factory=list)
    partners: list = field(default_factory=list)  # KOL, đại lý có trong các đơn được nạp
    trace: list = field(default_factory=list)  # (dòng thô, dòng sạch hoặc None, các lỗi) cho từng dòng đọc được

    def count(self, action):
        return sum(i.action == action for i in self.issues)


# ---------- Hàm chuẩn hóa ----------

def parse_int(value, name):
    """'562,000', '230.000đ', 562000 -> 562000. Ô trống -> None. Tiền VND không có số lẻ."""
    if value is None:
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = str(value).replace("đ", "").strip()
    if not text:
        return None
    if not MONEY.fullmatch(text):
        raise Reject("DU_LIEU_SAI", f"{name}={value!r} không phải số")
    return int(re.sub(r"[.,]", "", text))


def required_int(value, name):
    number = parse_int(value, name)
    if number is None:
        raise Reject("DU_LIEU_SAI", f"thiếu {name}")
    return number


def parse_datetime(value, fmt):
    if isinstance(value, datetime):  # ô ngày trong Excel đã là kiểu ngày
        return value
    try:
        dt = datetime.strptime(str(value).strip(), fmt)
    except ValueError:
        raise Reject("NGAY_SAI", f"ngày={value!r}") from None
    return dt.astimezone(VN_TZ).replace(tzinfo=None) if dt.tzinfo else dt


def positive_quantity(value):
    quantity = required_int(value, "số lượng")
    if quantity <= 0:
        raise Reject("SO_LUONG_AM", f"số lượng={quantity}")
    return quantity


def normalize_sku(raw, products):
    sku = str(raw or "").strip().upper()
    if sku not in products:
        raise Reject("DU_LIEU_SAI", f"SKU {raw!r} chưa có trong dim_product")
    return sku


def _process(raw_rows, record_fields, key_fields, convert):
    """Khung chung: chuyển từng dòng, gom lỗi, loại trùng theo khóa của bảng đích.

    record_fields: các trường ghép thành mã bản ghi trong log lỗi. key_fields: khóa chính của bảng đích.
    """
    result, seen = Result(), {}

    def record(raw, row, issues):
        result.issues += issues
        result.trace.append((raw, row, issues))
        if row is not None:
            result.rows.append(row)

    for raw in raw_rows:
        if "broken_line" in raw:
            timestamp = re.match(r"\[([^\]]+)\]", raw["broken_line"])
            record(raw, None, [Issue("DONG_HONG", "REJECTED", timestamp and timestamp[1], None, raw["broken_line"])])
            continue
        record_id = " ".join(str(raw[f] or "").strip() for f in record_fields).strip()
        clean_sku = str(raw.get("sku") or "").strip().upper() or None
        fixes = []
        try:
            missing = [f for f in record_fields if not str(raw[f] or "").strip()]
            if missing:
                raise Reject("DU_LIEU_SAI", f"thiếu {', '.join(missing)}")
            row = convert(raw, lambda kind, detail: fixes.append(Issue(kind, "FIXED", record_id, clean_sku, detail)))
        except Reject as e:
            record(raw, None, [Issue(e.error_type, "REJECTED", record_id, clean_sku, e.detail)])
            continue
        key = tuple(row[k] for k in key_fields)
        if key in seen:
            same = seen[key] == row
            detail = "lặp y hệt" if same else f"trùng khóa nhưng khác nội dung, giữ dòng đầu; dòng bỏ: {raw}"
            record(raw, None, [Issue("TRUNG_DONG", "DEDUPLICATED", record_id, clean_sku, detail)])
            continue
        seen[key] = row
        record(raw, row, fixes)
    return result


# ---------- Từng loại dữ liệu ----------

def transform_orders(raw_rows, channel, products):
    def convert(raw, fixed):
        order_datetime = parse_datetime(raw["order_datetime"], DATE_FORMAT[channel])
        quantity = positive_quantity(raw["quantity"])
        sku = normalize_sku(raw["sku"], products)
        status = STATUS.get(str(raw["status"]).strip().lower())
        if status is None:
            raise Reject("DU_LIEU_SAI", f"trạng thái lạ: {raw['status']!r}")
        unit_price = parse_int(raw["unit_price"], "đơn giá")
        imputed = unit_price is None
        if imputed:
            product = products[sku]
            unit_price = product.wholesale_price if channel == "B2B" else product.list_price
            fixed("THIEU_GIA", f"điền {unit_price} từ dim_product")
        if raw["sku"] != sku:
            fixed("SKU_SAI_DINH_DANG", f"{raw['sku']!r} -> {sku}")
        return {
            "channel": channel, "order_id": str(raw["order_id"]).strip(), "sku": sku, "order_datetime": order_datetime,
            "platform": raw.get("platform") or (channel if channel in ("TikTok Shop", "Shopee") else None),
            "partner_id": _text(raw.get("partner_id")), "quantity": quantity, "unit_price": unit_price,
            "discount": parse_int(raw.get("discount"), "giảm giá") or 0,
            **{f: parse_int(raw.get(f), f) or 0 for f in FEE_FIELDS},
            "commission": parse_int(raw.get("commission"), "hoa hồng") or 0,
            "price_imputed": imputed, "status": status,
        }
    result = _process(raw_rows, ("order_id",), ("channel", "order_id", "sku"), convert)
    result.partners = _partners(result.trace, channel)
    return result


def _text(value):
    return str(value or "").strip() or None


def _partners(trace, channel):
    """Mỗi đối tác một dòng, lấy từ các đơn hợp lệ. File không có tên (Affiliate) thì để trống."""
    partners = {}
    for raw, row, _ in trace:
        if row and row["partner_id"] and channel in PARTNER_TYPE:
            old = partners.get(row["partner_id"], {})
            partners[row["partner_id"]] = {
                "partner_id": row["partner_id"], "partner_type": PARTNER_TYPE[channel],
                "partner_name": _text(raw.get("partner_name")) or old.get("partner_name"),
                "tax_code": _text(raw.get("tax_code")) or old.get("tax_code"),
            }
    return list(partners.values())


def transform_purchases(raw_rows, products):
    def convert(raw, fixed):
        sku = normalize_sku(raw["sku"], products)
        if raw["sku"] != sku:
            fixed("SKU_SAI_DINH_DANG", f"{raw['sku']!r} -> {sku}")
        return {
            "receipt_id": raw["receipt_id"], "sku": sku, "date_key": parse_datetime(raw["date"], "%Y-%m-%d").date(),
            "supplier": raw["supplier"], "quantity": positive_quantity(raw["quantity"]),
            "unit_cost": required_int(raw["unit_price"], "giá vốn"),
        }
    return _process(raw_rows, ("receipt_id",), ("receipt_id", "sku"), convert)


def transform_ads(raw_rows, channels):
    def convert(raw, fixed):
        return {"date_key": parse_datetime(raw["date"], "%Y-%m-%d").date(), "channel": _channel(raw["channel"], channels),
                "cost": required_int(raw["cost"], "chi phí")}
    return _process(raw_rows, ("date", "channel"), ("date_key", "channel"), convert)


def transform_fixed_cost(raw_rows, channels):
    def convert(raw, fixed):
        return {"month_key": parse_datetime(raw["month"], "%Y-%m").strftime("%Y-%m"), "channel": _channel(raw["channel"], channels),
                "item": raw["item"].strip(), "amount": required_int(raw["amount"], "số tiền")}
    return _process(raw_rows, ("month", "channel", "item"), ("month_key", "channel", "item"), convert)


def _channel(value, channels):
    if value not in channels:
        raise Reject("DU_LIEU_SAI", f"kênh lạ: {value!r}")
    return value


def transform_products(raw_rows):
    def convert(raw, fixed):
        sku = raw["sku"].strip().upper()
        return {"sku": sku, "product_name": raw["ten_sp"], "group_code": sku[:3], "category": raw["danh_muc"], "gender": raw["doi_tuong"],
                "list_price": required_int(raw["gia_ban"], "giá bán"), "reference_cost": required_int(raw["gia_von"], "giá vốn"),
                "wholesale_price": required_int(raw["gia_si"], "giá sỉ")}
    return _process(raw_rows, ("sku",), ("sku",), convert)


def transform_competitor_prices(raw_rows):
    def convert(raw, fixed):
        return {"competitor": raw["doi_thu"], "group_code": raw["ma_nhom"], "collected_date": parse_datetime(raw["ngay_lay"], "%Y-%m-%d").date(),
                "sample_size": required_int(raw["so_mau"], "số mẫu"),
                "median_list_price": required_int(raw["trung_vi_niem_yet"], "giá niêm yết"),
                "median_sale_price": required_int(raw["trung_vi_gia_ban"], "giá bán"),
                "sample_product": raw["sp_dai_dien"] or None, "sample_list_price": parse_int(raw["sp_niem_yet"], "giá niêm yết"),
                "sample_sale_price": parse_int(raw["sp_gia_ban"], "giá bán"), "url": raw["link"] or None}
    return _process(raw_rows, ("doi_thu", "ma_nhom"), ("competitor", "group_code"), convert)
