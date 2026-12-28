-- Data warehouse cho shop quần áo bán đa kênh (star schema, MySQL 8.4)
-- Tiền: DECIMAL(14,0), đơn vị đồng. Mã đơn, SKU: VARCHAR. Ngày giờ: DATETIME (giờ Việt Nam).
SET NAMES utf8mb4;

-- ========== DIMENSION ==========

CREATE TABLE IF NOT EXISTS dim_product (
  sku              VARCHAR(20)   NOT NULL COMMENT 'Mã hàng, ví dụ WTT-001',
  product_name     VARCHAR(150)  NOT NULL COMMENT 'Tên sản phẩm',
  group_code       CHAR(3)       NOT NULL COMMENT '3 chữ đầu của SKU, dùng để so giá đối thủ',
  category         VARCHAR(80)   NOT NULL COMMENT 'Danh mục hàng',
  gender           VARCHAR(10)   NOT NULL COMMENT 'Women / Men',
  list_price       DECIMAL(14,0) NOT NULL COMMENT 'Giá bán lẻ niêm yết',
  reference_cost   DECIMAL(14,0) NOT NULL COMMENT 'Giá vốn tham khảo; tính lãi thì dùng fact_cogs',
  wholesale_price  DECIMAL(14,0) NOT NULL COMMENT 'Giá sỉ cho đại lý B2B',
  updated_at       TIMESTAMP     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT 'Thời điểm cập nhật dòng gần nhất',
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
  date_key         DATE          NOT NULL COMMENT 'Ngày, khóa của bảng lịch',
  day_of_month     TINYINT       NOT NULL COMMENT 'Ngày trong tháng (1-31)',
  month_num        TINYINT       NOT NULL COMMENT 'Tháng (1-12)',
  quarter_num      TINYINT       NOT NULL COMMENT 'Quý (1-4)',
  year_num         SMALLINT      NOT NULL COMMENT 'Năm',
  month_key        CHAR(7)       NOT NULL COMMENT 'yyyy-mm, khớp với fact_fixed_cost.month_key',
  iso_weekday      TINYINT       NOT NULL COMMENT '1 = thứ Hai ... 7 = Chủ nhật',
  is_weekend       BOOLEAN       NOT NULL COMMENT 'TRUE nếu là thứ Bảy hoặc Chủ nhật',
  is_mega_sale     BOOLEAN       NOT NULL COMMENT 'Ngày đôi 9/9, 10/10, 11/11...',
  PRIMARY KEY (date_key),
  KEY ix_date_month (month_key)
) COMMENT 'Lịch; ETL tự thêm ngày khi có dữ liệu';

CREATE TABLE IF NOT EXISTS dim_partner (
  partner_id       VARCHAR(20)   NOT NULL COMMENT 'Mã KOL (CTVxx) hoặc đại lý (DLxx), khớp fact_orders.partner_id',
  partner_type     VARCHAR(10)   NOT NULL COMMENT 'KOL / Dai ly',
  partner_name     VARCHAR(150)  NOT NULL COMMENT 'Tên đối tác; KOL chưa có tên trong file nguồn nên để mã',
  tax_code         VARCHAR(20)   NULL COMMENT 'Mã số thuế của đại lý (dữ liệu giả lập)',
  PRIMARY KEY (partner_id)
) COMMENT 'Đối tác: KOL affiliate và đại lý B2B';

-- ========== FACT ==========

