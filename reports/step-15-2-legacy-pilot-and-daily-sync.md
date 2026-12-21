# Bước 15.2 — Legacy baseline pilot và automatic daily sync

## Pilot live

| Mục | Kết quả |
|---|---|
| Article ID | `53095698149011` |
| File gửi | `article-53095698149011.md`, 4.612 byte chính xác từ bản staging |
| SHA-256 | `5f1a71fe1d2e6b596d1e0cf951b5f342ce8d921f97cb0f936b27094607027afb` |
| Tên phiên bản | `article-53095698149011-5f1a71fe1d2e6b596d1e0cf951b5f342ce8d921f97cb0f936b27094607027afb.md` |
| Document ID cũ | `article53095698149011md-4lbo68nl61nc` |
| Document ID mới | `article530956981490115f1a71-vpa7ixaskovk` |
| Trạng thái tại thời điểm xác minh | 33/33 documents ACTIVE. Hai phiên bản ACTIVE của bài pilot. |
| Thời gian | 17,80 giây đến khi kiểm tra xong cả store |
| Indexing | 0,00016725–0,00027375 USD ước tính. Ước tính bảo thủ lấy 1 byte cho 1 token là 0,00085680 USD, dưới ngưỡng 0,002 USD. Chi phí hóa đơn chưa xác minh. |
| Dry-run Zendesk sau upload | 1 UNCHANGED, 0 pending, exit 0. Run ID `6aa00cbaed89`. |

Đã sao lưu state, mapping, journal trong state và byte upload tại `pipeline/.gemini-upload/before-legacy-53095698149011/`. Journal không có thao tác pending trước khi pilot. Một lần submit; SDK dùng upload resumable và journal dùng operation ID để polling. Xác minh trạng thái ACTIVE, tên phiên bản, Article ID và SHA-256 metadata trước khi ghi atomic. Sync mapping hiện hành trỏ sang bản mới và giữ ID bản cũ. Mapping upload Bước 7 giữ nguyên byte để truy xuất nguồn gốc. Các mục ngoài pilot trong sync state khớp bản sao trước upload. Bản cũ vẫn ACTIVE, chờ duyệt dọn dẹp. [Log pilot](step-15-2-pilot.log)

## Automatic daily sync

- `SYNC_AUTO_ENABLED=0` mặc định. Khi triển khai automatic mode, đặt `SYNC_AUTO_ENABLED=1`, bỏ trống `SYNC_ARTICLE_IDS`, chọn `SYNC_SCRAPE_LIMIT` và đặt `SYNC_MAX_MUTATING_ARTICLES` dương. Ví dụ phạm vi 46 và cap 1. Tiếp tục dùng `GEMINI_API_KEY` và `GEMINI_FILE_SEARCH_STORE` hiện có. Giữ state/journal qua bind mount có quyền ghi cho lần chạy live.
- Dùng `python -m pipeline.main --dry-run` để kiểm tra kế hoạch. Chạy `python -m pipeline.main` mới thực thi. Cap tính theo số Article ID ghi hoặc tiếp tục journal; cap 0 chặn ghi. Cap không phải hạn mức tiền. Phạm vi này bao phủ catalog trong giới hạn scrape cấu hình.
- Lượt tự động chọn NEW và UPDATED; giữ legacy chưa có baseline ở `BASELINE_REQUIRED`. UNCHANGED được skip. Bài không xuất hiện trong lượt scrape không bị xóa. Với UPDATED thông thường, pipeline thay phiên bản cũ chỉ sau khi bản mới ACTIVE. Bản legacy được giữ từ pilot này có tracking riêng để dọn sau khi được duyệt.
- Hàng đợi lưu thứ tự qua các lượt, xử lý bài đã chờ trước bài mới và ưu tiên tiếp tục một journal đang pending. Bài tạm vắng giữ vị trí để xét khi xuất hiện lại. Nếu kết quả submit mơ hồ, dừng để đối soát, giữ tài liệu đã commit và các mục đang chờ. Log theo dõi added, updated, skipped, failed, deferred và baseline_pending.
- Docker dry-run dùng bind mount state read-only, phạm vi 46, cap 1. Scraped 46, NEW 14, UPDATED 0, UNCHANGED 2, BASELINE_REQUIRED 30, dự kiến chọn 1 và để lại 13. Exit 0 sau 4,04 giây, run ID `bee5a701c2be`. Không có thao tác ghi remote.
- 30 bài legacy còn lại giữ nguyên. Nếu tiếp tục, duyệt cleanup riêng cho bản cũ của pilot, rồi duyệt các lô nhỏ 1–3 ID và chi phí trước mỗi lô. Chưa dùng automatic mode để thay tài liệu legacy thiếu baseline.

## Kiểm thử và bảo trì

| Kiểm tra | Kết quả |
|---|---|
| pip dự án | 24.0 → 26.3.1 từ PyPI; không nâng dependency ứng dụng |
| pip check, pip-audit | Không có dependency hỏng; audit thư mục site-packages thực tế không phát hiện lỗ hổng đã biết |
| Python | 36/36, gồm automatic cap, fairness, failure isolation, dry-run và pilot recovery qua mock |
| Backend / Frontend | 19/19 và 11/11 |
| Frontend production build | PASS |
| Docker build / dry-run | PASS, BuildKit không ghi được metadata commit local |
| README | Một trang A4 khi in; có thêm cấu hình tự động và giá trị mặc định an toàn |

Thay đổi: `pipeline/main.py`, `pipeline/delta_sync.py`, `pipeline/legacy_pilot.py`, `pipeline/tests/test_delta_pipeline.py`, `.env.sample`, `README.md` và các artifact báo cáo. Không gọi generateContent, xóa tài liệu, thay model/store, upload bài khác, triển khai hay thiết lập cron. Automatic live sync chưa bật trên cấu hình dự án.
