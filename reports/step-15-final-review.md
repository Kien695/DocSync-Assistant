# Bước 15 — Final review

## Đối chiếu đề bài

| Yêu cầu | Kết quả | Bằng chứng |
|---|---|---|
| Tài khoản OptiSigns miễn phí và thử OptiBot gốc | FAIL | Chưa tìm thấy minh chứng hoàn thành phần warm-up. |
| Tài khoản AI và kho kiến thức | PASS | Bước 7 ghi nhận 31 tài liệu ACTIVE. Bước 10 xác minh thêm một tài liệu pilot. Đây là bằng chứng lịch sử. |
| Thu thập và làm sạch ít nhất 30 bài | PASS | Kiểm tra local 31 tệp UTF-8 có ID duy nhất và URL nguồn. Có 581 headings, 11 code blocks, 639 liên kết HTTP(S), 255 liên kết tương đối hoặc fragment, và không thấy thẻ script/style/nav/iframe ngoài code blocks. |
| System Prompt và truy vấn YouTube có citation | PASS | Prompt dùng chung tại [prompts/system_prompt.txt](../prompts/system_prompt.txt). [Báo cáo RAG](step-08-rag.json) và [live fullstack](step-14-live-fullstack.json) ghi nhận câu trả lời với nguồn. |
| Thiết lập và chụp câu trả lời trong AI Studio/Playground | PARTIAL | Có screenshot live từ ứng dụng. Còn thiếu ảnh và bằng chứng kiểm thử trong giao diện AI Studio với store hiện có. |
| Upload qua Python API và giải thích chunking | PASS | [Báo cáo Bước 7](step-07-chunking.md) ghi 31 tài liệu ACTIVE. Cửa sổ 500 tokens, overlap 100. Ước tính 203–329 chunks bằng quy đổi ký tự sang tokens và tính cửa sổ trượt theo từng tệp. API đã dùng không trả tổng chunks. |
| Daily job scrape, phát hiện thay đổi, upload delta và ghi log | PARTIAL | Entry point và Docker local đạt. NEW/UNCHANGED đã thử live trên pilot. UPDATED, FAILED và recovery có kiểm thử mô phỏng. Scope chứa 31 tài liệu legacy cần baseline trước khi ghi. |
| Chạy một lần mỗi ngày trên cloud và link logs | PENDING DEPLOYMENT | Có log local. Lịch chạy, public URL và artifact log hosted còn chờ triển khai. |
| Repo trung tính, sample env, README ngắn, screenshot, lịch sử commit rõ ràng | PARTIAL | Tên repo trung tính, README và sample env đã rà soát, có screenshot live bổ sung. GitHub, lịch sử commit nộp bài và screenshot AI Studio chưa được xác nhận. |
| Automated tests và ứng dụng web | EXTRA CREDIT | 61 tests qua. [Báo cáo live Bước 14](step-14-live-fullstack.json) ghi nhận HTTP 200, một citation và 3 grounding chunks cho truy vấn. Đây là số chunks truy xuất trong một lần hỏi. |

## Code review và bảo mật

- Kiểm tra scraper, converter, setup, uploader, state manager, delta sync, Dockerfile, Express và React. Giữ logic hiện tại. Pipeline dùng SHA-256 trên byte Markdown, state ghi atomic, journal lưu trước upload và xác minh ACTIVE trước khi xóa bản cũ. Trạng thái submit không rõ kết quả phải đối soát trước khi tiếp tục.
- Scrape có giới hạn, chống cursor lặp và báo lỗi khi không đủ số bài yêu cầu. Khi chọn phạm vi daily job, đặt giới hạn phù hợp với lượng bài sẵn có. Một job bị ngắt cứng có thể để lại lock, cần xác nhận tiến trình cũ đã dừng trước khi xử lý lock và tiếp tục journal.
- Backend giữ khóa ở server, bind loopback, giới hạn JSON 8 KiB và message 2.000 ký tự, từ chối cấu hình do client gửi, giới hạn CORS cho hai origin Vite local và trả thông báo lỗi đã lọc. CORS giới hạn browser origins. Trước khi mở endpoint ra Internet, cần quyết định cơ chế kiểm soát truy cập và ngân sách request.
- Frontend bỏ raw HTML và ảnh từ Markdown AI, kiểm tra scheme và thông tin đăng nhập trong URL, mở citation với bảo vệ tab. Backend chỉ tạo citation từ nguồn đã kiểm chứng.
- Quét 101 tệp gồm 88 ứng viên publish, production bundle, báo cáo và dữ liệu runtime local. Không tìm thấy khóa cấu hình hiện tại hoặc dấu hiệu credential đã dò. Ảnh live được kiểm tra trực quan. Scan theo mẫu chuỗi có giới hạn với bí mật nằm trong ảnh hoặc ở dạng mã hóa.
- `.env`, venv, cache, build output, state và logs được ignore. Giữ Markdown, reports và screenshots để nộp. Sao lưu và chuyển state/journal bằng đường riêng khi triển khai. Docker image chạy UID 10001, kiểm tra trong container cho thấy không chứa .env, venv, bài Markdown hay mapping local.
- npm audit Backend và Frontend trả về 0 advisories. pip-audit ghi 12 mục trùng theo alias, tương ứng 6 advisory riêng cho pip 24.0 trong venv local. Các gói ứng dụng đã quét không có phát hiện khác. Chưa nâng major của pip và chưa kiểm toán các gói hệ điều hành trong Docker image.

