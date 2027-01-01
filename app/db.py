import sqlite3
import json
import threading
from contextlib import contextmanager
from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE IF NOT EXISTS branches (id INTEGER PRIMARY KEY, name TEXT);

CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY, user_name TEXT, given_name TEXT, mobile TEXT, email TEXT, is_active INTEGER DEFAULT 1
);

CREATE TABLE IF NOT EXISTS customers (
  id INTEGER PRIMARY KEY, code TEXT, name TEXT, gender INTEGER, birth_date TEXT,
  contact_number TEXT, email TEXT, address TEXT, location_name TEXT, ward_name TEXT,
  organization TEXT, comments TEXT, groups TEXT, branch_id INTEGER, created_by TEXT,
  created_date TEXT, modified_date TEXT, debt REAL, total_invoiced REAL, total_revenue REAL,
  total_point REAL, reward_point REAL, is_active INTEGER DEFAULT 1,
  sale_name TEXT,          -- sale phụ trách lấy từ KiotViet (auto)
  sale_manual TEXT,        -- sale do CRM gán tay (ưu tiên)
  raw TEXT
);
CREATE INDEX IF NOT EXISTS ix_customers_sale ON customers(sale_name);

CREATE TABLE IF NOT EXISTS products (
  id INTEGER PRIMARY KEY, code TEXT, name TEXT, full_name TEXT, category_id INTEGER, category_name TEXT,
  base_price REAL, cost REAL, on_hand REAL, is_active INTEGER DEFAULT 1, unit TEXT,
  created_date TEXT, modified_date TEXT, raw TEXT
);

CREATE TABLE IF NOT EXISTS invoices (
  id INTEGER PRIMARY KEY, code TEXT, purchase_date TEXT, branch_id INTEGER, branch_name TEXT,
  sold_by_id INTEGER, sold_by_name TEXT, customer_id INTEGER, customer_code TEXT, customer_name TEXT,
  order_code TEXT, total REAL, total_payment REAL, discount REAL, status INTEGER, status_value TEXT,
  using_cod INTEGER, created_date TEXT, modified_date TEXT,
  delivery_status INTEGER, delivery_status_value TEXT, delivery_code TEXT, raw TEXT
);
CREATE INDEX IF NOT EXISTS ix_inv_date ON invoices(purchase_date);
CREATE INDEX IF NOT EXISTS ix_inv_cust ON invoices(customer_id);

CREATE TABLE IF NOT EXISTS invoice_details (
  invoice_id INTEGER, line INTEGER, product_id INTEGER, product_code TEXT, product_name TEXT,
  category_name TEXT, quantity REAL, price REAL, discount REAL, sub_total REAL,
  PRIMARY KEY (invoice_id, line)
);
CREATE INDEX IF NOT EXISTS ix_invd_prod ON invoice_details(product_id);

CREATE TABLE IF NOT EXISTS returns (
  id INTEGER PRIMARY KEY, code TEXT, return_date TEXT, invoice_id INTEGER, branch_id INTEGER,
  customer_id INTEGER, customer_code TEXT, customer_name TEXT, sold_by_name TEXT,
  total REAL, return_fee REAL, status INTEGER, status_value TEXT, description TEXT, created_date TEXT
);
CREATE INDEX IF NOT EXISTS ix_ret_date ON returns(return_date);
CREATE INDEX IF NOT EXISTS ix_ret_cust ON returns(customer_id);

CREATE TABLE IF NOT EXISTS return_details (
  return_id INTEGER, line INTEGER, product_id INTEGER, product_code TEXT, product_name TEXT,
  quantity REAL, price REAL, sub_total REAL, trade_mark TEXT,
  PRIMARY KEY (return_id, line)
);

CREATE TABLE IF NOT EXISTS orders (
  id INTEGER PRIMARY KEY, code TEXT, purchase_date TEXT, branch_id INTEGER, branch_name TEXT,
  sold_by_id INTEGER, sold_by_name TEXT, customer_id INTEGER, customer_code TEXT, customer_name TEXT,
  total REAL, total_payment REAL, status INTEGER, status_value TEXT, sale_channel TEXT,
  created_date TEXT, modified_date TEXT,
  delivery_status INTEGER, delivery_status_value TEXT, raw TEXT
);

-- Quy trình (app/workflow.py): mẫu có phiên bản, phiếu đứng ở một bước, nhật ký chuyển bước
CREATE TABLE IF NOT EXISTS wf_templates (
  code TEXT PRIMARY KEY, name TEXT, grp TEXT, prefix TEXT, ver INTEGER DEFAULT 1, steps TEXT, vers TEXT, cfg TEXT,
  active INTEGER DEFAULT 1, position INTEGER DEFAULT 0, updated TEXT, updated_by TEXT
);
CREATE TABLE IF NOT EXISTS wf_tickets (
  id INTEGER PRIMARY KEY AUTOINCREMENT, tpl TEXT, tver INTEGER, code TEXT, title TEXT, step INTEGER DEFAULT 0,
  status TEXT DEFAULT 'open', assignee TEXT, created_by TEXT, created TEXT, step_at TEXT, due TEXT, closed TEXT,
  rev INTEGER DEFAULT 0, doc_type TEXT, doc_id INTEGER, doc_code TEXT, invoice_code TEXT, customer_id INTEGER,
  customer_name TEXT, sale TEXT, amount REAL, data TEXT, fail_reason TEXT, alert TEXT, UNIQUE(tpl, doc_type, doc_id)
);
CREATE INDEX IF NOT EXISTS ix_wf_t ON wf_tickets(tpl, status, step);
CREATE INDEX IF NOT EXISTS ix_wf_inv ON wf_tickets(invoice_code);
CREATE TABLE IF NOT EXISTS wf_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ticket_id INTEGER, at TEXT, who TEXT, action TEXT, from_step INTEGER,
  to_step INTEGER, note TEXT
);
CREATE INDEX IF NOT EXISTS ix_wf_log ON wf_log(ticket_id);
-- Ảnh / chứng từ đính kèm phiếu, theo bước (file lưu ở app/files.py; removed = đã gỡ, vẫn giữ dòng để tra lịch sử)
CREATE TABLE IF NOT EXISTS wf_files (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ticket_id INTEGER, step INTEGER, label TEXT, file_id TEXT, name TEXT, mime TEXT,
  bytes INTEGER, by TEXT, at TEXT, removed TEXT, removed_by TEXT
);
CREATE INDEX IF NOT EXISTS ix_wf_files ON wf_files(ticket_id, step);
-- Bài Học (app/lessons.py): đợt, người tham gia (chốt lúc tạo đợt), bài gửi nguyên văn (kind: lesson | improve)
CREATE TABLE IF NOT EXISTS ls_rounds (
  id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, note TEXT, event_id INTEGER, event_name TEXT, deadline TEXT,
  created TEXT, created_by TEXT, closed TEXT
);
CREATE TABLE IF NOT EXISTS ls_members (round_id INTEGER, username TEXT, name TEXT, dept TEXT, PRIMARY KEY(round_id, username));
CREATE TABLE IF NOT EXISTS ls_posts (
  id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, round_id INTEGER, username TEXT, name TEXT, dept TEXT, at TEXT, body TEXT,
  ticket_id INTEGER, ticket_code TEXT, tpl TEXT, tver INTEGER, step_id TEXT, step_no INTEGER, step_name TEXT,
  scope_key TEXT, hash TEXT, UNIQUE(username, scope_key, hash)
);
CREATE INDEX IF NOT EXISTS ix_ls_posts ON ls_posts(round_id, username);
-- Bài đang viết dở, mỗi người một bản cho mỗi đợt (key: round:<id> | free); rev đổi sau mỗi lần lưu để không ghi đè nhau
CREATE TABLE IF NOT EXISTS ls_drafts (username TEXT, key TEXT, round_id INTEGER, rev TEXT, data TEXT, at TEXT, PRIMARY KEY(username, key));
-- LB AI phân tích bài chia sẻ (app/lessons_ai.py): lượt chạy của mỗi bài, và từng ý đề xuất chờ xét (state: pending; không tự ghi vào quy trình)
CREATE TABLE IF NOT EXISTS ls_ai (
  post_id INTEGER PRIMARY KEY, status TEXT, run TEXT, at TEXT, by TEXT, done TEXT, error TEXT, model TEXT, mock INTEGER DEFAULT 0,
  dropped INTEGER DEFAULT 0, in_tok INTEGER, out_tok INTEGER
);
CREATE TABLE IF NOT EXISTS ls_ideas (
  id INTEGER PRIMARY KEY AUTOINCREMENT, post_id INTEGER, no INTEGER, quote TEXT, issue TEXT, kind TEXT, tpl TEXT, tver INTEGER,
  step_id TEXT, step_no INTEGER, step_name TEXT, fp TEXT, new_name TEXT, reason TEXT, note TEXT, flags TEXT, state TEXT DEFAULT 'pending'
);
CREATE INDEX IF NOT EXISTS ix_ls_ideas ON ls_ideas(post_id);
-- Duyệt từng ý (app/lessons_review.py): bản người duyệt chỉnh (ls_ideas giữ nguyên đề xuất gốc), lưu ý đang hiện ở bước, và lịch sử quyết định
CREATE TABLE IF NOT EXISTS ls_reviews (
  idea_id INTEGER PRIMARY KEY, rev INTEGER, tpl TEXT, tver INTEGER, step_id TEXT, step_name TEXT, fp TEXT, note TEXT, reason TEXT, at TEXT, by TEXT
);
CREATE TABLE IF NOT EXISTS ls_notes (
  idea_id INTEGER PRIMARY KEY, tpl TEXT, tver INTEGER, step_id TEXT, step_name TEXT, fp TEXT, body TEXT, active INTEGER, at TEXT, by TEXT,
  stopped TEXT, stopped_by TEXT, stop_reason TEXT
);
CREATE INDEX IF NOT EXISTS ix_ls_notes ON ls_notes(tpl, step_id);
CREATE TABLE IF NOT EXISTS ls_audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT, idea_id INTEGER, at TEXT, by TEXT, action TEXT, before TEXT, after TEXT, reason TEXT
);
CREATE INDEX IF NOT EXISTS ix_ls_audit ON ls_audit(idea_id);
-- Ý trùng đã gộp vào lưu ý của ý khác (into_id): không có lưu ý riêng, bài gốc và đề xuất gốc giữ nguyên
CREATE TABLE IF NOT EXISTS ls_merges (idea_id INTEGER PRIMARY KEY, into_id INTEGER, at TEXT, by TEXT);
-- Hỏi thêm người gửi về một ý (kind: ask | reply), và đề nghị sửa / tạo quy trình đang chờ BA (kind: edit | new; không tự sửa quy trình)
CREATE TABLE IF NOT EXISTS ls_replies (id INTEGER PRIMARY KEY AUTOINCREMENT, idea_id INTEGER, kind TEXT, body TEXT, at TEXT, by TEXT);
CREATE INDEX IF NOT EXISTS ix_ls_replies ON ls_replies(idea_id);
-- Ý đã ghi nhận đi tiếp (app/lessons_share.py): câu chữ chia sẻ trong Thư viện, ý đã đưa vào bài học của sự kiện, lượt Hữu ích, số ý đã báo người góp
CREATE TABLE IF NOT EXISTS ls_shares (idea_id INTEGER PRIMARY KEY, body TEXT, active INTEGER, at TEXT, by TEXT);
CREATE TABLE IF NOT EXISTS ls_to_event (idea_id INTEGER PRIMARY KEY, event_id INTEGER, body TEXT, at TEXT, by TEXT);
CREATE TABLE IF NOT EXISTS ls_useful (idea_id INTEGER, username TEXT, at TEXT, PRIMARY KEY(idea_id, username));
CREATE TABLE IF NOT EXISTS ls_told (post_id INTEGER PRIMARY KEY, n INTEGER, at TEXT);
-- Bài bị từ chối đã xoá (app/lessons_trash.py): giữ nguyên vẹn trong data (JSON) để khôi phục trong 30 ngày
CREATE TABLE IF NOT EXISTS ls_trash (post_id INTEGER PRIMARY KEY, at TEXT, by TEXT, data TEXT);
CREATE TABLE IF NOT EXISTS ls_proposals (
  idea_id INTEGER PRIMARY KEY, kind TEXT, tpl TEXT, tver INTEGER, step_id TEXT, step_name TEXT, title TEXT, body TEXT, at TEXT, by TEXT
);

