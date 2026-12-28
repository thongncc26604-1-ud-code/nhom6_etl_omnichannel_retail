# Thiết kế data warehouse

Star schema trên MySQL. Kiểu dữ liệu và chú thích từng cột nằm trong [01_schema.sql](../sql/01_schema.sql).

```mermaid
erDiagram
    dim_channel ||--o{ fact_orders : channel
    dim_product ||--o{ fact_orders : sku
    dim_date    ||--o{ fact_orders : date_key
    dim_partner |o..o{ fact_orders : partner_id
    dim_product ||--o{ fact_cogs : sku
    dim_date    ||--o{ fact_cogs : date_key
    dim_channel ||--o{ fact_ads : channel
    dim_date    ||--o{ fact_ads : date_key
    dim_channel ||--o{ fact_fixed_cost : channel
    dim_product }o..o{ fact_competitor_price : group_code
    etl_runs    ||--o{ etl_errors : run_id

    dim_product {
        varchar sku PK
        varchar product_name
        char group_code
        varchar category
        varchar gender
        decimal list_price
        decimal reference_cost
        decimal wholesale_price
    }
    dim_channel {
        varchar channel PK
        varchar channel_type
        varchar source_format
    }
    dim_partner {
        varchar partner_id PK
        varchar partner_type
        varchar partner_name
        varchar tax_code
    }
    dim_date {
        date date_key PK
        char month_key
        tinyint quarter_num
        smallint year_num
        boolean is_weekend
        boolean is_mega_sale
    }
    fact_orders {
        varchar channel PK,FK
        varchar order_id PK
        varchar sku PK,FK
        datetime order_datetime
        date date_key FK
        enum status
        varchar platform
        varchar partner_id
        int quantity
        decimal unit_price
        decimal discount
        decimal line_amount
        decimal fee_total
        decimal commission
        boolean price_imputed
    }
    fact_cogs {
        varchar receipt_id PK
        varchar sku PK,FK
        date date_key FK
        varchar supplier
        int quantity
        decimal unit_cost
        decimal amount
    }
    fact_ads {
        date date_key PK,FK
        varchar channel PK,FK
        decimal cost
    }
    fact_fixed_cost {
        char month_key PK
        varchar channel PK,FK
        varchar item PK
        decimal amount
    }
    fact_competitor_price {
        varchar competitor PK
        char group_code PK
        date collected_date
        decimal median_list_price
        decimal median_sale_price
    }
    etl_runs {
        int run_id PK
        char batch_id
        varchar source_file
        char file_hash
        enum status
        int rows_read
        int rows_loaded
        int rows_rejected
    }
    etl_errors {
        bigint error_id PK
        int run_id FK
        varchar error_type
        enum action
        varchar record_id
        varchar sku
        varchar detail
    }
```

## Mỗi dòng là gì

| Bảng | Một dòng là | Số dòng (đủ 3 tháng) |
|---|---|---|
| `dim_product` | Một mã hàng | 60 |
| `dim_channel` | Một kênh bán | 5 |
| `dim_partner` | Một KOL hoặc đại lý; ETL tự thêm và cập nhật từ file Affiliate, B2B | 20 |
| `dim_date` | Một ngày, đủ mọi ngày của các tháng có dữ liệu | 91 |
| `fact_orders` | Một mã hàng trong một đơn | 9.226 |
| `fact_cogs` | Một mã hàng trong một phiếu nhập | 780 |
| `fact_ads` | Quảng cáo của một kênh trong một ngày | 182 |
| `fact_fixed_cost` | Một khoản chi của một kênh trong một tháng | 57 |
| `fact_competitor_price` | Giá một nhóm hàng của một đối thủ | 43 |
| `etl_runs` | Một lần nạp một file | tăng mỗi lần chạy |
| `etl_errors` | Một lỗi dữ liệu bắt được | 379 mỗi lần nạp đủ |
| `etl_connectors` | Một API được gọi theo chu kỳ | 3 API giả lập, mặc định tắt |

## Vì sao thiết kế như vậy

- **Khóa chính tự nhiên** (kênh + mã đơn + SKU) để upsert nhận ra dòng đã có. Một đơn có nhiều mã hàng nên mã đơn một mình là chưa đủ.
- **Phí và hoa hồng nằm trong `fact_orders`** vì file nguồn ghi chúng theo từng dòng hàng.
- **Giá vốn, quảng cáo, chi phí cố định để bảng riêng** vì khác độ chi tiết với đơn hàng. Nối thẳng vào đơn thì tiền sẽ bị nhân lên nhiều lần; hãy dùng view.
- **`line_amount` chưa phải doanh thu.** Bảng giữ cả đơn hủy và đơn trả, doanh thu chỉ tính `status = 'COMPLETED'`.

## Công thức

| Chỉ số | Cách tính |
|---|---|
| Doanh thu | đơn giá × số lượng − giảm giá, chỉ đơn hoàn thành |
| Giá vốn 1 món | tổng tiền nhập ÷ tổng số lượng nhập của mã hàng, trên mọi phiếu nhập |
| Giá vốn khi chưa có phiếu nhập | tạm dùng `dim_product.reference_cost` |
| Phí sàn | đơn hoàn thành và đơn trả |
| Hoa hồng | chỉ đơn hoàn thành |
| Lãi gộp | doanh thu − giá vốn − phí sàn − hoa hồng |
| Lãi cuối | lãi gộp − quảng cáo − chi phí cố định |

Giá vốn là bình quân cả kỳ, nên khi có thêm phiếu nhập thì lãi các tháng trước cũng đổi nhẹ.

## View cho BI

| View | Dùng cho |
|---|---|
| `v_sales_daily` | Doanh thu, số đơn, lãi gộp theo ngày và kênh |
| `v_pnl_monthly`, `v_pnl_channel` | Lãi lỗ theo tháng, theo kênh |
| `v_periods` | Các năm, quý, tháng, ngày để chọn trong bộ lọc của dashboard |
| `v_pnl_daily` | Lãi lỗ theo ngày, dùng cho bộ lọc thời gian của dashboard. Chi phí cố định của tháng chia đều cho các ngày |
| `v_product_sales` | Top sản phẩm: `ORDER BY qty_sold DESC LIMIT 10` |
| `v_partner_sales` | Doanh thu, hoa hồng theo KOL và đại lý |
| `v_ads_performance` | Doanh thu trên mỗi đồng quảng cáo (ROAS) |
| `v_price_comparison` | So giá shop với Canifa, Yody, Routine |
| `v_data_quality` | Lỗi dữ liệu, không đếm đôi khi chạy lại |
| `v_order_lines`, `v_product_cost` | Chi tiết để tự viết truy vấn khác |
