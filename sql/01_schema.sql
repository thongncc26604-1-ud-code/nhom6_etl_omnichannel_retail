-- Data warehouse cho shop quần áo bán đa kênh (star schema, MySQL 8.4)
-- Tiền: DECIMAL(14,0), đơn vị đồng. Mã đơn, SKU: VARCHAR. Ngày giờ: DATETIME (giờ Việt Nam).
SET NAMES utf8mb4;

-- ========== DIMENSION ==========

CREATE TABLE IF NOT EXISTS dim_product (
  sku              VARCHAR(20)   NOT NULL COMMENT 'Mã hàng, ví dụ WTT-001',
  product_name     VARCHAR(150)  NOT NULL,
  group_code       CHAR(3)       NOT NULL COMMENT '3 chữ đầu của SKU, dùng để so giá đối thủ',
  category         VARCHAR(80)   NOT NULL,
  gender           VARCHAR(10)   NOT NULL COMMENT 'Women / Men',
  list_price       DECIMAL(14,0) NOT NULL COMMENT 'Giá bán lẻ niêm yết',
  reference_cost   DECIMAL(14,0) NOT NULL COMMENT 'Giá vốn tham khảo; tính lãi thì dùng fact_cogs',
  wholesale_price  DECIMAL(14,0) NOT NULL COMMENT 'Giá sỉ cho đại lý B2B',
  updated_at       TIMESTAMP     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (sku),
  KEY ix_product_group (group_code)
) COMMENT 'Sản phẩm';

CREATE TABLE IF NOT EXISTS dim_channel (
  channel          VARCHAR(20)   NOT NULL COMMENT 'Tên kênh, dùng làm khóa ở mọi bảng fact',
  channel_type     VARCHAR(20)   NOT NULL COMMENT 'Online / Offline / Wholesale',
  source_format    VARCHAR(10)   NOT NULL COMMENT 'Định dạng file nguồn',
  PRIMARY KEY (channel)
) COMMENT 'Kênh bán';

CREATE TABLE IF NOT EXISTS dim_date (
  date_key         DATE          NOT NULL,
  day_of_month     TINYINT       NOT NULL,
  month_num        TINYINT       NOT NULL,
  quarter_num      TINYINT       NOT NULL,
  year_num         SMALLINT      NOT NULL,
  month_key        CHAR(7)       NOT NULL COMMENT 'yyyy-mm, khớp với fact_fixed_cost.month_key',
  iso_weekday      TINYINT       NOT NULL COMMENT '1 = thứ Hai ... 7 = Chủ nhật',
  is_weekend       BOOLEAN       NOT NULL,
  is_mega_sale     BOOLEAN       NOT NULL COMMENT 'Ngày đôi 9/9, 10/10, 11/11...',
  PRIMARY KEY (date_key),
  KEY ix_date_month (month_key)
) COMMENT 'Lịch; ETL tự thêm ngày khi có dữ liệu';

-- ========== FACT ==========