-- Đề xuất (app/request.py): nhóm đề xuất (mẫu ô nhập + chuỗi duyệt), đề xuất, nhật ký / ý kiến duyệt, tệp đính kèm
CREATE TABLE IF NOT EXISTS rq_groups (
  code TEXT PRIMARY KEY, name TEXT, cat TEXT, descr TEXT, fields TEXT, flow TEXT, cfg TEXT,
  active INTEGER DEFAULT 1, position INTEGER DEFAULT 0, updated TEXT, updated_by TEXT
);
CREATE TABLE IF NOT EXISTS rq_requests (
  id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT, grp TEXT, title TEXT, data TEXT, amount REAL, status TEXT DEFAULT 'draft',
  round INTEGER DEFAULT 0, stage INTEGER DEFAULT 0, flow TEXT, picks TEXT, followers TEXT, created_by TEXT, created TEXT,
  submitted TEXT, stage_at TEXT, due TEXT, closed TEXT, updated TEXT, rev INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_rq_st ON rq_requests(status, grp);
CREATE TABLE IF NOT EXISTS rq_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT, req_id INTEGER, at TEXT, who TEXT, action TEXT, round INTEGER, stage INTEGER, note TEXT
);
CREATE INDEX IF NOT EXISTS ix_rq_log ON rq_log(req_id, round);
CREATE TABLE IF NOT EXISTS rq_files (
  id INTEGER PRIMARY KEY AUTOINCREMENT, req_id INTEGER, file_id TEXT, name TEXT, mime TEXT, bytes INTEGER, by TEXT, at TEXT,
  removed TEXT, removed_by TEXT
);
CREATE INDEX IF NOT EXISTS ix_rq_files ON rq_files(req_id);
-- Phiên bản mẫu đã xuất bản (chỉ thêm, không sửa), nháp cấu hình, bản chụp mỗi lần gửi, lịch sử sửa trước / sau
CREATE TABLE IF NOT EXISTS rq_versions (
  id INTEGER PRIMARY KEY AUTOINCREMENT, grp TEXT, no INTEGER, snap TEXT, at TEXT, by TEXT, note TEXT, UNIQUE(grp, no)
);
CREATE TABLE IF NOT EXISTS rq_drafts (grp TEXT PRIMARY KEY, snap TEXT, base INTEGER, rev INTEGER DEFAULT 1, updated TEXT, updated_by TEXT);
CREATE TABLE IF NOT EXISTS rq_rounds (
  id INTEGER PRIMARY KEY AUTOINCREMENT, req_id INTEGER, round INTEGER, at TEXT, version_id INTEGER, title TEXT, amount REAL,
  data TEXT, flow TEXT, source TEXT, late INTEGER DEFAULT 0, UNIQUE(req_id, round)
);
CREATE TABLE IF NOT EXISTS rq_changes (
  id INTEGER PRIMARY KEY AUTOINCREMENT, req_id INTEGER, round INTEGER, at TEXT, who TEXT, changes TEXT
);
CREATE INDEX IF NOT EXISTS ix_rq_changes ON rq_changes(req_id);

-- Nhiệm vụ của quy trình xử lý đơn hàng trên Base Workflow (chỉ đọc về, ghép với hoá đơn KiotViet theo mã HD ở đầu tên nhiệm vụ)
CREATE TABLE IF NOT EXISTS base_stages (id INTEGER PRIMARY KEY, workflow_id INTEGER, name TEXT, metatype TEXT, position INTEGER);
CREATE TABLE IF NOT EXISTS base_jobs (
  id INTEGER PRIMARY KEY, workflow_id INTEGER, name TEXT, invoice_code TEXT, state TEXT, stage_id INTEGER,
  assignee TEXT, creator TEXT, since INTEGER, last_update INTEGER, finish_at INTEGER, stage_start INTEGER, stage_deadline INTEGER,
  amount REAL, fail_reason TEXT, moves TEXT, matched TEXT
);
CREATE INDEX IF NOT EXISTS ix_bj_code ON base_jobs(invoice_code);
CREATE INDEX IF NOT EXISTS ix_inv_code ON invoices(code);
CREATE INDEX IF NOT EXISTS ix_bj_since ON base_jobs(since);
CREATE INDEX IF NOT EXISTS ix_bj_state ON base_jobs(state, stage_id);

CREATE TABLE IF NOT EXISTS sync_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT, started TEXT, finished TEXT, ok INTEGER, message TEXT,
  customers INTEGER, products INTEGER, invoices INTEGER, orders INTEGER
);

CREATE TABLE IF NOT EXISTS crm_users (
  username TEXT PRIMARY KEY, password TEXT, role TEXT, sale_name TEXT, display_name TEXT,
  dept TEXT,                 -- phòng ban (BGD, SALE, MKT, KT, KHO, TM, HCNS)
  active INTEGER DEFAULT 1,  -- 0 = đã khoá
  ver INTEGER DEFAULT 0,     -- tăng khi đổi mật khẩu -> các phiên cũ hết hiệu lực
  created TEXT, last_login TEXT
);

CREATE TABLE IF NOT EXISTS tools (
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, description TEXT, url TEXT, embed INTEGER DEFAULT 1,
  category TEXT, position INTEGER DEFAULT 0, created TEXT, updated TEXT, updated_by TEXT
);

CREATE TABLE IF NOT EXISTS roles (
  code TEXT PRIMARY KEY, name TEXT, pages TEXT, scope TEXT DEFAULT 'own', perms TEXT,
  builtin INTEGER DEFAULT 0, position INTEGER DEFAULT 99
);

CREATE TABLE IF NOT EXISTS sale_aliases (alias TEXT PRIMARY KEY, sale_name TEXT);

CREATE TABLE IF NOT EXISTS notes (
  id INTEGER PRIMARY KEY AUTOINCREMENT, customer_id INTEGER, lead_id INTEGER, created TEXT, author TEXT, content TEXT
);

-- lịch sử đổi sale phụ trách khách (đồng bộ KiotViet hoặc gán tay trên CRM): ngày nhận khách cho trang Chia khách
CREATE TABLE IF NOT EXISTS cust_sale_log (
  id INTEGER PRIMARY KEY, customer_id INTEGER, old_sale TEXT, new_sale TEXT, at TEXT, by TEXT, src TEXT
);
CREATE INDEX IF NOT EXISTS ix_cust_sale_log ON cust_sale_log(customer_id, at);

