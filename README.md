# DocSync Assistant

Chatbot hỗ trợ OptiSigns trả lời từ tài liệu trợ giúp và trích dẫn URL nguồn. **Kiến trúc:** Zendesk → Python (Markdown, SHA-256) → Gemini File Search → Express API → React/Tailwind.

[Live Demo](https://docsync.kien.cloud)
[Latest Job Report](https://docsync.kien.cloud/job-logs/latest.json) [Job Logs History](https://docsync.kien.cloud/job-logs/)

## Chạy Local

Cần Python 3.12 và Node.js ≥ 22.12. Tạo môi trường ảo, kích hoạt rồi cài dependencies:

```sh
python -m venv pipeline/.venv
python -m pip install -r pipeline/requirements-dev.txt
npm --prefix backend ci
npm --prefix frontend ci
```

Sao chép các file `.env.sample` cần dùng thành `.env` cùng thư mục. Chạy demo độc lập bằng `npm --prefix frontend run dev -- --mode mock`. Để chạy đầy đủ, cấu hình key, model và store ở backend, bật `GEMINI_LIVE_ENABLED=1`, rồi chạy `npm --prefix backend start` và `npm --prefix frontend run dev` ở hai terminal. `python -m pipeline.main --dry-run` lấy bài từ Zendesk và lập kế hoạch đồng bộ.

## Gemini File Search và delta

Pipeline tải Markdown qua API, chia đoạn **500 token, chồng lấp 100 token**. Lần nạp ban đầu có 31 tệp, với [203–329 chunk ước tính](reports/step-07-chunking.md). Pipeline so SHA-256 trên byte Markdown chuẩn hóa với bản đã đồng bộ. Bài mới hoặc đổi hash đủ điều kiện ghi, bài khớp hash được bỏ qua và bài cũ thiếu hash được ghi riêng là `baseline_pending`.

## Docker và Daily Job

Sau khi cấu hình env riêng cho từng service, chạy `docker compose up -d backend frontend`. Reverse proxy chuyển `/api` tới Express và phục vụ giao diện qua Caddy. Xem [hướng dẫn triển khai bind mount và cron](reports/vps-daily-job.md).

Cron chạy mỗi ngày lúc **02:15 AM (UTC+7)**. Job hiện chạy **dry-run** với state chỉ đọc để bảo toàn 30 bài thiếu baseline. **Scheduled writes chưa bật.** Báo cáo công khai có `added`, `updated`, `skipped`, `failed` và `baseline_pending`.

<a href="screenshots/01-chatbot-citation.png"><img src="screenshots/01-chatbot-citation.png" width="310" alt="Chatbot trả lời câu hỏi về YouTube và trích dẫn URL nguồn"></a>
