-- Danh mục đối tác, lấy từ file B2B (XML) và Affiliate (JSON) tháng 9-11/2026. Chạy lại không trùng.
SET NAMES utf8mb4;
INSERT IGNORE INTO dim_partner (partner_id, partner_type, partner_name, tax_code) VALUES
  ('DL01', 'Dai ly', 'Dai ly Demo A', '0000000101'),
  ('DL02', 'Dai ly', 'Dai ly Demo B', '0000000102'),
  ('DL03', 'Dai ly', 'Dai ly Demo C', '0000000103'),
  ('DL04', 'Dai ly', 'Dai ly Demo D', '0000000104'),
  ('DL05', 'Dai ly', 'Dai ly Demo E', '0000000105'),
  ('DL06', 'Dai ly', 'Dai ly Demo F', '0000000106'),
  ('DL07', 'Dai ly', 'Dai ly Demo G', '0000000107'),
  ('DL08', 'Dai ly', 'Dai ly Demo H', '0000000108'),
  ('CTV01', 'KOL', 'CTV01', NULL),
  ('CTV02', 'KOL', 'CTV02', NULL),
  ('CTV03', 'KOL', 'CTV03', NULL),
  ('CTV04', 'KOL', 'CTV04', NULL),
  ('CTV05', 'KOL', 'CTV05', NULL),
  ('CTV06', 'KOL', 'CTV06', NULL),
  ('CTV07', 'KOL', 'CTV07', NULL),
  ('CTV08', 'KOL', 'CTV08', NULL),
  ('CTV09', 'KOL', 'CTV09', NULL),
  ('CTV10', 'KOL', 'CTV10', NULL),
  ('CTV11', 'KOL', 'CTV11', NULL),
  ('CTV12', 'KOL', 'CTV12', NULL);