CREATE TABLE IF NOT EXISTS teams (
  sale TEXT PRIMARY KEY, team TEXT, position INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS kpi_targets (
  sale TEXT, ym TEXT, revenue_target REAL DEFAULT 0, new_customers_target INTEGER DEFAULT 0,
  buying_customers_target INTEGER DEFAULT 0, PRIMARY KEY (sale, ym)
);

CREATE TABLE IF NOT EXISTS tasks (
  id INTEGER PRIMARY KEY AUTOINCREMENT, customer_id INTEGER, lead_id INTEGER, title TEXT, type TEXT DEFAULT 'call',
  due_date TEXT, assigned_to TEXT, status TEXT DEFAULT 'open', result TEXT, created TEXT, created_by TEXT,
  done_at TEXT, auto_key TEXT UNIQUE, priority INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_tasks_due ON tasks(status, due_date);

CREATE TABLE IF NOT EXISTS leads (
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, phone TEXT, source TEXT, sale TEXT, status TEXT DEFAULT 'new',
  value REAL DEFAULT 0, note TEXT, lost_reason TEXT, address TEXT, product_interest TEXT,
  created TEXT, updated TEXT, created_by TEXT, converted_customer_id INTEGER, next_action TEXT, next_date TEXT
);
-- Data khách mới (app/lead_data.py; tab trong Khách tiềm năng): data khách từ mọi nguồn → kế toán chia team (team_by / team_at) →
-- trưởng nhóm giao sale (sale_by / sale_at) → sale chăm: status open chưa liên hệ | care đang chăm | won đã lấy hàng | lost chưa lấy hàng.
-- customer_id: khách KiotViet đã khớp (mã KH / 9 số cuối SĐT; 0 = bỏ khớp tay) để tự đo đơn từ ngày nhận; value_manual: giá trị sale nhập
-- khi không khớp được; log: nhật ký chia / giao / cập nhật (JSON); created_by: tên đăng nhập người nhập (kiểm quyền)
CREATE TABLE IF NOT EXISTS lead_data (
  id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT DEFAULT '', name TEXT DEFAULT '', phone TEXT DEFAULT '', fb TEXT DEFAULT '',
  source TEXT DEFAULT '', src_from TEXT DEFAULT '', interest TEXT DEFAULT '', received TEXT DEFAULT '',
  team TEXT DEFAULT '', team_by TEXT DEFAULT '', team_at TEXT DEFAULT '', sale TEXT DEFAULT '', sale_by TEXT DEFAULT '', sale_at TEXT DEFAULT '',
  status TEXT DEFAULT 'open', reason TEXT DEFAULT '', solution TEXT DEFAULT '', zalo TEXT DEFAULT '', value_manual REAL,
  customer_id INTEGER, note TEXT DEFAULT '', log TEXT DEFAULT '[]',
  created TEXT, created_by TEXT DEFAULT '', created_name TEXT DEFAULT '', updated TEXT, updated_by TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_lead_data_recv ON lead_data(received);
CREATE INDEX IF NOT EXISTS ix_lead_data_team ON lead_data(team, sale);
CREATE INDEX IF NOT EXISTS ix_lead_data_sale ON lead_data(sale, status);
CREATE INDEX IF NOT EXISTS ix_lead_data_cust ON lead_data(customer_id);
CREATE INDEX IF NOT EXISTS ix_lead_data_by ON lead_data(created_by);

CREATE TABLE IF NOT EXISTS campaign_entries (
  id INTEGER PRIMARY KEY AUTOINCREMENT, grp TEXT, stt INTEGER, customer_code TEXT, member TEXT,
  program TEXT, start_at TEXT, end_at TEXT, carry_qty REAL DEFAULT 0, carry_amount REAL DEFAULT 0,
  carry_note TEXT, registered TEXT, reward TEXT, owner TEXT, note TEXT, paid TEXT,
  sheet_value REAL, sheet_last TEXT
);
-- Hồ sơ cá nhân do mỗi tài khoản tự sửa (ảnh đại diện, liên hệ…) và thông báo trong CRM (chuông)
CREATE TABLE IF NOT EXISTS user_profiles (
  username TEXT PRIMARY KEY, avatar TEXT, phone TEXT, email TEXT, birth TEXT, address TEXT, bio TEXT, updated TEXT
);
CREATE TABLE IF NOT EXISTS notifications (
  id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT, at TEXT, area TEXT, text TEXT, link TEXT, by TEXT, by_name TEXT, read_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_notif_user ON notifications(username, id);
-- Thưởng chiến dịch: chia doanh số / số lượng một chương trình từ khách (team) này sang khách khác
CREATE TABLE IF NOT EXISTS campaign_transfers (
  id INTEGER PRIMARY KEY AUTOINCREMENT, program TEXT, from_grp TEXT, to_grp TEXT,
  qty REAL DEFAULT 0, amount REAL DEFAULT 0, note TEXT, at TEXT, by TEXT, lines TEXT
);

CREATE TABLE IF NOT EXISTS pos_support (
  id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, day TEXT, end_day TEXT, owner TEXT, title TEXT,
  customers TEXT, gifts TEXT, costs TEXT,       -- JSON: [{code,name}], [{code,name,qty,price}], [{name,amount}]
  factor REAL DEFAULT 100, brands TEXT, dqm INTEGER DEFAULT 0, stopped INTEGER DEFAULT 0,
  created_by TEXT, created TEXT, updated TEXT
);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, date TEXT, place TEXT, hashtag TEXT,
  phase INTEGER DEFAULT 0, created TEXT, created_by TEXT,
  goal TEXT,               -- mục tiêu chung (1-2 câu)
  targets TEXT,            -- JSON chỉ tiêu: data_new, buyers, revenue, posts, budget
  lessons TEXT,            -- bài học rút kinh nghiệm
  source_id INTEGER,       -- nhân bản quy trình từ sự kiện nào
  steps TEXT,              -- JSON các bước [{sid, name, when, desc, guide}]; event_tasks.phase = thứ tự trong danh sách này
  fields TEXT,             -- JSON trường thông tin riêng [{fid, name, type, required, options}]
  info TEXT,               -- JSON giá trị các trường {fid: giá trị}
  rev INTEGER DEFAULT 0    -- số lần sửa steps / fields, chống ghi đè
);
-- Khung mẫu của Sự Kiện Lớn (app/event_frames.py); data = JSON {fields, steps: [{..., tasks, notes}]}
CREATE TABLE IF NOT EXISTS event_frames (
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, data TEXT, rev INTEGER DEFAULT 0, updated TEXT, updated_by TEXT
);
CREATE TABLE IF NOT EXISTS event_tasks (
  id INTEGER PRIMARY KEY AUTOINCREMENT, event_id INTEGER, tid TEXT, phase INTEGER, dept TEXT, text TEXT,
  off INTEGER DEFAULT 0, custom INTEGER DEFAULT 0, status TEXT DEFAULT 'todo', owner TEXT, note TEXT,
  updated TEXT, updated_by TEXT,
  deps TEXT,               -- JSON id các việc phải xong trước (bàn giao từ phòng khác)
  kpi TEXT,                -- việc phục vụ chỉ tiêu nào
  gate INTEGER DEFAULT 0,  -- cổng duyệt: chưa xong thì không chuyển bước
  done_at TEXT,
  start INTEGER,           -- ngày bắt đầu, số ngày so với ngày D như off; trống = chưa đặt
  owner_user TEXT,         -- tài khoản phụ trách; trống thì owner là tên gõ tay
  told TEXT                -- hạn đã nhắc gần nhất (event_people.mark)
);
CREATE INDEX IF NOT EXISTS ix_event_tasks ON event_tasks(event_id);
-- Giải pháp đã chốt của sự kiện (from_id trống) và giải pháp mang sang từ sự kiện trước (from_id = dòng gốc, src = tên sự kiện gốc).
-- task_id = việc áp dụng, trống = chung cả sự kiện; tid, task = mã và chữ của việc lúc gắn, để tìm lại đúng việc ở sự kiện khác
CREATE TABLE IF NOT EXISTS event_lessons (
  id INTEGER PRIMARY KEY AUTOINCREMENT, event_id INTEGER, task_id INTEGER, tid TEXT, task TEXT, body TEXT,
  from_id INTEGER, src TEXT, idea_id INTEGER, at TEXT, by TEXT,
  step TEXT,               -- mã bước khi không gắn việc nào
  level INTEGER DEFAULT 0, -- 1 = quan trọng, 0 = tham khảo
  done_by TEXT, done_at TEXT, -- người làm việc đã tích Đã làm
  keep INTEGER             -- lọc ở Tổng kết: 1 = mang sang sự kiện sau, 0 = thôi, trống = chưa lọc
);
-- Góp ý ở từng bước (app/event_ideas.py): open = chờ chốt, used = đã thành lưu ý lesson_id, skip = bỏ. idea_id = ý từ Bài Học đã chốt / bỏ ở đây
CREATE TABLE IF NOT EXISTS event_ideas (
  id INTEGER PRIMARY KEY AUTOINCREMENT, event_id INTEGER, step TEXT, body TEXT, username TEXT, name TEXT, at TEXT,
  idea_id INTEGER, state TEXT DEFAULT 'open', lesson_id INTEGER, done_by TEXT, done_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_event_ideas ON event_ideas(event_id);
-- Đề xuất của LB AI cho danh sách Chờ chốt: refs = JSON mã các góp ý trong nhóm, data = JSON đề xuất
CREATE TABLE IF NOT EXISTS event_sugs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, event_id INTEGER, refs TEXT, data TEXT, at TEXT, by TEXT
);
CREATE INDEX IF NOT EXISTS ix_event_lessons ON event_lessons(event_id);
CREATE TABLE IF NOT EXISTS event_budget (
  id INTEGER PRIMARY KEY AUTOINCREMENT, event_id INTEGER, dept TEXT, item TEXT, planned REAL DEFAULT 0,
  actual REAL DEFAULT 0, note TEXT, updated TEXT, updated_by TEXT
);
CREATE INDEX IF NOT EXISTS ix_event_budget ON event_budget(event_id);
CREATE TABLE IF NOT EXISTS event_activity (
  id INTEGER PRIMARY KEY AUTOINCREMENT, event_id INTEGER, task_id INTEGER, kind TEXT, author TEXT,
  username TEXT, content TEXT, created TEXT
);
CREATE INDEX IF NOT EXISTS ix_event_activity ON event_activity(event_id);
CREATE TABLE IF NOT EXISTS event_customers (
  id INTEGER PRIMARY KEY AUTOINCREMENT, event_id INTEGER, name TEXT, phone TEXT, kind TEXT DEFAULT 'moi',
  sale TEXT, step TEXT DEFAULT 's0', photo TEXT, post TEXT, note TEXT, customer_id INTEGER, history TEXT,
  created TEXT, updated TEXT, updated_by TEXT
);
CREATE INDEX IF NOT EXISTS ix_event_customers ON event_customers(event_id);

-- Đặt lịch phòng họp (app/rooms.py)
CREATE TABLE IF NOT EXISTS rooms (
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, capacity INTEGER, note TEXT, color TEXT, active INTEGER DEFAULT 1, position INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS room_bookings (
  id INTEGER PRIMARY KEY AUTOINCREMENT, room_id INTEGER, title TEXT, start_at TEXT, end_at TEXT,   -- giờ Việt Nam, dạng 2026-11-25T09:00
  booked_by TEXT, booked_name TEXT, dept TEXT, attendees TEXT, note TEXT,
  series TEXT,                     -- các buổi của cùng một lịch lặp hằng tuần
  status TEXT DEFAULT 'ok',        -- ok | cancelled
  created TEXT, updated TEXT
);
CREATE INDEX IF NOT EXISTS ix_room_bookings ON room_bookings(room_id, start_at);

-- Bài đăng hashtag của khách sau sự kiện + sếp đã tương tác chưa (app/events.py)
CREATE TABLE IF NOT EXISTS event_posts (
  id INTEGER PRIMARY KEY AUTOINCREMENT, event_id INTEGER, ec_id INTEGER, customer_id INTEGER,
  author TEXT,                     -- tên tài khoản đăng bài (như hiện trên mạng xã hội)
  platform TEXT,                   -- fb | tiktok | ig | zalo | khac
  url TEXT, posted_at TEXT, hashtags TEXT, content TEXT,
  likes INTEGER, comments INTEGER, shares INTEGER, views INTEGER,
  boss TEXT,                       -- JSON {"Sếp Nam": ["like","cmt","share"], ...}
  note TEXT, source TEXT, created TEXT, created_by TEXT, updated TEXT, updated_by TEXT
);
CREATE INDEX IF NOT EXISTS ix_event_posts ON event_posts(event_id);

-- Chiến dịch banner: sale ghi khách đã đăng banner, ảnh minh chứng đã gửi content, link bài khách đăng (app/banner.py)
CREATE TABLE IF NOT EXISTS banner_campaigns (
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, note TEXT, start_d TEXT, end_d TEXT, status TEXT DEFAULT 'open',
  position INTEGER DEFAULT 0, created TEXT, created_by TEXT, updated TEXT
);
CREATE TABLE IF NOT EXISTS banner_rows (
  id INTEGER PRIMARY KEY AUTOINCREMENT, campaign_id INTEGER, customer_id INTEGER, code TEXT, name TEXT, sale TEXT,
  sent INTEGER DEFAULT 0, sent_at TEXT, proof TEXT,           -- proof: JSON danh sách /api/files/… (ảnh đã gửi content cho khách)
  post_url TEXT, posted_at TEXT, note TEXT, created TEXT, created_by TEXT, updated TEXT, updated_by TEXT
);
CREATE INDEX IF NOT EXISTS ix_banner_rows ON banner_rows(campaign_id);

-- To-do list hằng ngày của sale: sale báo số đã làm + ảnh, kế toán / trưởng nhóm chấm (app/todo.py)
CREATE TABLE IF NOT EXISTS todo_checks (
  id INTEGER PRIMARY KEY AUTOINCREMENT, d TEXT, sale TEXT, item TEXT,
  status TEXT DEFAULT '',          -- '' chưa báo | sent đã báo, chờ soát | pass ĐẠT | fail CHƯA ĐẠT
  value REAL, note TEXT, proof TEXT, review_note TEXT, reviewed_by TEXT, reviewed_at TEXT, updated TEXT, updated_by TEXT,
  UNIQUE(d, sale, item)
);

-- To-do leader (app/todo_lead.py): việc của trưởng nhóm sale theo 4 bước. tdl_forms = mẫu kế hoạch tháng / tuần, check-in tuần, việc riêng
-- (data JSON, status draft | sent, submitted_at = lần nộp đầu); tdl_grades = BGĐ / quản lý chấm (đè kết quả CRM); tdl_confirms = bấm "Đã xem"
-- báo cáo ngày (snap = số lúc bấm); tdl_reviews = buổi review 1-1 / họp team (week = thứ Hai); tdl_auto = kết quả tự chấm chốt lúc hết hạn
-- (đặt chỉ tiêu); tdl_remind = dấu đã nhắc (mỗi mốc một lần)
CREATE TABLE IF NOT EXISTS tdl_forms (id INTEGER PRIMARY KEY AUTOINCREMENT, leader TEXT, item TEXT, period TEXT, data TEXT,
  status TEXT DEFAULT 'draft', submitted_at TEXT, created TEXT, updated TEXT, by TEXT, UNIQUE(leader, item, period));
CREATE TABLE IF NOT EXISTS tdl_grades (leader TEXT, item TEXT, period TEXT, status TEXT, note TEXT, by TEXT, by_name TEXT, at TEXT,
  PRIMARY KEY(leader, item, period));
CREATE TABLE IF NOT EXISTS tdl_confirms (leader TEXT, d TEXT, at TEXT, note TEXT, snap TEXT, by TEXT, PRIMARY KEY(leader, d));
CREATE TABLE IF NOT EXISTS tdl_reviews (id INTEGER PRIMARY KEY AUTOINCREMENT, leader TEXT, week TEXT, kind TEXT, sales TEXT, d TEXT,
  content TEXT, agreed TEXT, created TEXT, by TEXT);
CREATE INDEX IF NOT EXISTS ix_tdl_reviews ON tdl_reviews(leader, week);
CREATE TABLE IF NOT EXISTS tdl_auto (leader TEXT, item TEXT, period TEXT, status TEXT, why TEXT, at TEXT, PRIMARY KEY(leader, item, period));
CREATE TABLE IF NOT EXISTS tdl_remind (slot TEXT PRIMARY KEY, at TEXT);

-- KPI chấm điểm: số khách đang nợ / quá hạn của từng sale chốt mỗi ngày (app/kpi_score.py)
CREATE TABLE IF NOT EXISTS kpi_debt_daily (d TEXT, sale TEXT, owing INTEGER, overdue INTEGER, detail TEXT, at TEXT, PRIMARY KEY(d, sale));
-- % theo ngày nhập từ sheet KPI cũ (trả lời KH / làm việc nhóm / list công việc): có thì dùng thay cho số tính từ to-do list
CREATE TABLE IF NOT EXISTS kpi_day_manual (d TEXT, sale TEXT, part TEXT, pct REAL, source TEXT, at TEXT, PRIMARY KEY(d, sale, part));
-- Thông báo đẩy (Web Push): mỗi trình duyệt / điện thoại đã bật thông báo của một tài khoản (app/push.py)
CREATE TABLE IF NOT EXISTS push_subs (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT, endpoint TEXT UNIQUE, p256dh TEXT, auth TEXT,
  ua TEXT, created TEXT);
CREATE INDEX IF NOT EXISTS ix_push_user ON push_subs(username);
-- Hàng tặng (chỉ theo dõi, không tính thưởng / phạt): luật đọc từ Google Sheet "chính sách bán hàng" (có phiên bản: chương trình hết
-- bị xoá khỏi sheet thì đóng ngày kết thúc) + sửa tay trong CRM (gift_fixes: một dòng luật / cách tặng của một nhóm quà).
-- Kết quả từng ngày tính lại mỗi lần mở trang từ hoá đơn KiotViet, không lưu (app/gifts.py); kế toán sửa / thêm / ẩn dòng của bảng
-- kết quả ở gift_manual (app/gift_manual.py), áp lên kết quả mỗi lần xem
CREATE TABLE IF NOT EXISTS gift_rules (
  id INTEGER PRIMARY KEY, rkey TEXT NOT NULL, src TEXT NOT NULL, block TEXT NOT NULL, brand TEXT,
  buy_code TEXT NOT NULL, buy_name TEXT, gift_code TEXT NOT NULL DEFAULT '', gift_name TEXT,
  n REAL, m REAL, unit TEXT, state TEXT NOT NULL,
  text TEXT, note TEXT, sheet_row INTEGER, warn TEXT,
  sig TEXT NOT NULL, valid_from TEXT, valid_to TEXT);
CREATE INDEX IF NOT EXISTS ix_gift_rules_key ON gift_rules(rkey, valid_to);
CREATE TABLE IF NOT EXISTS gift_fixes (
  fkey TEXT PRIMARY KEY, data TEXT NOT NULL, note TEXT, updated TEXT, updated_by TEXT);
-- kind: code = sửa tay dòng mã quà của một ngày (bảng Theo mã hàng, rkey '<ngày>|<mã quà>') · inv = sửa tay dòng mã quà của một hoá đơn
-- (bảng Theo hoá đơn, rkey '<mã HĐ gốc>|<mã quà>', không đổi khi đơn sửa .01) · add = dòng thêm tay (rkey 'add:<mã ngẫu nhiên>');
-- data = các ô đã sửa / cả dòng thêm tay (JSON), hidden = "Không phải quà" (ẩn dòng), orig = giá trị CRM tự điền lúc sửa (để so)
CREATE TABLE IF NOT EXISTS gift_manual (
  id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT NOT NULL, kind TEXT NOT NULL, rkey TEXT NOT NULL, data TEXT NOT NULL DEFAULT '{}',
  hidden INTEGER NOT NULL DEFAULT 0, reason TEXT DEFAULT '', orig TEXT DEFAULT '',
  created TEXT, created_by TEXT, updated TEXT, updated_by TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS ux_gift_manual ON gift_manual(kind, rkey);
CREATE INDEX IF NOT EXISTS ix_gift_manual_day ON gift_manual(day);
-- KPI tổng hợp: trọng số + chỉ tiêu chung từng mục theo tháng (sale = ''), chỉ tiêu riêng từng sale ghi đè (app/kpi_total.py)
CREATE TABLE IF NOT EXISTS kpi_plan (ym TEXT, item TEXT, sale TEXT DEFAULT '', weight REAL DEFAULT 0, target REAL DEFAULT 0,
  PRIMARY KEY (ym, item, sale));
-- Chốt KPI tháng (app/kpi_close.py, kpi_total.py): bản chụp kết quả cả tháng; tháng đã chốt đọc từ đây, không tính lại
CREATE TABLE IF NOT EXISTS kpi_close (ym TEXT PRIMARY KEY, data TEXT, closed_by TEXT, closed_by_name TEXT, closed_at TEXT, note TEXT);
-- nhật ký chốt / mở lại (mở lại thì giữ bản chụp cũ ở cột data để đối chiếu khi có khiếu nại thưởng)
CREATE TABLE IF NOT EXISTS kpi_close_log (id INTEGER PRIMARY KEY AUTOINCREMENT, ym TEXT, action TEXT, by_user TEXT, by_name TEXT, at TEXT, note TEXT, data TEXT);
-- KPI chấm điểm: kế toán sửa % cả tháng một phần của một sale (part = 'debt': "% Công nợ đạt", chép từ file kế toán tự chấm) — có dòng thì số
-- này thay số CRM tính ở mọi chỗ dùng % tháng (kpi_score.month_report), số CRM vẫn trả kèm (debt_auto); lý do bắt buộc (app/kpi_score.py)
CREATE TABLE IF NOT EXISTS kpi_month_manual (ym TEXT, sale TEXT, part TEXT, pct REAL, note TEXT, by_user TEXT, by_name TEXT, at TEXT,
  PRIMARY KEY(ym, sale, part));
-- nhật ký mỗi lần sửa / bỏ sửa: số cũ → số mới (NULL = dùng số CRM), số CRM tính lúc đó, lý do, ai, lúc nào
CREATE TABLE IF NOT EXISTS kpi_month_manual_log (id INTEGER PRIMARY KEY AUTOINCREMENT, ym TEXT, sale TEXT, part TEXT, old_pct REAL, new_pct REAL,
  auto_pct REAL, note TEXT, by_user TEXT, by_name TEXT, at TEXT);
CREATE INDEX IF NOT EXISTS ix_kpi_month_manual_log ON kpi_month_manual_log(ym, sale);

-- Bảng công & lịch làm việc (app/timesheet.py)
CREATE TABLE IF NOT EXISTS cust_profiles (
  code TEXT PRIMARY KEY, customer_id INTEGER, name TEXT, phone TEXT, sale TEXT, data TEXT, updated TEXT, updated_by TEXT
);
CREATE TABLE IF NOT EXISTS care_campaigns (
  id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, name TEXT, start_d TEXT, end_d TEXT, budget REAL DEFAULT 0,
  note TEXT, closed INTEGER DEFAULT 0, created TEXT, created_by TEXT
);
CREATE TABLE IF NOT EXISTS care_members (
  id INTEGER PRIMARY KEY AUTOINCREMENT, camp_id INTEGER, customer_id INTEGER, code TEXT, name TEXT, phone TEXT, address TEXT,
  sale TEXT, ctype TEXT, brand TEXT, link TEXT, gift TEXT, cost REAL DEFAULT 0, stage TEXT, steps TEXT, anchor_d TEXT,
  note TEXT, data TEXT, lead_id INTEGER, from_id INTEGER, created TEXT, created_by TEXT, updated TEXT, updated_by TEXT,
  src TEXT                 -- 'fb:<id>' = chuyển từ bảng care_fb cũ
);
CREATE INDEX IF NOT EXISTS ix_care_m_camp ON care_members(camp_id);
-- Mỗi lần một người vào tương tác với khách trong chiến dịch đi tương tác (thả tim, bình luận, nhắn tin, gọi / gặp)
CREATE TABLE IF NOT EXISTS care_touch (id INTEGER PRIMARY KEY AUTOINCREMENT, member_id INTEGER, username TEXT, name TEXT, kind TEXT, d TEXT,
  note TEXT, created TEXT);
CREATE INDEX IF NOT EXISTS ix_care_touch ON care_touch(member_id);
-- Khách mới từ sự kiện / Facebook — bảng cũ, đã chuyển sang chiến dịch đi tương tác (care.upgrade); giữ lại để đối chiếu
CREATE TABLE IF NOT EXISTS care_fb (id INTEGER PRIMARY KEY AUTOINCREMENT, link TEXT, name TEXT, profile TEXT, event TEXT, phone TEXT, zalo TEXT,
  zalo_at TEXT, sale TEXT, assigned_at TEXT, gift TEXT, gift_at TEXT, status TEXT DEFAULT 'open', data TEXT, note TEXT,
  created TEXT, created_by TEXT, created_name TEXT, updated TEXT);
CREATE TABLE IF NOT EXISTS care_fb_touch (id INTEGER PRIMARY KEY AUTOINCREMENT, fb_id INTEGER, username TEXT, name TEXT, kind TEXT, d TEXT,
  note TEXT, created TEXT);
CREATE INDEX IF NOT EXISTS ix_care_fbt ON care_fb_touch(fb_id);

-- KPI chỉ tiêu theo tuần + tài liệu của phòng (phân công mảng việc, cấu hình KPI tháng) — app/wkgoal.py
CREATE TABLE IF NOT EXISTS kpi_goals (
  id INTEGER PRIMARY KEY AUTOINCREMENT, dept TEXT, ym TEXT, username TEXT, pos INTEGER DEFAULT 0, name TEXT, target REAL, unit TEXT,
  is_pct INTEGER DEFAULT 0, weight REAL DEFAULT 0, kind TEXT DEFAULT 'kpi', note TEXT, created TEXT, created_by TEXT
);
CREATE INDEX IF NOT EXISTS ix_kpi_goals ON kpi_goals(dept, ym);
CREATE TABLE IF NOT EXISTS kpi_vals (goal_id INTEGER, week INTEGER, value REAL, updated TEXT, updated_by TEXT, PRIMARY KEY (goal_id, week));
CREATE TABLE IF NOT EXISTS dept_docs (dept TEXT, key TEXT, data TEXT, updated TEXT, updated_by TEXT, PRIMARY KEY (dept, key));
-- Nhật ký của chỉ tiêu: minh chứng (link bài đăng…) và lỗi bị trừ điểm
CREATE TABLE IF NOT EXISTS kpi_logs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, goal_id INTEGER, week INTEGER, kind TEXT DEFAULT 'proof', d TEXT, text TEXT, link TEXT,
  amount REAL DEFAULT 1, void INTEGER DEFAULT 0, created TEXT, created_by TEXT
);
CREATE INDEX IF NOT EXISTS ix_kpi_logs ON kpi_logs(goal_id);
-- Bảng điểm danh đăng bài chung của phòng (một người tổng hợp cho cả phòng, thay tin nhắn Zalo hằng ngày)
CREATE TABLE IF NOT EXISTS kpi_board (
  id INTEGER PRIMARY KEY AUTOINCREMENT, dept TEXT, d TEXT, channel TEXT, username TEXT, amount REAL DEFAULT 1, text TEXT, link TEXT,
  created TEXT, created_by TEXT, updated TEXT, updated_by TEXT
);
CREATE INDEX IF NOT EXISTS ix_kpi_board ON kpi_board(dept, d);

CREATE TABLE IF NOT EXISTS ts_shifts (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, start TEXT, end TEXT, active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS ts_people (
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, username TEXT, dept TEXT, shift_id INTEGER,
  workdays TEXT DEFAULT '123456',  -- thứ làm việc: 1 = T2 … 7 = CN
  active INTEGER DEFAULT 1, position INTEGER DEFAULT 0, kiot_name TEXT, leave_quota REAL DEFAULT 12
);
CREATE TABLE IF NOT EXISTS ts_reg (person_id INTEGER, d TEXT, code TEXT, updated_by TEXT, updated TEXT, PRIMARY KEY(person_id, d));
CREATE TABLE IF NOT EXISTS ts_days (
  person_id INTEGER, d TEXT, shift_id INTEGER, cin TEXT, cout TEXT,
  kind TEXT,                       -- '' | P | P2 | KL | KP | CT | L | OFF
  note TEXT, excuse TEXT, source TEXT, updated_by TEXT, updated TEXT,
  PRIMARY KEY (person_id, d)
);
CREATE TABLE IF NOT EXISTS ts_holidays (d TEXT PRIMARY KEY, name TEXT);
CREATE TABLE IF NOT EXISTS ts_requests (
  id INTEGER PRIMARY KEY AUTOINCREMENT, person_id INTEGER, kind TEXT, d1 TEXT, d2 TEXT, t1 TEXT, t2 TEXT, reason TEXT,
  status TEXT DEFAULT 'pending',   -- pending | approved | rejected | cancelled
  created_by TEXT, created TEXT, decided_by TEXT, decided_name TEXT, decided_at TEXT, decide_note TEXT
);

-- Giao việc nội bộ & KPI theo giờ (app/work.py)
CREATE TABLE IF NOT EXISTS work_depts (code TEXT PRIMARY KEY, name TEXT, prefix TEXT, active INTEGER DEFAULT 1, cfg TEXT);
CREATE TABLE IF NOT EXISTS work_items (
  id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT, dept TEXT, title TEXT, note TEXT,
  assigner TEXT, assignee TEXT,                 -- tên đăng nhập
  difficulty INTEGER DEFAULT 1, hours REAL DEFAULT 1,
  assigned_at TEXT, due_at TEXT, accepted_at TEXT, done_at TEXT, approved_at TEXT,
  status TEXT DEFAULT 'new',                    -- new|doing|revise|review|approved|rejected|paused|stopped
  good INTEGER DEFAULT 0, revisions INTEGER DEFAULT 0, reason TEXT, link TEXT,
  source TEXT DEFAULT 'assign',                 -- assign|self|recurring
  recur_id INTEGER, auto_key TEXT UNIQUE, created_by TEXT, updated TEXT,
  origin TEXT DEFAULT 'crm'                     -- crm | sheet (lấy từ Google Sheet giao việc, chỉ xem)
);
CREATE INDEX IF NOT EXISTS ix_work_assignee ON work_items(assignee, status);
CREATE INDEX IF NOT EXISTS ix_work_dept ON work_items(dept, status);
CREATE TABLE IF NOT EXISTS work_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT, item_id INTEGER, at TEXT, who TEXT, action TEXT, old TEXT, new TEXT, note TEXT
);
CREATE INDEX IF NOT EXISTS ix_work_log ON work_log(item_id);
CREATE TABLE IF NOT EXISTS work_recurring (
  id INTEGER PRIMARY KEY AUTOINCREMENT, dept TEXT, title TEXT, assigner TEXT, assignee TEXT, difficulty INTEGER DEFAULT 1,
  hours REAL DEFAULT 1, cycle TEXT, weekday INTEGER, monthday INTEGER, due_time TEXT DEFAULT '23:59', active INTEGER DEFAULT 1,
  last_on TEXT, created TEXT, ext TEXT        -- ext: mã mẫu bên Google Sheet (DK-xx)
);

-- Phiếu thu / chi của khách trên sổ quỹ KiotViet (để biết khách đã trả bao nhiêu công nợ). seen_at = lúc CRM thấy phiếu lần đầu (giờ VN,
-- giữ nguyên khi tải lại; trống = có từ trước khi CRM ghi cột này / lần tải đầu) — Chấm công nợ nhận ra phiếu thu lập lùi ngày
CREATE TABLE IF NOT EXISTS cashflow (
  id INTEGER PRIMARY KEY, code TEXT, trans_date TEXT, amount REAL, partner_id INTEGER, method TEXT,
  cash_group TEXT, status INTEGER, status_value TEXT, seen_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_cashflow_partner ON cashflow(partner_id, trans_date);
-- Sổ quỹ đầy đủ (mọi loại phiếu thu / chi như màn Sổ quỹ của KiotViet). Bảng cashflow ở trên chỉ giữ phiếu của khách để tính công nợ.
CREATE TABLE IF NOT EXISTS cashbook (
  id INTEGER PRIMARY KEY, code TEXT, trans_date TEXT, amount REAL,
  partner_type TEXT,           -- C khách hàng · S nhà cung cấp · U nhân viên · D đối tác giao hàng · O khác
  partner_id INTEGER, partner_name TEXT, method TEXT, cash_group TEXT, description TEXT,
  branch_id INTEGER, user_name TEXT, for_report INTEGER, status INTEGER, status_value TEXT, raw TEXT
);
CREATE INDEX IF NOT EXISTS ix_cashbook_date ON cashbook(trans_date);
-- Lô / hạn sử dụng của hàng hoá trên KiotViet (nạp lại toàn bộ mỗi lần đồng bộ)
CREATE TABLE IF NOT EXISTS product_batches (
  batch_id INTEGER, product_id INTEGER, batch_name TEXT, expire_date TEXT, on_hand REAL, branch_id INTEGER
);
CREATE INDEX IF NOT EXISTS ix_batches_product ON product_batches(product_id);
-- Tồn của từng hàng ở từng chi nhánh / kho KiotViet (nạp lại toàn bộ mỗi lần đồng bộ; products.on_hand là tổng mọi kho)
CREATE TABLE IF NOT EXISTS product_stock (
  product_id INTEGER, branch_id INTEGER, branch_name TEXT, on_hand REAL, reserved REAL, cost REAL,
  PRIMARY KEY (product_id, branch_id)
);
-- Tồn KiotViet cuối ngày (tổng mọi kho, chỉ mã tồn khác 0): ghi lại ở mỗi lượt đồng bộ hàng hoá trong ngày, lượt cuối ngày là tồn cuối ngày.
-- Dùng cho Đối chiếu VAT (app/vat.py) khi so tồn MISA cuối kỳ với tồn KiotViet cùng ngày — KiotViet không cho đọc tồn của ngày đã qua.
CREATE TABLE IF NOT EXISTS kv_stock_daily (d TEXT, product_id INTEGER, code TEXT, on_hand REAL, PRIMARY KEY (d, product_id));
-- Phiếu nhập hàng (kind nhap, status 3 = đã nhập) / trả hàng nhập (tra_nhap, status 1 = đã trả) KiotViet, từng dòng hàng: Đối chiếu VAT tính ngược
-- tồn của ngày đã qua (vat.sync_moves lấy lại được từ KiotViet nên không sao lưu)
CREATE TABLE IF NOT EXISTS kv_moves (kind TEXT, doc_id INTEGER, line INTEGER, doc_code TEXT, at TEXT, status INTEGER, branch_id INTEGER,
  product_id INTEGER, code TEXT, qty REAL, PRIMARY KEY (kind, doc_id, line));
CREATE INDEX IF NOT EXISTS idx_kv_moves_at ON kv_moves(at);
-- Đối chiếu VAT (app/vat.py): file "Tổng hợp tồn kho" MISA / "Xuất nhập tồn" KiotViet kế toán tải lên theo kỳ (src misa | kiot),
-- các dòng của file, và ghép tay mã MISA → mã KiotViet (quy đổi 1 đơn vị KiotViet = factor đơn vị MISA; skip = không phải hàng bán)
CREATE TABLE IF NOT EXISTS vat_files (id INTEGER PRIMARY KEY AUTOINCREMENT, src TEXT, d1 TEXT, d2 TEXT, name TEXT, n INTEGER,
  at TEXT, by TEXT, by_name TEXT, warn TEXT);
CREATE TABLE IF NOT EXISTS vat_rows (file_id INTEGER, code TEXT, name TEXT, unit TEXT,
  q0 REAL, v0 REAL, qi REAL, vi REAL, qo REAL, vo REAL, q1 REAL, v1 REAL);
CREATE INDEX IF NOT EXISTS ix_vat_rows_file ON vat_rows(file_id);
CREATE TABLE IF NOT EXISTS vat_map (misa_code TEXT PRIMARY KEY, kiot_code TEXT, factor REAL, skip INTEGER DEFAULT 0, note TEXT, at TEXT, by TEXT);
-- Quét mã hoá đơn ở kho: ai đóng / giao vận chuyển đơn nào, lúc nào (đo số đơn và nhịp làm của nhân viên kho)
CREATE TABLE IF NOT EXISTS pack_scans (
  id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT, step TEXT,     -- step: packed (đóng xong) | shipped (giao vận chuyển)
  username TEXT, at TEXT, note TEXT, void INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_pack_code ON pack_scans(code);
-- OKR (docs/okr/PLAN.md): chu kỳ năm / quý → mục tiêu công ty / phòng / cá nhân (vòng đời duyệt) → KR → check-in nối tiếp
CREATE TABLE IF NOT EXISTS okr_cycles (
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, kind TEXT DEFAULT 'quarter', parent_id INTEGER, start_d TEXT, end_d TEXT,
  status TEXT DEFAULT 'open', remind_on INTEGER DEFAULT 1, remind_dow INTEGER DEFAULT 4, remind_hour INTEGER DEFAULT 14,
  due_dow INTEGER DEFAULT 4, due_hour INTEGER DEFAULT 18, holidays TEXT, created TEXT, created_by TEXT
);
CREATE TABLE IF NOT EXISTS okr_objectives (
  id INTEGER PRIMARY KEY AUTOINCREMENT, cycle_id INTEGER REFERENCES okr_cycles(id), level TEXT, dept TEXT, owner TEXT, title TEXT, note TEXT,
  parent_id INTEGER, kind TEXT DEFAULT 'aspirational', weight REAL, visibility TEXT DEFAULT 'private', status TEXT DEFAULT 'draft',
  version INTEGER DEFAULT 1, prev_id INTEGER, review TEXT, position INTEGER DEFAULT 0, created TEXT, created_by TEXT,
  submitted_by TEXT, approved_by TEXT, approved_at TEXT, updated TEXT
);
CREATE INDEX IF NOT EXISTS ix_okr_obj ON okr_objectives(cycle_id, level, dept, owner, status);
CREATE TABLE IF NOT EXISTS okr_krs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, obj_id INTEGER REFERENCES okr_objectives(id), title TEXT, owner TEXT, unit TEXT, kind TEXT DEFAULT 'number',
  start_val REAL DEFAULT 0, target REAL, current REAL, metric TEXT DEFAULT 'manual', params TEXT, weight REAL, due_d TEXT, dict TEXT,
  collaborators TEXT, binary_done INTEGER DEFAULT 0, verified_by TEXT, version INTEGER DEFAULT 1, position INTEGER DEFAULT 0, created TEXT, updated TEXT
);
CREATE INDEX IF NOT EXISTS ix_okr_kr ON okr_krs(obj_id, owner);
CREATE TABLE IF NOT EXISTS okr_alignments (id INTEGER PRIMARY KEY AUTOINCREMENT, obj_id INTEGER, parent_id INTEGER);
CREATE TABLE IF NOT EXISTS okr_checkins (
  id INTEGER PRIMARY KEY AUTOINCREMENT, kr_id INTEGER REFERENCES okr_krs(id), at TEXT, by TEXT, value REAL, prev_value REAL, confidence INTEGER,
  result TEXT, obstacle TEXT, next_step TEXT, reason TEXT, link TEXT, correction_of INTEGER, nonce TEXT, note TEXT
);
CREATE INDEX IF NOT EXISTS ix_okr_ci ON okr_checkins(kr_id, at);
CREATE UNIQUE INDEX IF NOT EXISTS ux_okr_ci_nonce ON okr_checkins(nonce) WHERE nonce IS NOT NULL;
CREATE TABLE IF NOT EXISTS okr_milestones (id INTEGER PRIMARY KEY AUTOINCREMENT, kr_id INTEGER, title TEXT, weight REAL, verified_by TEXT, verified_at TEXT, position INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS okr_approvals (id INTEGER PRIMARY KEY AUTOINCREMENT, obj_id INTEGER, action TEXT, by TEXT, note TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS okr_revisions (id INTEGER PRIMARY KEY AUTOINCREMENT, obj_id INTEGER, kr_id INTEGER, changes TEXT, status TEXT, by TEXT, at TEXT,
  decided_by TEXT, decided_at TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS okr_comments (id INTEGER PRIMARY KEY AUTOINCREMENT, obj_id INTEGER, kr_id INTEGER, by TEXT, text TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS okr_evidence (id INTEGER PRIMARY KEY AUTOINCREMENT, kr_id INTEGER, checkin_id INTEGER, url TEXT, name TEXT, by TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS okr_support (id INTEGER PRIMARY KEY AUTOINCREMENT, kr_id INTEGER, checkin_id INTEGER, from_user TEXT, to_user TEXT, text TEXT,
  due_d TEXT, status TEXT DEFAULT 'open', response TEXT, resolved_by TEXT, resolved_at TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS okr_reminders (id INTEGER PRIMARY KEY AUTOINCREMENT, kr_id INTEGER, slot TEXT, at TEXT, UNIQUE(kr_id, slot));
CREATE TABLE IF NOT EXISTS okr_snapshots (id INTEGER PRIMARY KEY AUTOINCREMENT, cycle_id INTEGER, data TEXT, at TEXT, by TEXT, reason TEXT);
CREATE TABLE IF NOT EXISTS okr_audit (id INTEGER PRIMARY KEY AUTOINCREMENT, entity TEXT, entity_id INTEGER, action TEXT, by TEXT, at TEXT, detail TEXT);
CREATE INDEX IF NOT EXISTS ix_okr_audit ON okr_audit(entity, entity_id);
CREATE TABLE IF NOT EXISTS okr_delegations (id INTEGER PRIMARY KEY AUTOINCREMENT, from_user TEXT, to_user TEXT, until_d TEXT, at TEXT, by TEXT);
-- Check-in tuần của từng người (nháp thứ Sáu → gửi → chốt sau 1-1 với trưởng phòng → nhân viên xác nhận)
CREATE TABLE IF NOT EXISTS okr_weekly (id INTEGER PRIMARY KEY AUTOINCREMENT, cycle_id INTEGER, username TEXT, dept TEXT, week_d TEXT,
  status TEXT DEFAULT 'draft', done_text TEXT, obstacle TEXT, support TEXT, next_plan TEXT, confidence INTEGER, items TEXT, mgr_items TEXT,
  mgr_note TEXT, actions TEXT, reviewer TEXT, staff_reply TEXT, created TEXT, updated TEXT, submitted_at TEXT, reviewed_at TEXT, confirmed_at TEXT,
  version INTEGER DEFAULT 1, UNIQUE(cycle_id, username, week_d));
CREATE INDEX IF NOT EXISTS ix_pack_at ON pack_scans(at);
-- Hạn nợ riêng của từng khách (số ngày được nợ); khách không có dòng ở đây dùng hạn chung
CREATE TABLE IF NOT EXISTS debt_terms (customer_id INTEGER PRIMARY KEY, days INTEGER, note TEXT, updated TEXT, updated_by TEXT);
-- Nhật ký đổi hạn nợ (debt_score.log_terms): cột pen_days (số ngày được nợ chấm phạt) / limit_amount (hạn mức) / days (hạn nợ trang Công nợ),
-- src = file | paste (nhập file đăng ký hạn nợ) | tay (sửa từng khách) | sheet (dán ở trang Công nợ)
CREATE TABLE IF NOT EXISTS debt_terms_log (id INTEGER PRIMARY KEY AUTOINCREMENT, customer_id INTEGER, field TEXT, old REAL, new REAL, src TEXT,
  by_user TEXT, by_name TEXT, at TEXT);
-- Chấm công nợ (app/debt_score.py): mỗi tháng 2 đợt — rid "YYYY-MM-1" (Lần 1, mốc ngày 15) | "YYYY-MM-2" (Lần 2, mốc cuối tháng).
-- debt_score_rounds: nháp / đã chốt, trial = tính thử (trước đợt bắt đầu), cfg = quy tắc dùng lúc tính, sum = tổng theo sale, hash = dấu số
-- để biết có đổi; debt_score_rows: bản chụp từng khách (JSON data: nợ tại mốc, ân hạn, số ngày / hạn mức đang dùng, quá hạn, mức, tiền phạt,
-- trạng thái) — đợt đã chốt đọc từ đây, không tính lại; debt_score_edits: sửa tay theo khách (điều chỉnh, miễn, 6.1, sửa tiền phạt, đổi sale,
-- ghi chú, số ngày quá hạn tới mốc late_set + late_note — giữ khi tính lại; số ngày quá hạn sửa được cả khi đợt chưa có nháp, từ Xem trước);
-- debt_score_log: tạo / tính lại / sửa / chốt / mở lại (mở lại: data = bản đã chốt; rid 'cfg' = đổi quy tắc).
-- sale_keep: {id khách: sale tại mốc} ghi ở lần tính đầu — tính lại giữ nguyên nếu không có lịch sử đổi sale sau mốc (đổi hàng loạt / về
-- "(Chưa gán)" không có trong cust_sale_log)
CREATE TABLE IF NOT EXISTS debt_score_rounds (rid TEXT PRIMARY KEY, ym TEXT, part INTEGER, mark_d TEXT, grace_end TEXT, trial INTEGER DEFAULT 0,
  status TEXT DEFAULT 'draft', cfg TEXT, sum TEXT, hash TEXT, sync_at TEXT, computed_at TEXT, checked_at TEXT, created_at TEXT, created_by TEXT,
  closed_at TEXT, closed_by TEXT, closed_by_name TEXT, reopen_n INTEGER DEFAULT 0, sale_keep TEXT);
CREATE TABLE IF NOT EXISTS debt_score_rows (rid TEXT, customer_id INTEGER, sale TEXT, team TEXT, status TEXT, fine REAL DEFAULT 0, data TEXT,
  PRIMARY KEY(rid, customer_id));
CREATE TABLE IF NOT EXISTS debt_score_edits (rid TEXT, customer_id INTEGER, data TEXT, by_user TEXT, by_name TEXT, at TEXT, PRIMARY KEY(rid, customer_id));
CREATE TABLE IF NOT EXISTS debt_score_log (id INTEGER PRIMARY KEY AUTOINCREMENT, rid TEXT, customer_id INTEGER, action TEXT, by_user TEXT, by_name TEXT,
  at TEXT, note TEXT, data TEXT);
CREATE INDEX IF NOT EXISTS ix_debt_score_log ON debt_score_log(rid, id);
-- Quà sinh nhật: mỗi khách một dòng cho mỗi năm
CREATE TABLE IF NOT EXISTS birthday_gifts (
  id INTEGER PRIMARY KEY AUTOINCREMENT, customer_id INTEGER, year INTEGER, gift INTEGER DEFAULT 0, gift_name TEXT,
  budget REAL DEFAULT 0, spent REAL DEFAULT 0, vat INTEGER DEFAULT 0, photo TEXT, invoice_link TEXT, note TEXT,
  updated TEXT, updated_by TEXT, UNIQUE(customer_id, year)
);
-- Cảm nghĩ video hằng tuần (bot Zalo trong nhóm sale đẩy về, hoặc viết thẳng trên CRM). kind: note = cảm nghĩ, topic = video của tuần
CREATE TABLE IF NOT EXISTS cn_posts (
  id INTEGER PRIMARY KEY AUTOINCREMENT, msg_id TEXT UNIQUE, chat_id TEXT, zalo_id TEXT, zalo_name TEXT, username TEXT,
  text TEXT, at TEXT, week TEXT, kind TEXT DEFAULT 'note', url TEXT, src TEXT DEFAULT 'zalo'
);
CREATE INDEX IF NOT EXISTS ix_cn_week ON cn_posts(week);
CREATE TABLE IF NOT EXISTS cn_people (zalo_id TEXT PRIMARY KEY, zalo_name TEXT, username TEXT);
-- Trợ lý hỏi đáp số liệu (app/ai.py): lịch sử câu hỏi
CREATE TABLE IF NOT EXISTS ai_log (id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, username TEXT, question TEXT, answer TEXT,
  tools TEXT, model TEXT, in_tok INTEGER, out_tok INTEGER, ms INTEGER, ok INTEGER);
CREATE INDEX IF NOT EXISTS ix_ai_log ON ai_log(username, at);
-- Quản trị nhân sự: hồ sơ, hợp đồng, tuyển dụng, đánh giá định kỳ (app/hrm.py)
CREATE TABLE IF NOT EXISTS hr_profiles (id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT, name TEXT, username TEXT, dept TEXT, title TEXT,
  status TEXT DEFAULT 'working', join_date TEXT, leave_date TEXT, birthday TEXT, phone TEXT, email TEXT, gender TEXT, manager TEXT,
  data TEXT, docs TEXT, created TEXT, updated TEXT, updated_by TEXT);
CREATE TABLE IF NOT EXISTS hr_contracts (id INTEGER PRIMARY KEY AUTOINCREMENT, profile_id INTEGER, kind TEXT, no TEXT, start TEXT, end TEXT,
  salary REAL, allowance REAL, ins_salary REAL, status TEXT DEFAULT 'active', files TEXT, note TEXT, created TEXT, created_by TEXT, updated TEXT);
CREATE TABLE IF NOT EXISTS hr_jobs (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, dept TEXT, qty INTEGER DEFAULT 1, deadline TEXT, salary TEXT,
  descr TEXT, status TEXT DEFAULT 'open', owner TEXT, created TEXT, updated TEXT);
CREATE TABLE IF NOT EXISTS hr_candidates (id INTEGER PRIMARY KEY AUTOINCREMENT, job_id INTEGER, name TEXT, phone TEXT, email TEXT, birthday TEXT,
  source TEXT, stage TEXT DEFAULT 'new', pool INTEGER DEFAULT 0, rating INTEGER, files TEXT, note TEXT, interview_at TEXT, interviewer TEXT,
  log TEXT, profile_id INTEGER, created TEXT, created_by TEXT, updated TEXT);
CREATE TABLE IF NOT EXISTS hr_reviews (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, d1 TEXT, d2 TEXT, form TEXT, status TEXT DEFAULT 'open',
  self_eval INTEGER DEFAULT 1, need_mgr INTEGER DEFAULT 1, kpi_weight REAL DEFAULT 0, deadline TEXT, created TEXT, created_by TEXT);
CREATE TABLE IF NOT EXISTS hr_review_items (id INTEGER PRIMARY KEY AUTOINCREMENT, review_id INTEGER, profile_id INTEGER, username TEXT, reviewer TEXT,
  self TEXT, mgr TEXT, self_at TEXT, mgr_at TEXT, status TEXT, score REAL, rank TEXT, kpi REAL, final_note TEXT, updated TEXT);
-- Đào tạo (app/training.py): khoá học → tài liệu. kind: video | file (tệp ở <thư mục DB>/training/<file_id>, tên gốc ở name) | link (url ngoài)
CREATE TABLE IF NOT EXISTS training_courses (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, note TEXT, position INTEGER DEFAULT 0,
  created TEXT, created_by TEXT, updated TEXT, updated_by TEXT);
CREATE TABLE IF NOT EXISTS training_items (id INTEGER PRIMARY KEY AUTOINCREMENT, course_id INTEGER, kind TEXT, title TEXT, note TEXT,
  position INTEGER DEFAULT 0, file_id TEXT, name TEXT, mime TEXT, bytes INTEGER, url TEXT, created TEXT, created_by TEXT, created_name TEXT,
  updated TEXT, updated_by TEXT);
CREATE INDEX IF NOT EXISTS ix_training_items ON training_items(course_id, position);

-- Thao tác trợ lý soạn sẵn, chờ người dùng bấm Xác nhận (app/ai_act.py)
-- Bản tin sáng của trợ lý (app/ai_brief.py): mỗi người nhận một bản / ngày (bấm "Tạo lại" thì thêm bản mới)
CREATE TABLE IF NOT EXISTS ai_brief (id INTEGER PRIMARY KEY AUTOINCREMENT, d TEXT, username TEXT, text TEXT, data TEXT, created TEXT);
CREATE INDEX IF NOT EXISTS ix_ai_brief ON ai_brief(username, d);
CREATE TABLE IF NOT EXISTS ai_actions (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT, tool TEXT, summary TEXT, method TEXT, path TEXT,
  body TEXT, status TEXT DEFAULT 'pending', result TEXT, created TEXT, done_at TEXT);

-- Đăng bài (app/dangbai.py): fanpage công ty (token page là khoá bí mật, không trả ra giao diện), người đăng bài nhóm,
-- ghi chú / nhãn sản phẩm cho AI, lịch bài. kind: page = CRM tự đăng fanpage · group = sale tự đăng vào nhóm Facebook
CREATE TABLE IF NOT EXISTS fbp_pages (page_id TEXT PRIMARY KEY, name TEXT, token TEXT, active INTEGER DEFAULT 0, slots TEXT DEFAULT '09:00,20:00',
  topic TEXT DEFAULT '', style TEXT DEFAULT '', footer TEXT DEFAULT '', approvers TEXT DEFAULT '', updated TEXT, updated_by TEXT);
CREATE TABLE IF NOT EXISTS fbp_people (username TEXT PRIMARY KEY, active INTEGER DEFAULT 1, slots TEXT DEFAULT '09:30,15:30', topic TEXT DEFAULT '',
  signature TEXT DEFAULT '', groups TEXT DEFAULT '', updated TEXT, updated_by TEXT);
CREATE TABLE IF NOT EXISTS fbp_products (code TEXT PRIMARY KEY, note TEXT DEFAULT '', tags TEXT DEFAULT '', off INTEGER DEFAULT 0,
  images TEXT DEFAULT '[]', updated TEXT, updated_by TEXT);
CREATE TABLE IF NOT EXISTS fbp_posts (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, target TEXT, d TEXT, at TEXT, product TEXT DEFAULT '',
  text TEXT DEFAULT '', images TEXT DEFAULT '[]', status TEXT DEFAULT 'draft', ai INTEGER DEFAULT 0, fb_id TEXT DEFAULT '', link TEXT DEFAULT '',
  error TEXT DEFAULT '', reminded TEXT DEFAULT '', created TEXT, created_by TEXT, approved TEXT DEFAULT '', approved_by TEXT DEFAULT '',
  posted TEXT DEFAULT '', updated TEXT DEFAULT '', updated_by TEXT DEFAULT '');
CREATE INDEX IF NOT EXISTS ix_fbp_posts_d ON fbp_posts(d);
CREATE INDEX IF NOT EXISTS ix_fbp_posts_due ON fbp_posts(status, at);

-- Zalo sale (app/zalo.py): nick Zalo công ty cấp chạy trên máy Zalo ẩn (ZL-CRM) — CRM chỉ lưu metadata, KHÔNG lưu nội dung tin.
-- zl_accounts: nick ↔ tài khoản CRM (quản lý ghép tay); zl_msgs: giờ nhắn / ai gửi / loại tin (giữ 45 ngày); zl_convs: hội thoại → nick, tên khách;
-- zl_status: lịch kết nối của nick; zl_friends: bạn mới; zl_turns: lượt khách nhắn → lần trả lời đầu (phút làm việc, trạng thái, miễn);
-- zl_daily: số theo ngày × nick (sale chụp tại ngày đó); zl_posts: lượt đăng bài vào nhóm Zalo (giới hạn / nick / ngày)
CREATE TABLE IF NOT EXISTS zl_accounts (account_id TEXT PRIMARY KEY, name TEXT DEFAULT '', phone TEXT DEFAULT '', zalo_uid TEXT DEFAULT '',
  status TEXT DEFAULT '', last_connected TEXT DEFAULT '', username TEXT DEFAULT '', active INTEGER DEFAULT 1, seen TEXT, updated TEXT, updated_by TEXT);
CREATE TABLE IF NOT EXISTS zl_msgs (id TEXT PRIMARY KEY, account_id TEXT, conv_id TEXT, thread TEXT, ext_id TEXT DEFAULT '', contact_id TEXT DEFAULT '',
  sender TEXT, via TEXT DEFAULT 'user', ctype TEXT DEFAULT 'text', at TEXT, deleted INTEGER DEFAULT 0, backfill INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS ix_zl_msgs_at ON zl_msgs(at);
CREATE INDEX IF NOT EXISTS ix_zl_msgs_conv ON zl_msgs(conv_id, at);
CREATE TABLE IF NOT EXISTS zl_convs (conv_id TEXT PRIMARY KEY, account_id TEXT, thread TEXT, ext_id TEXT DEFAULT '', name TEXT DEFAULT '',
  phone TEXT DEFAULT '', last_at TEXT);
CREATE TABLE IF NOT EXISTS zl_status (account_id TEXT, status TEXT, started TEXT, ended TEXT, reason TEXT DEFAULT '', PRIMARY KEY(account_id, started));
CREATE TABLE IF NOT EXISTS zl_friends (account_id TEXT, contact_id TEXT, name TEXT DEFAULT '', at TEXT, PRIMARY KEY(account_id, contact_id));
CREATE TABLE IF NOT EXISTS zl_turns (id INTEGER PRIMARY KEY AUTOINCREMENT, account_id TEXT, conv_id TEXT, in_id TEXT, sale TEXT DEFAULT '', d TEXT,
  in_at TEXT, due_at TEXT, out_at TEXT, wmin INTEGER DEFAULT 0,
  state TEXT,                      -- ontime đúng hạn | slow chậm (cả chưa trả lời mà quá hạn) | wait chưa tới hạn | nodata nick mất kết nối lúc khách chờ
  exempt INTEGER DEFAULT 0, exempt_by TEXT DEFAULT '', exempt_note TEXT DEFAULT '', exempt_at TEXT DEFAULT '', updated TEXT,
  UNIQUE(account_id, conv_id, in_id));
CREATE INDEX IF NOT EXISTS ix_zl_turns_d ON zl_turns(d, sale);
CREATE INDEX IF NOT EXISTS ix_zl_turns_in ON zl_turns(in_at);
CREATE TABLE IF NOT EXISTS zl_daily (d TEXT, account_id TEXT, sale TEXT DEFAULT '', greet INTEGER DEFAULT 0, rounds INTEGER DEFAULT 0,
  friends INTEGER DEFAULT 0, calls INTEGER DEFAULT 0, msg_in INTEGER DEFAULT 0, msg_out INTEGER DEFAULT 0, turns INTEGER DEFAULT 0, ontime INTEGER DEFAULT 0,
  slow INTEGER DEFAULT 0, wait INTEGER DEFAULT 0, nodata INTEGER DEFAULT 0, exempt INTEGER DEFAULT 0, offline_min INTEGER DEFAULT 0,
  final INTEGER DEFAULT 0, at TEXT, PRIMARY KEY(d, account_id));
CREATE INDEX IF NOT EXISTS ix_zl_daily_sale ON zl_daily(sale, d);
CREATE TABLE IF NOT EXISTS zl_posts (id INTEGER PRIMARY KEY AUTOINCREMENT, post_id INTEGER, account_id TEXT, d TEXT, at TEXT, groups INTEGER DEFAULT 0,
  ok INTEGER DEFAULT 0, result TEXT DEFAULT '[]', by_user TEXT DEFAULT '');
CREATE INDEX IF NOT EXISTS ix_zl_posts ON zl_posts(account_id, d);
-- zl_todo_groups / zl_group_days: tab "Nhóm to-do" cũ (ghép nhóm Zalo cho Nhóm sỉ riêng / Nhóm content / Nhóm tư liệu ảnh — tự đếm thành viên
-- mới / số bài). Đã bỏ 28/12/2026 (các việc đó sale báo tay); bảng giữ nguyên dữ liệu cũ, CRM không đọc / ghi nữa
CREATE TABLE IF NOT EXISTS zl_todo_groups (sale TEXT, item TEXT, account_id TEXT, group_id TEXT, name TEXT DEFAULT '', updated TEXT, updated_by TEXT,
  PRIMARY KEY(sale, item, account_id, group_id));
CREATE TABLE IF NOT EXISTS zl_group_days (d TEXT, account_id TEXT, group_id TEXT, m_first INTEGER, m_last INTEGER, posts INTEGER DEFAULT 0, at TEXT,
  PRIMARY KEY(d, account_id, group_id));
-- zl_labels: thẻ phân loại Zalo của từng nick (Nội Bộ Cty, KHÁCH VIP…) đọc từ máy Zalo — tên, màu, các hội thoại gắn thẻ (threads = mã hội thoại
-- phía Zalo; groups = phần của threads là nhóm — chỉ id nhóm khách vào fullGroupIds khi đọc tin). Bộ nhớ đệm đọc lại được (không sao lưu): lọc
-- tab Tin nhắn; theo ⚙ quyết định nhóm khách theo dõi trả lời, nhóm cộng đồng (to-do) và hội thoại nội bộ không tính (zl_turns.skip_label)
CREATE TABLE IF NOT EXISTS zl_labels (account_id TEXT, label_id TEXT, name TEXT DEFAULT '', color TEXT DEFAULT '', emoji TEXT DEFAULT '',
  threads TEXT DEFAULT '[]', groups TEXT DEFAULT '[]', n INTEGER DEFAULT 0, pos INTEGER DEFAULT 0, at TEXT, PRIMARY KEY(account_id, label_id));
-- zl_group_pick: NGOẠI LỆ quản lý sửa tay cho từng nick ở Zalo sale › Nick Zalo › Chọn nhóm (nhập tay, dùng chung cho mọi người xem) — phần
-- TRẢ LỜI KHÁCH: mode include = nhóm tính trả lời cho sale của nick này (nick khác chỉ tính tự động thì thôi tính nhóm đó), exclude = không tính
-- cho nick này. Không có dòng = tự động: nhóm của ai theo tên nhóm («… – <tên viết tắt> LyByn»), không theo quy ước thì theo thẻ nhóm khách.
-- Dòng của bản trước (chưa có cột mode) = include. group_id = groupId máy Zalo (= externalThreadId của hội thoại nhóm)
CREATE TABLE IF NOT EXISTS zl_group_pick (account_id TEXT, group_id TEXT, name TEXT DEFAULT '', picked_by TEXT DEFAULT '', picked_at TEXT DEFAULT '',
  PRIMARY KEY(account_id, group_id));
-- zl_owner_alias: tên viết tắt của sale trong tên nhóm khách (đã làm gọn: chữ thường bỏ dấu) → tên sale CRM, quản lý ghép một lần ở Chọn nhóm
-- khi CRM chưa nhận ra (sale '' = không phải tên sale: nhóm đó theo thẻ). Nhập tay — có sao lưu
CREATE TABLE IF NOT EXISTS zl_owner_alias (short TEXT PRIMARY KEY, name TEXT DEFAULT '', sale TEXT DEFAULT '', by TEXT DEFAULT '', at TEXT DEFAULT '');
-- zl_groups: danh sách nhóm của từng nick (GET /groups của máy Zalo: tên, số thành viên) — bộ nhớ đệm đọc lại được (không sao lưu): nhóm của ai
-- theo tên nhóm (trả lời khách), nhóm tư liệu (to-do Nhóm tư liệu ảnh), Chọn nhóm khi máy Zalo không trả lời
CREATE TABLE IF NOT EXISTS zl_groups (account_id TEXT, group_id TEXT, name TEXT DEFAULT '', members INTEGER DEFAULT 0, at TEXT,
  PRIMARY KEY(account_id, group_id));
-- Ra mắt sản phẩm (app/launch.py): mỗi lần ra mắt có ngày D; việc lưu hạn TƯƠNG ĐỐI (số ngày so với D) nên đổi D thì mọi hạn dời theo.
-- Bảng riêng, không dùng chung với Sự kiện lớn. Khung mẫu ở meta launch_frame, cài đặt vai ở meta launch_roles. Nhập tay — có sao lưu
CREATE TABLE IF NOT EXISTS launches (
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, d TEXT,      -- d = ngày ra mắt YYYY-MM-DD
  status TEXT DEFAULT 'run',       -- run Đang chạy | done Đã ra mắt | stop Dừng (hai trạng thái sau thôi nhắc việc)
  lead_user TEXT,                  -- người điều phối (mặc định tài khoản vai KD)
  roles TEXT,                      -- JSON {mã vai: tài khoản} của lần này (TM, KD, QT, BGD, MKT…)
  note TEXT, rev INTEGER DEFAULT 0, -- rev: số lần sửa đầu lần ra mắt, chống ghi đè
  created TEXT, created_by TEXT, updated TEXT, updated_by TEXT
);
CREATE TABLE IF NOT EXISTS launch_products (
  id INTEGER PRIMARY KEY AUTOINCREMENT, launch_id INTEGER, name TEXT, code TEXT, note TEXT, position INTEGER DEFAULT 0,
  removed INTEGER DEFAULT 0, created TEXT, created_by TEXT
);
CREATE INDEX IF NOT EXISTS ix_launch_products ON launch_products(launch_id);
CREATE TABLE IF NOT EXISTS launch_tasks (
  id INTEGER PRIMARY KEY AUTOINCREMENT, launch_id INTEGER,
  code TEXT,                       -- mã việc trong khung mẫu (t60a…); việc thêm riêng: x + số
  kind TEXT DEFAULT 'task',        -- task việc | remind mốc nhắc (chỉ nhắc) | ms mốc (vd ngày ra mắt)
  ms INTEGER, start INTEGER, off INTEGER,   -- nhánh mốc, ngày bắt đầu (trống = chưa đặt), hạn: số ngày so với ngày D
  role TEXT, owner_user TEXT, text TEXT, note TEXT,
  deps TEXT,                       -- JSON id các việc phải xong trước (chờ việc)
  need TEXT,                       -- JSON loại tệp mỗi sản phẩm phải có (launch.FILE_KINDS)
  status TEXT DEFAULT 'todo',      -- todo | done | skip
  done_at TEXT, done_by TEXT,
  told TEXT,                       -- dấu đã nhắc gần nhất: soon:ngày hạn | today:ngày hạn | late:ngày hạn:hôm nay | remind:ngày
  position INTEGER DEFAULT 0, removed INTEGER DEFAULT 0, updated TEXT, updated_by TEXT
);
CREATE INDEX IF NOT EXISTS ix_launch_tasks ON launch_tasks(launch_id);
CREATE INDEX IF NOT EXISTS ix_launch_tasks_owner ON launch_tasks(owner_user);
-- Tệp theo sản phẩm (product_id trống = chung cả lần) và loại; file_id = tệp trong kho files.DIR (mã lc.…), hoặc url = link https dán vào
CREATE TABLE IF NOT EXISTS launch_files (
  id INTEGER PRIMARY KEY AUTOINCREMENT, launch_id INTEGER, product_id INTEGER, task_id INTEGER, kind TEXT,
  file_id TEXT, url TEXT, name TEXT, mime TEXT, bytes INTEGER, by_user TEXT, by_name TEXT, at TEXT,
  removed INTEGER DEFAULT 0, removed_by TEXT, removed_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_launch_files ON launch_files(launch_id);
-- Nhật ký + trao đổi (kind = comment) của lần ra mắt
CREATE TABLE IF NOT EXISTS launch_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT, launch_id INTEGER, task_id INTEGER, kind TEXT, content TEXT, username TEXT, author TEXT, at TEXT
);
CREATE INDEX IF NOT EXISTS ix_launch_log ON launch_log(launch_id);
"""


def connect():
    con = sqlite3.connect(config.DB_PATH, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA busy_timeout=20000")   # chờ tối đa 20s khi DB đang bận (lúc đồng bộ)
    con.execute("PRAGMA synchronous=NORMAL")
    return con


def init():
    with connect() as con:
        con.executescript(SCHEMA)
        # nâng cấp nhẹ cho DB cũ
        tcols = [r[1] for r in con.execute("PRAGMA table_info(ts_people)")]
        for c in ("code", "level", "form"):        # mã NV, cấp bậc, hình thức làm việc (bảng Đăng ký lịch làm)
            if c not in tcols:
                con.execute(f"ALTER TABLE ts_people ADD COLUMN {c} TEXT")
        dtcols = [r[1] for r in con.execute("PRAGMA table_info(debt_terms)")]
        if "limit_amount" not in dtcols:
            con.execute("ALTER TABLE debt_terms ADD COLUMN limit_amount REAL")      # hạn mức tiền được nợ của khách (KPI công nợ, chấm công nợ)
        if "pen_days" not in dtcols:
            # số ngày được nợ dùng cho CHẤM CÔNG NỢ (app/debt_score.py, file đăng ký hạn nợ: 3 / 7 / 15 / 30) — riêng với cột days (hạn nợ của
            # trang Công nợ, Nhắc công nợ, KPI) để nhập hạn chấm phạt không làm đổi tuổi nợ / việc nhắc / KPI đang chạy
            con.execute("ALTER TABLE debt_terms ADD COLUMN pen_days INTEGER")
        if "seen_at" not in [r[1] for r in con.execute("PRAGMA table_info(cashflow)")]:
            con.execute("ALTER TABLE cashflow ADD COLUMN seen_at TEXT")          # lúc CRM thấy phiếu thu lần đầu (chấm công nợ: phiếu lập lùi ngày)
        if "sale_keep" not in [r[1] for r in con.execute("PRAGMA table_info(debt_score_rounds)")]:
            con.execute("ALTER TABLE debt_score_rounds ADD COLUMN sale_keep TEXT")   # chấm công nợ: sale tại mốc ghi ở lần tính đầu
        if "rq_id" not in [r[1] for r in con.execute("PRAGMA table_info(pos_support)")]:
            con.execute("ALTER TABLE pos_support ADD COLUMN rq_id INTEGER")     # đề xuất duyệt chi phí: Kế toán bán hàng → sếp (pos.py)
        if "auto_to" not in [r[1] for r in con.execute("PRAGMA table_info(tasks)")]:
            con.execute("ALTER TABLE tasks ADD COLUMN auto_to TEXT")            # người CRM tự giao việc nhắc công nợ (debt_remind): khác assigned_to = đã có người giao lại
        cols = [r[1] for r in con.execute("PRAGMA table_info(notes)")]
        if "lead_id" not in cols:
            con.execute("ALTER TABLE notes ADD COLUMN lead_id INTEGER")
        # Bỏ cột raw không dùng ở invoices/products/orders -> DB nhẹ đi ~4 lần
        icols = [r[1] for r in con.execute("PRAGMA table_info(invoices)")]
        if "matched" not in [r[1] for r in con.execute("PRAGMA table_info(base_jobs)")]:
            con.execute("ALTER TABLE base_jobs ADD COLUMN matched TEXT")
        for t in ("invoices", "orders"):    # ghi chú KiotViet (khung giờ nhận…) + người nhận / SĐT / địa chỉ / đối tác giao hàng trên chứng từ
            have = [r[1] for r in con.execute(f"PRAGMA table_info({t})")]
            for c in ("description TEXT", "delivery_receiver TEXT", "delivery_phone TEXT", "delivery_address TEXT",
                      "delivery_partner TEXT", "delivery_weight REAL", "delivery_code TEXT"):
                if c.split()[0] not in have:
                    con.execute(f"ALTER TABLE {t} ADD COLUMN {c}")
        if "net_total" not in icols:
            con.execute("ALTER TABLE invoices ADD COLUMN net_total REAL")
            con.execute("DELETE FROM meta WHERE key='net_total_filled'")
        if not con.execute("SELECT 1 FROM meta WHERE key='net_total_filled'").fetchone():
            con.execute("""UPDATE invoices SET net_total = COALESCE(
                (SELECT SUM(d.sub_total) FROM invoice_details d WHERE d.invoice_id = invoices.id), total)""")
            con.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('net_total_filled','1')")
        pcols = [r[1] for r in con.execute("PRAGMA table_info(products)")]
        if "trade_mark" not in pcols:
            con.execute("ALTER TABLE products ADD COLUMN trade_mark TEXT")
            con.execute("DELETE FROM meta WHERE key='trade_mark_filled'")
        if "images" not in pcols:
            con.execute("ALTER TABLE products ADD COLUMN images TEXT")         # link ảnh sản phẩm KiotViet (JSON) – trang Đăng bài
        if "kind" not in pcols:
            con.execute("ALTER TABLE products ADD COLUMN kind INTEGER")        # loại KiotViet: 2 hàng hoá, 3 dịch vụ (không có tồn) – Đối chiếu VAT
        ccols = [r[1] for r in con.execute("PRAGMA table_info(customers)")]
        if "is_boss" not in ccols:
            con.execute("ALTER TABLE customers ADD COLUMN is_boss INTEGER DEFAULT 0")
        if "boss_no_kpi" not in ccols:
            con.execute("ALTER TABLE customers ADD COLUMN boss_no_kpi INTEGER DEFAULT 0")
        acols = [r[1] for r in con.execute("PRAGMA table_info(ai_log)")]
        for a in ("rating INTEGER", "feedback TEXT", "fixed INTEGER DEFAULT 0", "cache_tok INTEGER DEFAULT 0"):
            if a.split()[0] not in acols:
                con.execute(f"ALTER TABLE ai_log ADD COLUMN {a}")
        if "sheet_on" not in [r[1] for r in con.execute("PRAGMA table_info(work_recurring)")]:
            con.execute("ALTER TABLE work_recurring ADD COLUMN sheet_on INTEGER DEFAULT 1")   # cột "Bật" của mẫu bên Google Sheet
        dcols = [r[1] for r in con.execute("PRAGMA table_info(invoice_details)")]
        if "trade_mark" not in dcols:
            con.execute("ALTER TABLE invoice_details ADD COLUMN trade_mark TEXT")
        for t, adds in (("crm_users", ("dept TEXT", "active INTEGER DEFAULT 1", "ver INTEGER DEFAULT 0", "created TEXT", "last_login TEXT")),
                        ("campaign_entries", ("year_end TEXT",)),
                        ("campaign_transfers", ("lines TEXT",)),
                        ("pos_support", ("src TEXT",)),
                        # ai đặt chỉ tiêu / kế hoạch KPI tháng, lúc nào (đối chiếu khi trả thưởng)
                        ("kpi_targets", ("set_by TEXT", "set_at TEXT")),
                        ("kpi_plan", ("set_by TEXT", "set_at TEXT")),
                        # parts, link: các ý theo nhóm, liên kết quy trình / sự kiện (JSON), bài cũ để trống; named = người gửi cho hiện tên ở Thư viện
                        ("ls_posts", ("parts TEXT", "link TEXT", "named INTEGER")),
                        ("ls_rounds", ("pinged TEXT", "reminded TEXT")),       # lần báo gần nhất cho người tham gia; hạn đã được nhắc trước 1 ngày
                        ("ls_ideas", ("src TEXT", "grp TEXT")),                # src: form = người gửi viết theo nhóm grp, body = cả bài cũ; trống = LB AI tách
                        # BA xử lý đề nghị: status trống = chờ tiếp nhận; back = bước quay lại khi hết hoãn; reply = lý do người góp ý đọc được;
                        # r… = quy trình / bước của kết quả; applied = đã áp dụng thực tế (khác với chỉ đóng đề nghị)
                        ("ls_proposals", ("status TEXT", "owner TEXT", "back TEXT", "reply TEXT", "result TEXT", "rtpl TEXT", "rver INTEGER", "rstep_id TEXT",
                                          "rstep_name TEXT", "applied INTEGER", "got_at TEXT", "start_at TEXT", "end_at TEXT", "applied_at TEXT")),
                        ("care_members", ("src TEXT",)),
                        # nguồn số công nợ KPI theo ngày: '' = CRM tự chốt (snapshot), 'rebuild' = CRM tính bù từ lịch sử KiotViet,
                        # 'sheet' = nhập từ sheet KPI cũ (/api/kpiscore/import; dòng nhập trước khi có cột để '') — app/kpi_score.py
                        ("kpi_debt_daily", ("src TEXT",)),
                        # auto_src = 'zalo': số của việc ⚡ do CRM tự điền từ Zalo (người nhập số thì về '') — app/zalo.py
                        ("todo_checks", ("auto_src TEXT DEFAULT ''",)),
                        # first_reviewed_at: lần chấm đầu tiên (chấm lại / bỏ chấm không đổi) — To-do leader tính "chấm trong 48 giờ" theo lần này
                        ("todo_checks", ("first_reviewed_at TEXT",)),
                        # auto_grade = 'zalo' / 'dangbai': CRM đã tự chấm ô ⚡ lúc hết ngày theo số tự đếm (reviewed_by = zalo.AUTO_GRADER) — giữ khi
                        # trưởng nhóm sửa kết quả (không tính vào "chấm trong 48 giờ" của To-do leader); sale nhập đè số thì về '' (chấm tay như cũ)
                        ("todo_checks", ("auto_grade TEXT DEFAULT ''",)),
                        # calls: cuộc gọi Zalo đi; work_min: phút làm việc của ngày (0 = ngày nghỉ / lễ / CN — không tính vào trung bình)
                        ("zl_daily", ("calls INTEGER DEFAULT 0", "work_min INTEGER DEFAULT 0")),
                        # gone: lúc nick biến mất khỏi máy Zalo (gỡ / lưu trữ) — '' = còn; labels_at: lần CRM đọc thẻ phân loại của nick (bộ nhớ đệm
                        # zl_labels), labels_ok: máy Zalo có thẻ (1) / bản cũ chưa có (0), labels_ref: lần bấm "Lấy thẻ mới" (hỏi lại Zalo) gần nhất
                        # grp_track: các nhóm khách (thẻ nhóm khách) đã đọc tin thành viên — nhóm mới gắn thẻ thì đọc lại tin từ đầu khoảng chưa chốt
                        ("zl_accounts", ("gone TEXT DEFAULT ''", "labels_at TEXT DEFAULT ''", "labels_ok INTEGER DEFAULT 0", "labels_ref TEXT DEFAULT ''",
                                         "grp_track TEXT DEFAULT '[]'")),
                        # skip_label: lượt "không tính" — hội thoại gắn thẻ nội bộ ở ⚙ (Nội Bộ Cty, KHÁCH TEAM…: tên thẻ) hoặc nhóm đã thôi gắn thẻ nhóm
                        # khách ('-'); lượt này không bao giờ là chậm, không vào KPI Trả lời KH (tháng đã chốt KPI giữ nguyên); zl_daily.skipped: số lượt
                        # đó trong ngày. thread: user (chat 1-1) | group (nhóm khách — khách = thành viên không phải nick công ty)
                        ("zl_turns", ("skip_label TEXT DEFAULT ''", "thread TEXT DEFAULT 'user'")),
                        # cgroups: số nhóm cộng đồng khác nhau sale nhắn / đăng trong ngày (to-do "Nhóm cộng đồng Zalo"; rounds cũ = lượt đăng nhóm, bỏ)
                        ("zl_daily", ("skipped INTEGER DEFAULT 0", "cgroups INTEGER DEFAULT 0")),
                        # sender_uid: mã Zalo người gửi (trong nhóm khách: phân biệt tin của nick công ty khác với tin của khách)
                        ("zl_msgs", ("sender_uid TEXT DEFAULT ''",)),
                        # groups: id nhóm trong threads của thẻ (máy Zalo từ 3.3.4-lb.5) — chỉ id nhóm khách vào fullGroupIds, không UID khách 1-1
                        ("zl_labels", ("groups TEXT DEFAULT '[]'",)),
                        # mode: include (tính trả lời cho nick này — mọi dòng của bản trước) | exclude (không tính cho nick này)
                        ("zl_group_pick", ("mode TEXT DEFAULT 'include'",)),
                        # groups_at: lần CRM đọc danh sách nhóm của nick (bộ nhớ đệm zl_groups)
                        ("zl_accounts", ("groups_at TEXT DEFAULT ''",)),
                        # photos: số bài sale đăng vào nhóm tư liệu (tên nhóm có chữ TƯ LIỆU) trong ngày; photo_ok: nick ở trong nhóm tư liệu nào đó
                        # (không thì to-do Nhóm tư liệu ảnh sale báo tay)
                        ("zl_daily", ("photos INTEGER DEFAULT 0", "photo_ok INTEGER DEFAULT 0")),
                        # nơi đăng "Nhóm Zalo" của bài: nick, các nhóm [{id, name}], trạng thái ('' không có | wait chờ giờ | sending | done |
                        # part một số nhóm lỗi | failed | blocked bản thử / quản trị tắt), kết quả từng nhóm, lúc gửi, lỗi — app/zalo.py
                        # zl_ref: mã chống đăng trùng gửi kèm lệnh (externalRef) — giữ lại khi không rõ máy Zalo đã đăng chưa (hết giờ chờ) để gửi lại
                        # không trùng; zl_try_at: lúc bắt đầu gửi (bài kẹt "đang gửi" quá lâu → báo lỗi)
                        ("fbp_posts", ("zl_account TEXT DEFAULT ''", "zl_groups TEXT DEFAULT ''", "zl_state TEXT DEFAULT ''", "zl_result TEXT DEFAULT ''",
                                       "zl_at TEXT DEFAULT ''", "zl_error TEXT DEFAULT ''", "zl_ref TEXT DEFAULT ''", "zl_try_at TEXT DEFAULT ''")),
                        ("kpi_goals", ("mode TEXT DEFAULT 'manual'", "step REAL DEFAULT 0", "auto_from TEXT")),
                        ("events", ("goal TEXT", "targets TEXT", "lessons TEXT", "source_id INTEGER", "steps TEXT", "fields TEXT", "info TEXT", "rev INTEGER DEFAULT 0")),
                        ("event_lessons", ("step TEXT", "level INTEGER DEFAULT 0", "done_by TEXT", "done_at TEXT", "keep INTEGER")),
                        ("event_tasks", ("deps TEXT", "kpi TEXT", "gate INTEGER DEFAULT 0", "done_at TEXT", "start INTEGER", "owner_user TEXT", "told TEXT")),
                        # ngày bắt đầu dự kiến của việc (không bắt buộc) — dạng xem Timeline / Lịch; trống = tính từ lúc giao
                        ("work_items", ("start_at TEXT",)),
                        # OKR bản đầu (chưa từng lên production) → nâng cấp cột cho DB thử nghiệm cũ
                        ("okr_cycles", ("kind TEXT DEFAULT 'quarter'", "parent_id INTEGER", "status TEXT DEFAULT 'open'", "remind_on INTEGER DEFAULT 1",
                                        "remind_dow INTEGER DEFAULT 4", "remind_hour INTEGER DEFAULT 16", "due_dow INTEGER DEFAULT 5",
                                        "due_hour INTEGER DEFAULT 10", "holidays TEXT")),
                        ("okr_objectives", ("weight REAL", "visibility TEXT DEFAULT 'private'", "status TEXT DEFAULT 'draft'", "version INTEGER DEFAULT 1",
                                            "prev_id INTEGER", "review TEXT", "submitted_by TEXT", "approved_by TEXT", "approved_at TEXT", "updated TEXT")),
                        ("okr_krs", ("kind TEXT DEFAULT 'number'", "weight REAL", "due_d TEXT", "dict TEXT", "collaborators TEXT",
                                     "binary_done INTEGER DEFAULT 0", "verified_by TEXT", "version INTEGER DEFAULT 1", "updated TEXT")),
                        ("okr_checkins", ("prev_value REAL", "result TEXT", "obstacle TEXT", "next_step TEXT", "reason TEXT", "link TEXT",
                                          "correction_of INTEGER", "nonce TEXT"))):
            have = [r[1] for r in con.execute(f"PRAGMA table_info({t})")]
            for a in adds:
                if a.split()[0] not in have:
                    con.execute(f"ALTER TABLE {t} ADD COLUMN {a}")
        if not con.execute("SELECT 1 FROM meta WHERE key='newdata_sheet_by_v1'").fetchone():
            # Một lần: 72 dòng chuyển từ sheet theo dõi khách mới (Dán từ Excel bằng Quản trị, 28/12/2026 16:51) ghi "Kế toán phân bổ" /
            # người giao sale = Quản trị — sheet cũ để trống cột này, nên để trống lại
            con.execute("""UPDATE lead_data SET team_by=CASE WHEN team_by='Quản trị' THEN '' ELSE team_by END,
                           sale_by=CASE WHEN sale_by='Quản trị' THEN '' ELSE sale_by END
                           WHERE created_by=? AND created LIKE '2026-12-28T16:51%' AND log LIKE '%Dán từ Excel%'""", (config.ADMIN_USER,))
            con.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('newdata_sheet_by_v1','1')")
            con.commit()
        done = con.execute("SELECT value FROM meta WHERE key='slim_v1'").fetchone()
        if not done:
            for t in ("invoices", "products", "orders"):
                try:
                    con.execute(f"UPDATE {t} SET raw=NULL WHERE raw IS NOT NULL")
                except Exception:
                    pass
            con.execute("INSERT OR REPLACE INTO meta(key,value) VALUES('slim_v1','1')")
            con.commit()
            con.execute("VACUUM")


@contextmanager
def cursor():
    con = connect()
    try:
        yield con
        con.commit()
    finally:
        con.close()


_snap = threading.local()


@contextmanager
def snapshot():
    """Đọc nhất quán: mọi db.rows / db.one / db.get_meta trong khối (cùng luồng) dùng chung MỘT giao dịch đọc — WAL cho thấy đúng một thời
    điểm, không lẫn số trước / sau một lần ghi xen giữa (vd Chấm công nợ đọc nợ khách, hoá đơn, phiếu thu qua nhiều câu). Chỉ đọc; ghi vẫn dùng
    cursor() (kết nối riêng). Lồng nhau thì dùng chung khối ngoài."""
    if getattr(_snap, "con", None) is not None:
        yield
        return
    con = connect()
    try:
        con.execute("BEGIN")
        _snap.con = con
        yield
    finally:
        _snap.con = None
        try:
            con.rollback()
        finally:
            con.close()


def get_meta(key, default=None):
    pin = getattr(_snap, "con", None)
    if pin is not None:
        r = pin.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return r["value"] if r else default
    with cursor() as con:
        r = con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return r["value"] if r else default


def set_meta(key, value):
    with cursor() as con:
        con.execute("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (key, value))


def rows(sql, params=()):
    pin = getattr(_snap, "con", None)
    if pin is not None:
        return [dict(r) for r in pin.execute(sql, params).fetchall()]
    with cursor() as con:
        return [dict(r) for r in con.execute(sql, params).fetchall()]


def one(sql, params=()):
    r = rows(sql, params)
    return r[0] if r else None
