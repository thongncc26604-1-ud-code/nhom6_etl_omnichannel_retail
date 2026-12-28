# ETL bán lẻ đa kênh (Đề tài 26, Nhóm 6)

Gom dữ liệu bán hàng của một shop quần áo từ 5 kênh, 5 định dạng file, làm sạch rồi nạp vào data warehouse MySQL để làm BI.

```
TikTok Shop (Excel) ─┐
Shopee      (CSV)   ─┤
Cửa hàng    (TXT)   ─┼─► Extract ─► Transform ─► Load ─► MySQL (star schema) ─► View ─► Metabase
Affiliate   (JSON)  ─┤               │                     │
B2B, nhập hàng (XML) ┘               └── etl_errors        └── etl_runs
```

Dữ liệu là giả lập, từ 01/09 đến 30/11/2026.

## Chạy

Cần có Docker (Docker Desktop trên Windows/macOS).

```bash
cp .env.example .env          # rồi đổi mật khẩu trong .env
docker compose up -d --build  # dựng MySQL, tạo bảng, dựng Metabase kèm dashboard
```

- Trang ETL: http://localhost:8000. Tải file, kết nối API và xem từng bước xử lý.

Lúc này kho chưa có đơn hàng nào. Nạp dữ liệu bằng kịch bản demo bên dưới, hoặc nạp thẳng cả 3 tháng:

```bash
docker compose run --rm etl run
docker compose run --rm etl verify   # đối chiếu với đáp án
```

- Dashboard: http://localhost:3000/dashboard/1#refresh=5, đăng nhập bằng `METABASE_EMAIL` và `METABASE_PASSWORD` trong `.env`. Đuôi `#refresh=5` để trang tự làm mới 5 giây một lần.
- Xem dữ liệu: mở http://localhost:8080 (Adminer), server `mysql`, tài khoản trong `.env`.
- Kết nối công cụ BI khác: `localhost:3306`, database `retail_dw`.
- Tắt: `docker compose down`. Thêm `-v` nếu muốn xóa luôn dữ liệu.

## Các lệnh

| Lệnh | Tác dụng |
|---|---|
| `docker compose run --rm etl run` | Nạp lại toàn bộ `data/`, không bị trùng |
| `docker compose run --rm etl run --only thang_09` | Chỉ nạp một tháng |
| `docker compose run --rm etl reset` | Xóa dữ liệu bán hàng và nhật ký để demo lại |
| `docker compose run --rm etl verify` | So số dòng, lãi từng kênh và 379 lỗi cài sẵn với `tests/dap_an.xlsx` |

Dashboard có ba ô lọc:

- **Thời gian:** chọn một hoặc nhiều năm, quý, tháng, ngày; gõ để tìm, ví dụ `11/2026`. Bỏ trống là lấy tất cả.
- **So với:** chọn kỳ thứ hai để so sánh, ví dụ Thời gian là tháng 11, So với là tháng 10.
- **Xem theo:** gộp biểu đồ theo Ngày, Tuần, Tháng, Quý, Năm.

Chi phí cố định ghi theo tháng nên khi lọc theo ngày được chia đều cho các ngày trong tháng. Thẻ về lỗi dữ liệu và file nạp không đổi theo bộ lọc.

Dashboard chỉ được tạo khi chưa có, nên chỉnh sửa trong Metabase không bị ghi đè. Muốn tạo lại bản gốc: xóa dashboard rồi chạy `docker compose up -d`.

Service `watcher` chạy nền và quét `inbox/` 3 giây một lần. Có file mới thì tự nạp, file đã nạp rồi (cùng nội dung) thì bỏ qua. Tên file phải chứa tên gốc, ví dụ `shopee_orders_12.csv`.

## Kịch bản demo lúc báo cáo

### Cách 1: trên web

Mở http://localhost:8000 và dashboard Metabase cạnh nhau. Trang là sơ đồ luồng dữ liệu, bấm vào khối nào thì mở popup của khối đó.

1. Bấm **Xóa dữ liệu** để bắt đầu từ 0.
2. **Tải file:** kéo thả các file trong `data/du_lieu/thang_09`. Hệ thống nhận định dạng và nguồn theo nội dung, kể cả khi file bị đổi tên hoặc đổi đuôi. Bấm **Nạp vào kho**.
3. **Kết nối API:** bật ba API giả lập, đơn mới tự vào kho 10 giây một lần.
4. **Extract, Transform, Load:** xem dữ liệu gốc, từng dòng trước và sau khi làm sạch, bộ quy tắc, số dòng thêm mới hay cập nhật.
5. **MySQL, Metabase:** xem bảng trong kho và số liệu báo cáo.

Mỗi kết nối có nhãn định dạng API trả về (JSON, CSV, TXT, XML, Excel). Bấm khối **MySQL** để xem sơ đồ quan hệ các bảng, đọc thẳng từ MySQL.

Lỡ xóa API giả lập thì bấm **Thêm lại API giả lập** trong popup Kết nối API.

Đơn từ API giả lập không có trong đáp án. Muốn chạy `verify` thì xóa dữ liệu rồi nạp lại đủ 3 tháng.

### Kết nối API thật

Bấm **Thêm API**, điền địa chỉ và API key (gửi trong header `Authorization: Bearer`). `{since}` trong địa chỉ được thay bằng thời điểm lấy dữ liệu lần trước, dạng ISO 8601. API phải trả về dữ liệu cùng cấu trúc với một trong các nguồn đã hỗ trợ; API chính thức của TikTok Shop và Shopee dùng cấu trúc và cách ký riêng nên cần viết thêm phần đọc. API key lưu dạng chữ thường trong bảng `etl_connectors`.