-- Độ chi tiết: 1 dòng = 1 mã hàng trong 1 đơn
CREATE TABLE IF NOT EXISTS fact_orders (
  channel          VARCHAR(20)   NOT NULL COMMENT 'Kênh bán, nối dim_channel',
  order_id         VARCHAR(40)   NOT NULL COMMENT 'Mã đơn hàng theo từng kênh',
  sku              VARCHAR(20)   NOT NULL COMMENT 'Mã hàng, nối dim_product',
  order_datetime   DATETIME      NOT NULL COMMENT 'Ngày giờ đặt hàng (giờ Việt Nam)',
  date_key         DATE GENERATED ALWAYS AS (DATE(order_datetime)) STORED NOT NULL COMMENT 'Ngày đặt hàng, tự tính từ order_datetime',
  status           ENUM('COMPLETED','CANCELLED','RETURNED','SHIPPING') NOT NULL COMMENT 'Trạng thái: hoàn thành, hủy, trả hàng, đang giao',
  platform         VARCHAR(20)   NULL COMMENT 'Sàn khách mua (đơn Affiliate vẫn thuộc kênh Affiliate)',
  partner_id       VARCHAR(20)   NULL COMMENT 'KOL (CTVxx) hoặc đại lý (DLxx)',
  quantity         INT           NOT NULL COMMENT 'Số lượng của mã hàng trong đơn',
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
  source_file      VARCHAR(255)  NOT NULL COMMENT 'File nguồn của dòng dữ liệu',
  loaded_at        TIMESTAMP     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT 'Thời điểm nạp hoặc cập nhật',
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
  sku              VARCHAR(20)   NOT NULL COMMENT 'Mã hàng được nhập, nối dim_product',
  date_key         DATE          NOT NULL COMMENT 'Ngày nhập hàng',
  supplier         VARCHAR(100)  NOT NULL COMMENT 'Tên nhà cung cấp',
  quantity         INT           NOT NULL COMMENT 'Số lượng nhập',
  unit_cost        DECIMAL(14,0) NOT NULL COMMENT 'Giá nhập 1 món',
  amount           DECIMAL(14,0) GENERATED ALWAYS AS (quantity * unit_cost) STORED COMMENT 'Tiền nhập = số lượng x giá nhập',
  source_file      VARCHAR(255)  NOT NULL COMMENT 'File nguồn của dòng dữ liệu',
  loaded_at        TIMESTAMP     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT 'Thời điểm nạp hoặc cập nhật',
  PRIMARY KEY (receipt_id, sku),
  KEY ix_cogs_sku (sku),
  CONSTRAINT fk_cogs_sku  FOREIGN KEY (sku)      REFERENCES dim_product (sku),
  CONSTRAINT fk_cogs_date FOREIGN KEY (date_key) REFERENCES dim_date (date_key),
  CONSTRAINT ck_cogs_qty  CHECK (quantity > 0)
) COMMENT 'Phiếu nhập hàng, dùng tính giá vốn bình quân';

CREATE TABLE IF NOT EXISTS fact_ads (
  date_key         DATE          NOT NULL COMMENT 'Ngày chạy quảng cáo',
  channel          VARCHAR(20)   NOT NULL COMMENT 'Kênh được quảng cáo',
  cost             DECIMAL(14,0) NOT NULL COMMENT 'Chi phí quảng cáo trong ngày',
  source_file      VARCHAR(255)  NOT NULL COMMENT 'File nguồn của dòng dữ liệu',
  loaded_at        TIMESTAMP     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT 'Thời điểm nạp hoặc cập nhật',
  PRIMARY KEY (date_key, channel),
  CONSTRAINT fk_ads_channel FOREIGN KEY (channel)  REFERENCES dim_channel (channel),
  CONSTRAINT fk_ads_date    FOREIGN KEY (date_key) REFERENCES dim_date (date_key)
) COMMENT 'Chi phí quảng cáo theo ngày và kênh';

CREATE TABLE IF NOT EXISTS fact_fixed_cost (
  month_key        CHAR(7)       NOT NULL COMMENT 'yyyy-mm',
  channel          VARCHAR(20)   NOT NULL COMMENT 'Kênh chịu chi phí',
  item             VARCHAR(100)  NOT NULL COMMENT 'Khoản chi: thuê nhà, lương, bao bì...',
  amount           DECIMAL(14,0) NOT NULL COMMENT 'Số tiền trong tháng',
  source_file      VARCHAR(255)  NOT NULL COMMENT 'File nguồn của dòng dữ liệu',
  loaded_at        TIMESTAMP     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT 'Thời điểm nạp hoặc cập nhật',
  PRIMARY KEY (month_key, channel, item),
  CONSTRAINT fk_fixed_channel FOREIGN KEY (channel) REFERENCES dim_channel (channel)
) COMMENT 'Chi phí cố định theo tháng, đã chia sẵn cho từng kênh';

CREATE TABLE IF NOT EXISTS fact_competitor_price (
  competitor         VARCHAR(50)   NOT NULL COMMENT 'Tên đối thủ',
  group_code         CHAR(3)       NOT NULL COMMENT 'Nhóm hàng, khớp dim_product.group_code',
  collected_date     DATE          NOT NULL COMMENT 'Ngày lấy giá',
  sample_size        INT           NOT NULL COMMENT 'Số mẫu trên trang danh mục',
  median_list_price  DECIMAL(14,0) NOT NULL COMMENT 'Trung vị giá niêm yết của đối thủ',
  median_sale_price  DECIMAL(14,0) NOT NULL COMMENT 'Trung vị giá đang bán của đối thủ',
  sample_product     VARCHAR(255)  NULL COMMENT 'Tên sản phẩm đại diện',
  sample_list_price  DECIMAL(14,0) NULL COMMENT 'Giá niêm yết của sản phẩm đại diện',
  sample_sale_price  DECIMAL(14,0) NULL COMMENT 'Giá đang bán của sản phẩm đại diện',
  url                VARCHAR(500)  NULL COMMENT 'Đường dẫn sản phẩm đại diện',
  loaded_at          TIMESTAMP     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT 'Thời điểm nạp hoặc cập nhật',
  PRIMARY KEY (competitor, group_code, collected_date)
) COMMENT 'Giá Canifa, Yody, Routine theo nhóm hàng';

