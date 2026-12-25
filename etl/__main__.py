"""Công cụ dòng lệnh: python -m etl [init | run | watch | web | mock-api | verify | reset | dashboard]"""
import argparse
import logging
import os
import sys
from pathlib import Path

from . import load, pipeline
from .dashboard import create_dashboard
from .verify import verify


def main():
    parser = argparse.ArgumentParser(prog="etl", description="ETL bán lẻ đa kênh -> MySQL")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init", help="tạo bảng, view và nạp danh mục sản phẩm; chưa nạp đơn hàng")
    p = commands.add_parser("run", help="nạp toàn bộ thư mục dữ liệu (chạy lại không bị trùng)")
    p.add_argument("--only", metavar="THANG", help="chỉ nạp một tháng, ví dụ thang_09")
    commands.add_parser("watch", help="theo dõi inbox, có file mới thì tự nạp")
    commands.add_parser("web", help="giao diện web để nhập dữ liệu và xem từng bước ETL")
    commands.add_parser("mock-api", help="API giả lập sinh đơn liên tục, để demo connector")
    commands.add_parser("verify", help="đối chiếu kết quả với đáp án")
    commands.add_parser("reset", help="XÓA dữ liệu bán hàng và nhật ký trong warehouse để demo lại từ đầu")
    commands.add_parser("dashboard", help="tạo kết nối và dashboard trong Metabase nếu chưa có")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    base = Path(__file__).resolve().parent.parent
    if args.command == "watch":
        pipeline.watch(load.connect, Path(os.environ.get("INBOX_DIR", base / "inbox")))
        return
    if args.command == "dashboard":
        create_dashboard()
        return
    data_dir = Path(os.environ.get("DATA_DIR", base / "data"))
    if args.command == "web":
        from .web import create_app, serve
        serve(create_app(data_dir), 8000)
        return
    if args.command == "mock-api":
        from .mock_api import create_app
        from .web import serve
        serve(create_app(data_dir), 9000)
        return
    conn = load.connect()
    try:
        if args.command == "verify":
            ok = verify(conn, base / "tests" / "dap_an.xlsx")
        else:
            load.init_schema(conn)
            if args.command == "reset":
                load.clear_data(conn)
            if args.command == "run":
                ok = pipeline.run(conn, data_dir, args.only)
            else:
                ok = pipeline.run_master(conn, data_dir)
    finally:
        conn.close()
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
