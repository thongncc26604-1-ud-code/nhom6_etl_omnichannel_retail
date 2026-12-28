"""Ghép Extract -> Transform -> Load cho từng file."""
import hashlib
import logging
import time
from collections import namedtuple
from datetime import datetime

from . import extract, load, transform

log = logging.getLogger("etl")
CHANNEL_NAMES = {c[0] for c in load.CHANNELS}

# read(path) -> dòng thô; clean(dòng thô, products) -> Result; save(cursor, dòng sạch); table: bảng đích;
# has_source: bảng có cột source_file
Source = namedtuple("Source", "read clean save table has_source")
# Kết quả nạp một file; error là None nếu thành công; inserted: số dòng mới, phần còn lại là cập nhật
Outcome = namedtuple("Outcome", "error raw result inserted", defaults=[None])


def _orders(channel, reader):
    return Source(reader, lambda raw, products: transform.transform_orders(raw, channel, products), load.load_orders, "fact_orders", True)


# Nhận loại file theo tên. Hai bảng danh mục đứng đầu vì phải có sản phẩm trước rồi mới nạp được đơn.
SOURCES = {
    "san_pham_goc": Source(extract.read_csv, lambda raw, _: transform.transform_products(raw), load.load_plain("dim_product"), "dim_product", False),
    "gia_doi_thu": Source(extract.read_csv, lambda raw, _: transform.transform_competitor_prices(raw),
                          load.load_plain("fact_competitor_price"), "fact_competitor_price", False),
    "tiktok_orders": _orders("TikTok Shop", extract.read_tiktok),
    "shopee_orders": _orders("Shopee", extract.read_shopee),
    "pos_log": _orders("Cua hang", extract.read_pos),
    "affiliate_orders": _orders("Affiliate", extract.read_affiliate),
    "b2b_orders": _orders("B2B", extract.read_b2b),
    "nhap_hang": Source(extract.read_purchases, transform.transform_purchases, load.load_dated("fact_cogs"), "fact_cogs", True),
    "ads_cost": Source(extract.read_csv, lambda raw, _: transform.transform_ads(raw, CHANNEL_NAMES), load.load_dated("fact_ads"), "fact_ads", True),
    "fixed_cost": Source(extract.read_csv, lambda raw, _: transform.transform_fixed_cost(raw, CHANNEL_NAMES),
                         load.load_fixed_cost, "fact_fixed_cost", True),
}
MASTER = ("san_pham_goc", "gia_doi_thu")


def source_name(path):
    return next((name for name in SOURCES if name in path.name.lower()), None)


def find_files(root):
    """File danh mục trước, sau đó theo thư mục tháng để trạng thái mới ghi đè trạng thái cũ."""
    files = [p for p in root.rglob("*") if p.is_file() and not p.name.startswith((".", "~$")) and source_name(p)]
    return sorted(files, key=lambda p: (source_name(p) not in MASTER, str(p.parent), p.name))


def new_batch_id():
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def file_hash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _describe(error):
    return f"Thiếu trường {error}" if isinstance(error, KeyError) else f"{type(error).__name__}: {error}"


def preview_file(path, products, key):
    """Chạy Extract và Transform, không ghi gì vào kho."""
    try:
        source = SOURCES[key]
        raw = source.read(path)
        return Outcome(None, raw, source.clean(raw, products))
    except Exception as e:
        return Outcome(_describe(e), [], None)


def process_file(conn, path, root, batch_id, key=None):
    """Nạp một file, trả về Outcome. key: loại nguồn, bỏ trống thì nhận theo tên file.

    Mỗi file là một transaction: lỗi giữa chừng thì không dòng nào của file đó được ghi.
    """
    name = str(path.relative_to(root))
    run_id = load.start_run(conn, batch_id, name, file_hash(path))
    try:
        source = SOURCES[key or source_name(path)]
        load.lock(conn)
        raw = source.read(path)
        result = source.clean(raw, load.get_products(conn))
        rows = [{"source_file": name, **r} for r in result.rows] if source.has_source else result.rows
        with conn.cursor() as cur:
            before = load.count(cur, source.table)
            load.load_partners(cur, result.partners)
            source.save(cur, rows)
            inserted = load.count(cur, source.table) - before
            load.finish_run(cur, run_id, len(raw), result)
        conn.commit()
    except Exception as e:
        conn.rollback()
        load.fail_run(conn, run_id, _describe(e))
        log.exception("%s: THẤT BẠI", name)
        return Outcome(_describe(e), [], None)
    finally:
        load.unlock(conn)
    log.info("%-32s đọc %5d | nạp %5d | trùng %3d | sửa %3d | loại %3d", name, len(raw), len(result.rows),
             result.count("DEDUPLICATED"), result.count("FIXED"), result.count("REJECTED"))
    return Outcome(None, raw, result, inserted)


def run(conn, root, only=None):
    """Nạp mọi file trong root. only: chỉ nạp thư mục tháng này (file danh mục luôn được nạp)."""
    files = [p for p in find_files(root) if not only or source_name(p) in MASTER or only in p.relative_to(root).parts]
    if not any(source_name(p) not in MASTER for p in files):
        raise SystemExit(f"Không tìm thấy file dữ liệu nào trong {root}" + (f" cho {only}" if only else ""))
    return _run_files(conn, files, root)


def run_master(conn, root):
    """Chỉ nạp danh mục (sản phẩm, giá đối thủ) để sẵn sàng nhận đơn hàng."""
    return _run_files(conn, [p for p in find_files(root) if source_name(p) in MASTER], root)


def _run_files(conn, files, root):
    batch_id = new_batch_id()
    ok = sum([process_file(conn, p, root, batch_id).error is None for p in files])
    log.info("Xong batch %s: %d/%d file thành công", batch_id, ok, len(files))
    return ok == len(files)


def watch(connect, inbox, interval=3, settle_seconds=3):
    """Cứ `interval` giây quét inbox một lần, có file mới thì nạp."""
    log.info("Đang theo dõi %s", inbox)
    conn = connect()
    since = load.warehouse_since(conn)
    conn.close()
    # File có từ trước lần xóa dữ liệu gần nhất thì bỏ qua, nếu không khởi động lại là kho vừa xóa lại đầy
    old = {p: p.stat() for p in find_files(inbox)}
    old = {p: s.st_mtime for p, s in old.items() if max(s.st_mtime, s.st_ctime) < since}
    if old:
        log.info("Bỏ qua %d file có trong inbox từ trước lần xóa dữ liệu gần nhất", len(old))
    seen = dict(old)  # đường dẫn -> thời điểm sửa file; mỗi phiên bản file chỉ xét một lần, kể cả khi file hỏng
    while True:
        files = {p: p.stat().st_mtime for p in find_files(inbox)}
        seen = {p: mtime for p, mtime in seen.items() if p in files}
        new = [p for p, mtime in files.items() if seen.get(p) != mtime]
        # Có file đang chép dở thì đợi cả lô, để các tháng được nạp đúng thứ tự
        if new and all(time.time() - files[p] >= settle_seconds for p in new):
            conn, batch_id = connect(), new_batch_id()
            try:
                for path in new:
                    if not load.is_loaded(conn, file_hash(path)):
                        process_file(conn, path, inbox, batch_id)
                    seen[path] = files[path]
            finally:
                conn.close()
        time.sleep(interval)
