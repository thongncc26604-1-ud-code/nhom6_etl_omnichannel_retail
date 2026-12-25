-- View cho BI. Mọi view đều cộng từng bảng fact trước rồi mới nối, để chi phí không bị nhân lên.
SET NAMES utf8mb4;

-- Giá vốn bình quân 1 món = tổng tiền nhập / tổng số lượng nhập, tính trên mọi phiếu nhập
CREATE OR REPLACE VIEW v_product_cost AS
SELECT sku, SUM(quantity) AS qty_purchased, SUM(amount) AS amount_purchased,
       SUM(amount) / SUM(quantity) AS avg_unit_cost
FROM fact_cogs
GROUP BY sku;

-- Từng dòng đơn, đã gắn sản phẩm và các khoản được tính vào lãi
CREATE OR REPLACE VIEW v_order_lines AS
SELECT o.channel, o.order_id, o.sku, o.order_datetime, o.date_key, d.month_key, o.status, o.platform, o.partner_id,
       p.product_name, p.group_code, p.category, p.gender, o.quantity,
       IF(o.status = 'COMPLETED', o.line_amount, 0)                  AS revenue,
       -- nhân trước, chia sau để không mất số lẻ; mã hàng chưa có phiếu nhập thì tạm dùng giá vốn tham khảo
       IF(o.status = 'COMPLETED',
          COALESCE(o.quantity * c.amount_purchased / c.qty_purchased, o.quantity * p.reference_cost), 0) AS cogs,
       IF(o.status IN ('COMPLETED','RETURNED'), o.fee_total, 0)      AS platform_fee,
       IF(o.status = 'COMPLETED', o.commission, 0)                   AS commission
FROM fact_orders o
JOIN dim_date d        ON d.date_key = o.date_key
JOIN dim_product p     ON p.sku = o.sku
LEFT JOIN v_product_cost c ON c.sku = o.sku;

-- Doanh thu theo kênh, theo ngày
CREATE OR REPLACE VIEW v_sales_daily AS
SELECT date_key, month_key, channel,
       COUNT(DISTINCT IF(status = 'COMPLETED', order_id, NULL)) AS completed_orders,
       COUNT(DISTINCT IF(status = 'CANCELLED', order_id, NULL)) AS cancelled_orders,
       COUNT(DISTINCT IF(status = 'RETURNED',  order_id, NULL)) AS returned_orders,
       SUM(revenue) AS revenue, SUM(cogs) AS cogs, SUM(platform_fee) AS platform_fee, SUM(commission) AS commission,
       SUM(revenue - cogs - platform_fee - commission) AS gross_profit
FROM v_order_lines
GROUP BY date_key, month_key, channel;

-- Lãi lỗ theo tháng và kênh
CREATE OR REPLACE VIEW v_pnl_monthly AS
WITH s AS (
  SELECT month_key, channel, SUM(completed_orders) AS completed_orders, SUM(revenue) AS revenue, SUM(cogs) AS cogs,
         SUM(platform_fee) AS platform_fee, SUM(commission) AS commission, SUM(gross_profit) AS gross_profit
  FROM v_sales_daily GROUP BY month_key, channel
), a AS (
  SELECT d.month_key, f.channel, SUM(f.cost) AS ads_cost
  FROM fact_ads f JOIN dim_date d ON d.date_key = f.date_key GROUP BY d.month_key, f.channel
), f AS (
  SELECT month_key, channel, SUM(amount) AS fixed_cost FROM fact_fixed_cost GROUP BY month_key, channel
), k AS (  -- giữ cả tháng chỉ có chi phí mà chưa có đơn
  SELECT month_key, channel FROM s UNION SELECT month_key, channel FROM a UNION SELECT month_key, channel FROM f
)
SELECT k.month_key, k.channel,
       COALESCE(s.completed_orders, 0) AS completed_orders,
       COALESCE(s.revenue, 0)          AS revenue,
       COALESCE(s.cogs, 0)             AS cogs,
       COALESCE(s.platform_fee, 0)     AS platform_fee,
       COALESCE(s.commission, 0)       AS commission,
       COALESCE(s.gross_profit, 0)     AS gross_profit,
       COALESCE(a.ads_cost, 0)         AS ads_cost,
       COALESCE(f.fixed_cost, 0)       AS fixed_cost,
       COALESCE(s.gross_profit, 0) - COALESCE(a.ads_cost, 0) - COALESCE(f.fixed_cost, 0) AS net_profit
FROM k
LEFT JOIN s ON s.month_key = k.month_key AND s.channel = k.channel
LEFT JOIN a ON a.month_key = k.month_key AND a.channel = k.channel
LEFT JOIN f ON f.month_key = k.month_key AND f.channel = k.channel;

