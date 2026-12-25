"""API giả lập ba nguồn bán hàng, dùng để demo connector khi không có tài khoản người bán thật.

Cứ 3 giây sinh một đơn cho mỗi nguồn, khoảng 1/4 số đơn có lỗi. Đơn được tính từ thời gian nên gọi lại vẫn ra như cũ.
"""
import csv
import io
import random
import time
from datetime import datetime
from pathlib import Path

from flask import Flask, Response, jsonify, request

from .extract import SHOPEE_COLUMNS, read_csv
from .transform import VN_TZ

SECONDS_PER_ORDER = 3
FIRST_WINDOW = 30  # lần gọi đầu chưa có since thì trả đơn của 30 giây gần nhất
ERRORS = ["price", "sku", "date", "quantity", "duplicate"]


def _orders(source, products):
    now = int(time.time())
    try:
        since = int(datetime.fromisoformat(request.args.get("since", "")).timestamp())
    except ValueError:
        since = now - FIRST_WINDOW
    since = max(since, now - 3600)
    for t in range(-(-since // SECONDS_PER_ORDER) * SECONDS_PER_ORDER, now, SECONDS_PER_ORDER):
        rng = random.Random(f"{source}-{t}")
        product = rng.choice(products)
        price, quantity = int(product["gia_ban"]), rng.choice([1, 1, 1, 2, 3])
        error = rng.choice(ERRORS) if rng.random() < 0.25 else None
        order = {"id": str(t), "time": datetime.fromtimestamp(t, VN_TZ), "sku": product["sku"], "name": product["ten_sp"], "price": price,
                 "quantity": quantity, "amount": price * quantity, "error": error, "partner": f"CTV{rng.randint(1, 12):02d}",
                 "platform": rng.choice(["TikTok Shop", "Shopee"])}
        if error == "price":
            order["price"] = None
        if error == "sku":
            order["sku"] = f" {order['sku'].lower()} "
        if error == "quantity":
            order["quantity"] = -quantity
        yield from [order, order] if error == "duplicate" else [order]


def create_app(data_dir):
    app = Flask(__name__)
    products = read_csv(Path(data_dir) / "san_pham_goc.csv")

    @app.get("/affiliate/orders")
    def affiliate():
        def convert(o):
            category, transaction = round(o["amount"] * 0.15), round(o["amount"] * 0.06)
            created = "2026-11-31T10:00:00+07:00" if o["error"] == "date" else o["time"].isoformat()
            return {"order_id": f"AFF-API-{o['id']}", "platform": o["platform"], "created_at": created, "status": "approved",
                    "affiliate": {"id": o["partner"]},
                    "item": {"sku": o["sku"], "quantity": o["quantity"], "unit_price": o["price"], "discount": 0},
                    "commission": {"rate": 0.1, "amount": round(o["amount"] * 0.1)},
                    "platform_fee": {"category": category, "transaction": transaction, "order": 3000, "return_shipping": 0,
                                     "total": category + transaction + 3000}}
        return jsonify(source="affiliate", currency="VND", orders=[convert(o) for o in _orders("affiliate", products)])

    @app.get("/shopee/orders")
    def shopee():
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(SHOPEE_COLUMNS)
        for o in _orders("shopee", products):
            fixed, transaction = round(o["amount"] * 0.165), round(o["amount"] * 0.06)
            row = {"order_id": f"SP-API-{o['id']}", "status": "Hoàn thành", "sku": o["sku"], "quantity": o["quantity"],
                   "unit_price": "" if o["price"] is None else f"{o['price']:,}", "discount": 0,
                   "order_datetime": f"{o['time']:%Y-13-%d %H:%M}" if o["error"] == "date" else f"{o['time']:%Y-%m-%d %H:%M}",
                   "fee_category": f"{fixed:,}", "fee_transaction": f"{transaction:,}", "fee_order": "3,000", "fee_return_ship": 0,
                   "fee_total": f"{fixed + transaction + 3000:,}"}
            writer.writerow([row[field] for field in SHOPEE_COLUMNS.values()])
        return Response(out.getvalue(), mimetype="text/csv")

    @app.get("/pos/log")
    def pos():
        lines = []
        for o in _orders("pos", products):
            when = f"{o['time']:%Y-00-%d %H:%M:%S}" if o["error"] == "date" else f"{o['time']:%Y-%m-%d %H:%M:%S}"
            price = "" if o["price"] is None else f"{o['price']:,}đ".replace(",", ".")
            lines.append(f"[{when}] INFO POS-01 SALE | INV=HD-API-{o['id']} | SKU={o['sku']} | QTY={o['quantity']} | PRICE={price} | DISC=0đ\n")
        return Response("".join(lines), mimetype="text/plain")

    return app