-- Độ chi tiết: 1 dòng = 1 mã hàng trong 1 đơn
CREATE TABLE IF NOT EXISTS fact_orders (
  channel          VARCHAR(20)   NOT NULL,
  order_id         VARCHAR(40)   NOT NULL,
  sku              VARCHAR(20)   NOT NULL,
  order_datetime   DATETIME      NOT NULL,
  date_key         DATE GENERATED ALWAYS AS (DATE(order_datetime)) STORED NOT NULL,
  status           ENUM('COMPLETED','CANCELLED','RETURNED','SHIPPING') NOT NULL,
  platform         VARCHAR(20)   NULL COMMENT 'Sàn khách mua (đơn Affiliate vẫn thuộc kênh Affiliate)',
  partner_id       VARCHAR(20)   NULL COMMENT 'KOL (CTVxx) hoặc đại lý (DLxx)',
  quantity         INT           NOT NULL,
  unit_price       DECIMAL(14,0) NOT NULL COMMENT 'B2B là giá sỉ',
  discount         DECIMAL(14,0) NOT NULL DEFAULT 0 COMMENT 'Giảm giá của cả dòng, không nhân số lượng',
  line_amount      DECIMAL(14,0) GENERATED ALWAYS AS (unit_price * quantity - discount) STORED
                   COMMENT 'Thành tiền; chỉ là doanh thu khi status = COMPLETED',
  fee_category     DECIMAL(14,0) NOT NULL DEFAULT 0 COMMENT 'Phí ngành hàng / phí cố định',
  fee_transaction  DECIMAL(14,0) NOT NULL DEFAULT 0 COMMENT 'Phí giao dịch',
  fee_order        DECIMAL(14,0) NOT NULL DEFAULT 0 COMMENT 'Phí mỗi đơn / phí hạ tầng',
  fee_return_ship  DECIMAL(14,0) NOT NULL DEFAULT 0 COMMENT 'Phí ship trả hàng',
  fee_total        DECIMAL(14,0) NOT NULL DEFAULT 0 COMMENT 'Đã gồm 4 phí trên, không cộng thêm',
  commission       DECIMAL(14,0) NOT NULL DEFAULT 0 COMMENT 'Hoa hồng KOL',
  price_imputed    BOOLEAN       NOT NULL DEFAULT FALSE COMMENT 'TRUE nếu file thiếu giá, ETL điền từ dim_product',
  source_file      VARCHAR(255)  NOT NULL,
  loaded_at        TIMESTAMP     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (channel, order_id, sku),
  KEY ix_orders_date (date_key, channel),
  KEY ix_orders_sku (sku, status),
  CONSTRAINT fk_orders_channel FOREIGN KEY (channel)  REFERENCES dim_channel (channel),
  CONSTRAINT fk_orders_sku     FOREIGN KEY (sku)      REFERENCES dim_product (sku),
  CONSTRAINT fk_orders_date    FOREIGN KEY (date_key) REFERENCES dim_date (date_key),
  CONSTRAINT ck_orders_qty     CHECK (quantity > 0)
) COMMENT 'Đơn bán của 5 kênh';

CREATE TABLE IF NOT EXISTS fact_cogs (
  receipt_id       VARCHAR(20)   NOT NULL COMMENT 'Số phiếu nhập',
  sku              VARCHAR(20)   NOT NULL,
  date_key         DATE          NOT NULL,
  supplier         VARCHAR(100)  NOT NULL,
  quantity         INT           NOT NULL,
  unit_cost        DECIMAL(14,0) NOT NULL,
  amount           DECIMAL(14,0) GENERATED ALWAYS AS (quantity * unit_cost) STORED,
  source_file      VARCHAR(255)  NOT NULL,
  loaded_at        TIMESTAMP     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (receipt_id, sku),
  KEY ix_cogs_sku (sku),
  CONSTRAINT fk_cogs_sku  FOREIGN KEY (sku)      REFERENCES dim_product (sku),
  CONSTRAINT fk_cogs_date FOREIGN KEY (date_key) REFERENCES dim_date (date_key),
  CONSTRAINT ck_cogs_qty  CHECK (quantity > 0)
) COMMENT 'Phiếu nhập hàng, dùng tính giá vốn bình quân';

CREATE TABLE IF NOT EXISTS fact_ads (
  date_key         DATE          NOT NULL,
  channel          VARCHAR(20)   NOT NULL,
  cost             DECIMAL(14,0) NOT NULL,
  source_file      VARCHAR(255)  NOT NULL,
  loaded_at        TIMESTAMP     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (date_key, channel),
  CONSTRAINT fk_ads_channel FOREIGN KEY (channel)  REFERENCES dim_channel (channel),
  CONSTRAINT fk_ads_date    FOREIGN KEY (date_key) REFERENCES dim_date (date_key)
) COMMENT 'Chi phí quảng cáo theo ngày và kênh';

CREATE TABLE IF NOT EXISTS fact_fixed_cost (
  month_key        CHAR(7)       NOT NULL COMMENT 'yyyy-mm',
  channel          VARCHAR(20)   NOT NULL,
  item             VARCHAR(100)  NOT NULL COMMENT 'Khoản chi: thuê nhà, lương, bao bì...',
  amount           DECIMAL(14,0) NOT NULL,
  source_file      VARCHAR(255)  NOT NULL,
  loaded_at        TIMESTAMP     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (month_key, channel, item),
  CONSTRAINT fk_fixed_channel FOREIGN KEY (channel) REFERENCES dim_channel (channel)
) COMMENT 'Chi phí cố định theo tháng, đã chia sẵn cho từng kênh';