### Cách 2: bằng lệnh

Mở dashboard, để cạnh cửa sổ terminal.

| Bước | Lệnh | Doanh thu (triệu) | Lãi cuối (triệu) | Dòng đơn | Lỗi đã xử lý |
|---|---|---|---|---|---|
| 1. Kho trống | `./demo.sh reset` | 0 | 0 | 0 | 0 |
| 2. Thả tháng 9 | `./demo.sh 09` | 924,0 | 87,4 | 3.033 | 127 |
| 3. Thả tháng 10 | `./demo.sh 10` | 1.867,5 | 180,3 | 6.123 | 253 |
| 4. Thả tháng 11 | `./demo.sh 11` | 2.892,8 | 286,0 | 9.226 | 379 |
| 5. Đối chiếu | `docker compose run --rm etl verify` | | | | |

Số trên dashboard đổi sau khoảng 10 giây. Muốn chạy tự động cả 4 bước đầu: `./demo.sh auto`.

`reset` xóa toàn bộ dữ liệu bán hàng trong kho (file nguồn trong `data/` vẫn còn). Trên Windows, chạy `demo.sh` bằng Git Bash, hoặc chép tay thư mục `data/du_lieu/thang_09` vào `inbox/`.

## ETL xử lý gì

| Lỗi | Cách xử lý | Số lỗi |
|---|---|---|
| `TRUNG_DONG` dòng lặp | Giữ 1 dòng | 130 |
| `THIEU_GIA` trống đơn giá | Điền giá bán từ `dim_product`, B2B dùng giá sỉ | 75 |
| `SKU_SAI_DINH_DANG` | Viết hoa, bỏ khoảng trắng | 75 |
| `NGAY_SAI` ngày không có thật | Bỏ dòng, ghi log | 48 |
| `SO_LUONG_AM` | Bỏ dòng, ghi log | 45 |
| `DONG_HONG` dòng log bị cụt | Bỏ dòng, ghi log | 6 |
| `DU_LIEU_SAI` SKU, kênh hoặc trạng thái lạ, số không đọc được | Bỏ dòng, ghi log | 0 |

- **Chạy lại không trùng:** upsert theo khóa kênh + mã đơn + SKU.
- **Đối tác:** gặp KOL hoặc đại lý mới trong đơn thì tự thêm vào `dim_partner`; tên và mã số thuế đại lý lấy từ file B2B.
- **Trạng thái đơn:** đơn đang giao được ghi đè khi có kết quả; file cũ không kéo đơn đã xong về "đang giao".
- **File hỏng:** mỗi file là một transaction. File lỗi thì không ghi dòng nào, `etl_runs` ghi `FAILED`, các file khác vẫn nạp.

## Cấu trúc

```
etl/extract.py     đọc 5 định dạng
etl/transform.py   chuẩn hóa, bắt lỗi, loại trùng
etl/load.py        tạo bảng, upsert, nhật ký
etl/pipeline.py    ghép E-T-L, theo dõi inbox
etl/verify.py      đối chiếu đáp án
etl/detect.py      tự nhận định dạng và nguồn theo nội dung
etl/connectors.py  gọi API theo chu kỳ
etl/mock_api.py    API giả lập để demo
etl/web.py         trang web (giao diện ở etl/static)
etl/dashboard.py   tự tạo dashboard trong Metabase
demo.sh            kịch bản demo
sql/               schema và view (ETL tự chạy khi khởi động)
docs/SCHEMA.md     sơ đồ và từ điển dữ liệu
data/              dữ liệu nguồn
```

## Chạy trên GitHub Codespaces

Không cần cài gì trên máy. Trên trang repo, bấm **Code**, chọn tab **Codespaces**, bấm **Create codespace on main**. Lần đầu mất vài phút để tải image. Hệ thống tự tạo `.env` với mật khẩu ngẫu nhiên và tự bật; mở các trang trong tab **PORTS**.

- Tắt: vào https://github.com/codespaces, bấm **...** cạnh codespace, chọn **Stop codespace**. Dữ liệu vẫn còn.
- Bật lại: mở codespace đó, các service tự chạy lại. Nếu chưa chạy: `bash .devcontainer/bat.sh`.
- Xong hẳn: chọn **Delete** để không tốn dung lượng lưu trữ. Dữ liệu đã nạp sẽ mất.

Để cổng ở chế độ Private vì trang ETL không có đăng nhập.

## Đưa lên máy chủ

Cài Docker, clone repo, làm như mục Chạy. Mặc định các cổng chỉ mở cho chính máy đó. Muốn máy khác vào được thì đặt `BIND_ADDR=0.0.0.0` và mật khẩu mạnh; Trang ETL không có đăng nhập, ai vào được cũng nạp hoặc xóa được dữ liệu. Trang này cùng Adminer, MySQL và Metabase không nên để mở ra Internet lâu hơn buổi báo cáo.

Muốn nạp vào MySQL có sẵn (từ 8.0.19) thay vì MySQL trong Docker: cài Python 3.13, `pip install -r requirements.txt`, đặt các biến môi trường `MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_DATABASE`, `MYSQL_USER`, `MYSQL_PASSWORD` rồi chạy `python -m etl run`.