## Kiểm thử lại

| Kiểm thử | Kết quả |
|---|---|
| Python 3.12.3, `python -m pytest -q` | 31/31 PASS |
| Node 22.17.0, `npm --prefix backend test` | 19/19 PASS |
| `npm --prefix frontend test` | 11/11 PASS, gồm browser desktop/tablet/mobile và SDK transport mô phỏng |
| `npm --prefix frontend run build` | PASS |
| `docker build -t doc-sync-pipeline:local .` | PASS. BuildKit báo không ghi được commit metadata từ Git local. |
| Docker dry-run, scope 46, mutation cap 0 | Exit 0, 4,20 giây. 46 bài, 14 NEW, 0 UPDATED, 1 UNCHANGED, 31 BASELINE_REQUIRED, 0 pending, 0 ghi. State và mapping giống nhau theo SHA-256 trước/sau. |

Log local `pipeline/logs/20261220T165016Z-ae34d45f23ac.log`. Tóm tắt dùng làm artifact trong lúc chờ link hosted.

```text
run=ae34d45f23ac Scope: scrape_limit=46 selected_ids=0 mutation_limit=0.
run=ae34d45f23ac Plan: upload_new=14 replace_updated=0 skip_unchanged=1 baseline_required=31 pending=0.
run=ae34d45f23ac Live plan blocked: Unverified legacy baseline in the planned scope.
run=ae34d45f23ac End: duration=4.20s exit=0.
```

## Baseline và phạm vi daily job

Mapping ban đầu giữ Article ID và Document ID, thiếu digest và bản byte có thể xác minh tại thời điểm upload. 31 tài liệu legacy giữ trạng thái cần baseline. Pilot có baseline đã xác minh. Ưu tiên khôi phục bản gốc từ artifact/backup có thể gắn với từng lần upload. Nếu thiếu bằng chứng, cần duyệt riêng từng lô nhỏ để tạo baseline bằng phiên bản mới có metadata hash, giữ bản cũ cho tới khi bản mới ACTIVE. Chi phí indexing đã ước tính cho toàn bộ 31 bài ở Bước 7 là khoảng 0,014–0,024 USD, chưa phải báo giá cho lần đồng bộ sau.

Docker dry-run đã xác minh discovery với allowlist trống nhận ra bài ngoài pilot. Giữ cap 0 cho discovery trước triển khai. Chọn phạm vi và cap chi phí được duyệt cho lần ghi đầu tiên, rồi mở rộng qua cấu hình. Tài liệu vắng mặt trong lần scrape được giữ lại.

## Screenshot và việc còn lại

- [Live chatbot](../screenshots/docsync-fullstack-live.png) có câu hỏi YouTube, 5 bullets và citation. Dùng làm minh chứng bổ sung cho fullstack.
- [Desktop mock](../screenshots/docsync-desktop.png), [chat mock](../screenshots/docsync-chat.png), [mobile mock](../screenshots/docsync-mobile.png) dùng minh họa giao diện.
- [ ] Xác nhận warm-up OptiSigns và chụp screenshot AI Studio theo đề.
- [ ] Duyệt xử lý baseline, phạm vi và cap daily job. Sao lưu mapping/journal để triển khai.
- [ ] Xử lý pip trong môi trường cài đặt và đánh giá runtime image trước khi công khai.
- [ ] Hoàn thành GitHub, cloud scheduling, link log public và cập nhật link trong README.

Bước 15 chỉ sửa README và thêm báo cáo này. Kiểm thử sử dụng mock hoặc Zendesk public. Không gọi Gemini, thay đổi store/state, thiết lập lịch hay triển khai.