CREATE TABLE IF NOT EXISTS fact_competitor_price (
  competitor         VARCHAR(50)   NOT NULL,
  group_code         CHAR(3)       NOT NULL,
  collected_date     DATE          NOT NULL COMMENT 'Ngày lấy giá',
  sample_size        INT           NOT NULL COMMENT 'Số mẫu trên trang danh mục',
  median_list_price  DECIMAL(14,0) NOT NULL,
  median_sale_price  DECIMAL(14,0) NOT NULL,
  sample_product     VARCHAR(255)  NULL,
  sample_list_price  DECIMAL(14,0) NULL,
  sample_sale_price  DECIMAL(14,0) NULL,
  url                VARCHAR(500)  NULL,
  loaded_at          TIMESTAMP     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (competitor, group_code)
) COMMENT 'Giá Canifa, Yody, Routine theo nhóm hàng';

-- ========== NHẬT KÝ ETL ==========

CREATE TABLE IF NOT EXISTS etl_runs (
  run_id           INT           NOT NULL AUTO_INCREMENT,
  batch_id         CHAR(15)      NOT NULL COMMENT 'Các file nạp trong cùng một lần chạy có chung batch_id',
  source_file      VARCHAR(255)  NOT NULL,
  file_hash        CHAR(64)      NOT NULL COMMENT 'SHA-256, để chế độ watch không nạp lại file cũ',
  status           ENUM('RUNNING','SUCCESS','FAILED') NOT NULL,
  rows_read        INT           NOT NULL DEFAULT 0,
  rows_loaded      INT           NOT NULL DEFAULT 0 COMMENT 'Số dòng sạch gửi vào bảng đích',
  rows_duplicated  INT           NOT NULL DEFAULT 0,
  rows_fixed       INT           NOT NULL DEFAULT 0 COMMENT 'Dòng được sửa: điền giá, chuẩn hóa SKU',
  rows_rejected    INT           NOT NULL DEFAULT 0,
  message          TEXT          NULL,
  started_at       TIMESTAMP     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  finished_at      TIMESTAMP     NULL,
  PRIMARY KEY (run_id),
  KEY ix_runs_hash (file_hash, status)
) COMMENT 'Mỗi dòng là một lần nạp một file';

CREATE TABLE IF NOT EXISTS etl_errors (
  error_id         BIGINT        NOT NULL AUTO_INCREMENT,
  run_id           INT           NOT NULL,
  error_type       VARCHAR(30)   NOT NULL COMMENT 'TRUNG_DONG, THIEU_GIA, SKU_SAI_DINH_DANG, NGAY_SAI, SO_LUONG_AM, DONG_HONG, DU_LIEU_SAI',
  action           ENUM('FIXED','REJECTED','DEDUPLICATED') NOT NULL,
  record_id        VARCHAR(40)   NULL COMMENT 'Mã đơn, số phiếu hoặc ngày',
  sku              VARCHAR(40)   NULL,
  detail           VARCHAR(500)  NULL COMMENT 'Giá trị gốc bị lỗi',
  PRIMARY KEY (error_id),
  KEY ix_errors_type (error_type),
  CONSTRAINT fk_errors_run FOREIGN KEY (run_id) REFERENCES etl_runs (run_id) ON DELETE CASCADE
) COMMENT 'Từng lỗi dữ liệu mà ETL bắt được';

CREATE TABLE IF NOT EXISTS etl_connectors (
  connector_id     INT           NOT NULL AUTO_INCREMENT,
  name             VARCHAR(80)   NOT NULL,
  url              VARCHAR(1000) NOT NULL COMMENT 'Chuỗi {since} được thay bằng thời điểm lấy dữ liệu lần trước',
  api_key          VARCHAR(500)  NULL COMMENT 'Gửi trong header Authorization: Bearer',
  source_key       VARCHAR(30)   NULL COMMENT 'Nguồn nhận ra từ dữ liệu API trả về, ví dụ shopee_orders',
  data_format      VARCHAR(10)   NULL COMMENT 'Định dạng API trả về: JSON, CSV, TXT, XML, Excel',
  interval_seconds INT           NOT NULL DEFAULT 10,
  enabled          BOOLEAN       NOT NULL DEFAULT FALSE,
  since_ts         BIGINT        NULL COMMENT 'Giây Unix, lần nạp thành công gần nhất',
  last_run_ts      BIGINT        NULL,
  last_ok          BOOLEAN       NULL,
  last_message     VARCHAR(255)  NULL,
  PRIMARY KEY (connector_id)
) COMMENT 'Các API được gọi theo chu kỳ';
