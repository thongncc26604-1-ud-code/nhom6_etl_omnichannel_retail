-- Truy vấn BI mẫu cho các câu hỏi kinh doanh
-- 1. Doanh thu theo kênh theo tháng
SELECT month_key, channel, revenue FROM v_pnl_monthly ORDER BY month_key, channel;
-- 2. Lãi gộp và lãi cuối theo kênh
SELECT channel, revenue, gross_profit, net_profit, net_margin_pct FROM v_pnl_channel ORDER BY net_profit DESC;
-- 3. Top 10 sản phẩm bán chạy
SELECT sku, product_name, qty_sold, revenue, gross_profit FROM v_product_sales ORDER BY qty_sold DESC, revenue DESC LIMIT 10;
-- 4. Hiệu quả quảng cáo
SELECT month_key, channel, revenue, ads_cost, roas FROM v_ads_performance ORDER BY month_key, channel;
-- 5. Top 10 đối tác theo doanh thu
SELECT partner_id, partner_type, partner_name, SUM(revenue) AS revenue, SUM(commission) AS commission FROM v_partner_sales GROUP BY partner_id, partner_type, partner_name ORDER BY revenue DESC LIMIT 10;
-- 6. So giá niêm yết với đối thủ
SELECT * FROM v_price_comparison ORDER BY group_code, competitor;