-- Lãi lỗ theo ngày và kênh, để lọc theo khoảng thời gian bất kỳ.
-- Chi phí cố định ghi theo tháng nên chia đều cho các ngày trong tháng; cộng đủ tháng thì bằng v_pnl_monthly.
CREATE OR REPLACE VIEW v_pnl_daily AS
WITH f AS (
  SELECT d.date_key, c.channel, SUM(c.amount) / DAY(LAST_DAY(d.date_key)) AS fixed_cost
  FROM fact_fixed_cost c JOIN dim_date d ON d.month_key = c.month_key GROUP BY d.date_key, c.channel
), k AS (
  SELECT date_key, channel FROM v_sales_daily UNION SELECT date_key, channel FROM fact_ads UNION SELECT date_key, channel FROM f
)
SELECT k.date_key, k.channel,
       COALESCE(s.completed_orders, 0) AS completed_orders,
       COALESCE(s.revenue, 0)          AS revenue,
       COALESCE(s.cogs, 0)             AS cogs,
       COALESCE(s.platform_fee, 0) + COALESCE(s.commission, 0) AS fees,
       COALESCE(a.cost, 0)             AS ads_cost,
       COALESCE(f.fixed_cost, 0)       AS fixed_cost,
       COALESCE(s.gross_profit, 0) - COALESCE(a.cost, 0) - COALESCE(f.fixed_cost, 0) AS net_profit
FROM k
LEFT JOIN v_sales_daily s ON s.date_key = k.date_key AND s.channel = k.channel
LEFT JOIN fact_ads a      ON a.date_key = k.date_key AND a.channel = k.channel
LEFT JOIN f               ON f.date_key = k.date_key AND f.channel = k.channel;

-- Mỗi ngày thuộc 4 kỳ: năm, quý, tháng và chính ngày đó. Là danh sách chọn của bộ lọc thời gian trên dashboard.
-- Ghi rõ bảng mã, nếu không view báo lỗi collation khi Metabase kết nối bằng bảng mã khác.
CREATE OR REPLACE VIEW v_periods AS
SELECT CONVERT(CONCAT('Năm ', year_num) USING utf8mb4) COLLATE utf8mb4_0900_ai_ci AS period, date_key FROM dim_date
UNION ALL SELECT CONVERT(CONCAT('Quý ', quarter_num, '/', year_num) USING utf8mb4) COLLATE utf8mb4_0900_ai_ci, date_key FROM dim_date
UNION ALL SELECT CONVERT(CONCAT('Tháng ', LPAD(month_num, 2, '0'), '/', year_num) USING utf8mb4) COLLATE utf8mb4_0900_ai_ci, date_key FROM dim_date
UNION ALL SELECT CONVERT(DATE_FORMAT(date_key, 'Vào ngày %d/%m/%Y') USING utf8mb4) COLLATE utf8mb4_0900_ai_ci, date_key FROM dim_date;

-- Lãi lỗ cả kỳ theo kênh
CREATE OR REPLACE VIEW v_pnl_channel AS
SELECT channel, SUM(completed_orders) AS completed_orders, SUM(revenue) AS revenue, SUM(cogs) AS cogs,
       SUM(platform_fee) AS platform_fee, SUM(commission) AS commission, SUM(gross_profit) AS gross_profit,
       SUM(ads_cost) AS ads_cost, SUM(fixed_cost) AS fixed_cost, SUM(net_profit) AS net_profit,
       ROUND(100 * SUM(net_profit) / NULLIF(SUM(revenue), 0), 1) AS net_margin_pct
FROM v_pnl_monthly
GROUP BY channel;

-- Sản phẩm bán chạy: ORDER BY qty_sold DESC LIMIT 10
CREATE OR REPLACE VIEW v_product_sales AS
SELECT sku, product_name, group_code, category, gender,
       SUM(IF(status = 'COMPLETED', quantity, 0)) AS qty_sold,
       SUM(revenue) AS revenue, SUM(revenue - cogs - platform_fee - commission) AS gross_profit
FROM v_order_lines
GROUP BY sku, product_name, group_code, category, gender;

-- Hiệu quả quảng cáo theo tháng: ROAS = doanh thu / chi phí quảng cáo
CREATE OR REPLACE VIEW v_ads_performance AS
SELECT month_key, channel, revenue, ads_cost, ROUND(revenue / ads_cost, 2) AS roas
FROM v_pnl_monthly
WHERE ads_cost > 0;

-- So giá trung bình của shop với đối thủ, theo nhóm hàng
CREATE OR REPLACE VIEW v_price_comparison AS
SELECT c.group_code, p.shop_avg_price, c.competitor, c.median_sale_price AS competitor_price,
       ROUND(100 * (p.shop_avg_price / c.median_sale_price - 1), 1) AS shop_vs_competitor_pct
FROM fact_competitor_price c
JOIN (SELECT group_code, AVG(list_price) AS shop_avg_price FROM dim_product GROUP BY group_code) p
  ON p.group_code = c.group_code;

-- Lỗi dữ liệu của lần nạp thành công gần nhất cho mỗi file (chạy lại không bị đếm đôi).
-- Nhận diện file bằng hash vì file các tháng có thể trùng tên khi chép vào inbox.
CREATE OR REPLACE VIEW v_data_quality AS
SELECT r.source_file, e.error_type, e.action, e.record_id, e.sku, e.detail
FROM etl_errors e
JOIN etl_runs r ON r.run_id = e.run_id
JOIN (SELECT file_hash, MAX(run_id) AS run_id FROM etl_runs WHERE status = 'SUCCESS' GROUP BY file_hash) last_run
  ON last_run.run_id = r.run_id;
