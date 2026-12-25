"""Đối chiếu warehouse với tests/dap_an.xlsx (chỉ đọc, không nạp đáp án vào MySQL)."""
from collections import Counter

from openpyxl import load_workbook

EXPECTED_ORDER_LINES = 9226  # 9.319 dòng gốc - 48 sai ngày - 45 số lượng âm
COLUMNS = {  # cột trong v_pnl_channel -> cột trong sheet ket_qua
    "completed_orders": "so_don", "revenue": "doanh_thu", "cogs": "gia_von", "platform_fee": "tong_phi", "commission": "hoa_hong",
    "gross_profit": "lai_gop", "ads_cost": "quang_cao", "fixed_cost": "chi_phi_co_dinh", "net_profit": "lai_cuoi",
}


def _sheet(wb, name):
    rows = wb[name].iter_rows(values_only=True)
    header = next(rows)
    return [dict(zip(header, r)) for r in rows]


def verify(conn, answer_file):
    wb = load_workbook(answer_file, data_only=True)
    ok = True

    def check(label, actual, expected, tolerance=0):
        nonlocal ok
        passed = abs(actual - expected) <= tolerance
        ok &= passed
        print(f"[{'ĐÚNG' if passed else ' SAI'}] {label}: {actual:,.0f} (đáp án {expected:,.0f})")

    with conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM fact_orders")
        check("Số dòng fact_orders", cur.fetchone()[0], EXPECTED_ORDER_LINES)

        cur.execute(f"SELECT channel, {', '.join(COLUMNS)} FROM v_pnl_channel")
        actual = {row[0]: dict(zip(COLUMNS, row[1:])) for row in cur}
        for expected in _sheet(wb, "ket_qua"):
            for column, answer in COLUMNS.items():
                # sai số 1 đồng do làm tròn giá vốn bình quân
                check(f"{expected['kenh']} / {column}", actual.get(expected["kenh"], {}).get(column, 0), expected[answer], tolerance=1)

        cur.execute("SELECT SUBSTRING_INDEX(source_file, '/', -1), error_type, record_id, sku FROM v_data_quality")
        found = Counter((file, kind, record_id, sku) for file, kind, record_id, sku in cur)

    planted = Counter((r["file"], r["loai_loi"], str(r["ma_ban_ghi"]), r["sku"]) for r in _sheet(wb, "danh_sach_loi"))
    for kind in sorted({k[1] for k in planted | found}):
        check(f"Lỗi {kind}", sum(n for k, n in found.items() if k[1] == kind), sum(n for k, n in planted.items() if k[1] == kind))
    for label, diff in (("Bỏ sót", planted - found), ("Bắt thừa", found - planted)):
        ok &= not diff
        print(f"[{'ĐÚNG' if not diff else ' SAI'}] {label}: {sum(diff.values())} lỗi", *list(diff)[:10], sep="\n   " if diff else "")
    print("\nKẾT QUẢ:", "KHỚP HOÀN TOÀN" if ok else "CÓ SAI LỆCH")
    return ok