-- ========== NHẬT KÝ ETL ==========

CREATE TABLE IF NOT EXISTS etl_runs (
  run_id           INT           NOT NULL AUTO_INCREMENT COMMENT 'Số thứ tự lần nạp',
  batch_id         CHAR(15)      NOT NULL COMMENT 'Các file nạp trong cùng một lần chạy có chung batch_id',
  source_file      VARCHAR(255)  NOT NULL COMMENT 'File được nạp',
  file_hash        CHAR(64)      NOT NULL COMMENT 'SHA-256, để chế độ watch không nạp lại file cũ',
  status           ENUM('RUNNING','SUCCESS','FAILED') NOT NULL COMMENT 'Kết quả: đang chạy, thành công, thất bại',
  rows_read        INT           NOT NULL DEFAULT 0 COMMENT 'Số dòng đọc được',
  rows_loaded      INT           NOT NULL DEFAULT 0 COMMENT 'Số dòng sạch gửi vào bảng đích',
  rows_duplicated  INT           NOT NULL DEFAULT 0 COMMENT 'Số dòng trùng đã bỏ',
  rows_fixed       INT           NOT NULL DEFAULT 0 COMMENT 'Dòng được sửa: điền giá, chuẩn hóa SKU',
  rows_rejected    INT           NOT NULL DEFAULT 0 COMMENT 'Số dòng lỗi đã loại',
  message          TEXT          NULL COMMENT 'Thông báo lỗi nếu thất bại',
  started_at       TIMESTAMP     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT 'Thời điểm bắt đầu',
  finished_at      TIMESTAMP     NULL COMMENT 'Thời điểm kết thúc',
  PRIMARY KEY (run_id),
  KEY ix_runs_hash (file_hash, status)
) COMMENT 'Mỗi dòng là một lần nạp một file';

CREATE TABLE IF NOT EXISTS etl_errors (
  error_id         BIGINT        NOT NULL AUTO_INCREMENT COMMENT 'Số thứ tự lỗi',
  run_id           INT           NOT NULL COMMENT 'Lần nạp phát hiện lỗi, nối etl_runs',
  error_type       VARCHAR(30)   NOT NULL COMMENT 'TRUNG_DONG, THIEU_GIA, SKU_SAI_DINH_DANG, NGAY_SAI, SO_LUONG_AM, DONG_HONG, DU_LIEU_SAI',
  action           ENUM('FIXED','REJECTED','DEDUPLICATED') NOT NULL COMMENT 'Cách xử lý: sửa, loại, bỏ trùng',
  record_id        VARCHAR(40)   NULL COMMENT 'Mã đơn, số phiếu hoặc ngày',
  sku              VARCHAR(40)   NULL COMMENT 'Mã hàng của dòng lỗi',
  detail           VARCHAR(500)  NULL COMMENT 'Giá trị gốc bị lỗi',
  PRIMARY KEY (error_id),
  KEY ix_errors_type (error_type),
  CONSTRAINT fk_errors_run FOREIGN KEY (run_id) REFERENCES etl_runs (run_id) ON DELETE CASCADE
) COMMENT 'Từng lỗi dữ liệu mà ETL bắt được';

CREATE TABLE IF NOT EXISTS etl_connectors (
  connector_id     INT           NOT NULL AUTO_INCREMENT COMMENT 'Số thứ tự kết nối',
  name             VARCHAR(80)   NOT NULL COMMENT 'Tên kết nối',
  url              VARCHAR(1000) NOT NULL COMMENT 'Chuỗi {since} được thay bằng thời điểm lấy dữ liệu lần trước',
  api_key          VARCHAR(500)  NULL COMMENT 'Gửi trong header Authorization: Bearer',
  source_key       VARCHAR(30)   NULL COMMENT 'Nguồn nhận ra từ dữ liệu API trả về, ví dụ shopee_orders',
  data_format      VARCHAR(10)   NULL COMMENT 'Định dạng API trả về: JSON, CSV, TXT, XML, Excel',
  interval_seconds INT           NOT NULL DEFAULT 10 COMMENT 'Chu kỳ gọi API (giây)',
  enabled          BOOLEAN       NOT NULL DEFAULT FALSE COMMENT 'TRUE nếu đang bật',
  since_ts         BIGINT        NULL COMMENT 'Giây Unix, lần nạp thành công gần nhất',
  last_run_ts      BIGINT        NULL COMMENT 'Giây Unix, lần gọi gần nhất',
  last_ok          BOOLEAN       NULL COMMENT 'Lần gọi gần nhất có thành công không',
  last_message     VARCHAR(255)  NULL COMMENT 'Thông báo của lần gọi gần nhất',
  PRIMARY KEY (connector_id)
) COMMENT 'Các API được gọi theo chu kỳ';
