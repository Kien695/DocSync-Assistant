# Bước 15.1 — Legacy Baseline Recovery

**Kết quả: 0 VERIFIED, 31 UNVERIFIED.** [Bảng SHA-256 từng tệp](step-15-1-legacy-digests.tsv) ghi hash của byte local hiện tại, không phải hash của lần upload Bước 7. Có đủ 31 tên tệp, 31 digest riêng, 388.251 byte, và 31 cặp Article ID / Document ID khớp giữa hai mapping. Pilot Bước 10 có digest riêng và nằm ngoài số liệu này.

| Nguồn | Kết quả |
|---|---|
| `pipeline/articles` | Đủ 31 tệp hiện tại. Tên, dung lượng và nội dung hiện tại thiếu liên kết có thể kiểm chứng với thời điểm upload. |
| `state.json`, `sync-state.json` | Mapping cũ lưu filename, trạng thái và Document ID. Sync state có digest cho pilot; cả 31 mục legacy thiếu digest. Không có pending. |
| Metadata lưu local, uploader và reports | Uploader ban đầu truyền Article ID; SHA-256 chỉ được đính kèm khi caller truyền digest. Báo cáo lưu trạng thái indexing, kích thước tổng, trích đoạn RAG và kết quả API test, thiếu checksum theo tài liệu hoặc payload upload nguyên vẹn. Metadata từ Gemini không được truy vấn. |
| Logs | Tám log pipeline local kiểm tra được thiếu digest từng bài ở lần upload. |
| Backup và lịch sử | Repo không có commit, reflog hoặc object. Không thấy bản sao trong workspace hoặc mục lịch sử tương ứng ở VS Code/OneDrive local đã kiểm tra. Windows File History ở vị trí local đã kiểm tra không có. Backup ngoài máy hoặc cloud chưa được kiểm chứng. |

## Khôi phục và đối soát

Nếu có bản sao bất biến hoặc manifest tạo lúc upload, xác thực nguồn và đối chiếu Article ID, Document ID, store và digest. Ghi baseline, sau khi duyệt, từ byte lịch sử đã xác minh. Nếu hash tệp hiện tại khác hash lịch sử, tài liệu sẽ được phân loại UPDATED ở lần lập kế hoạch. Giữ lại mapping, sao lưu state, thử dry-run trên bản sao state trước khi ghi.

Nếu không tìm được bằng chứng, đề xuất chạy từng bài đầu tiên (`53095698149011`, 4.612 byte), sau đó tối đa 2–3 bài mỗi lô. Pipeline hiện chặn BASELINE_REQUIRED, nên cần một luồng migration riêng có kiểm thử và được duyệt. Với mỗi ID, xác minh đúng tài liệu cũ, ghi journal trước khi submit và dùng tên phiên bản chứa ID + digest. Đối soát operation ID và metadata nếu kết quả submit không rõ; dừng nếu phát hiện nhiều bản hoặc chưa xác định được kết quả. Xác minh bản mới ACTIVE, sau đó mới xử lý bản cũ theo phê duyệt và ghi state atomic. Trong khoảng chuyển giao, hai bản có thể cùng xuất hiện trong kết quả tìm kiếm. Giữ khoảng đó ngắn và không xử lý lô sau khi journal lô trước còn pending.

| Phạm vi theo byte local hiện tại | Ước tính indexing |
|---|---:|
| Bài nhỏ nhất, 1.115–1.825 token positions | 0,00017–0,00027 USD |
| Ba bài nhỏ nhất, 3.570–5.950 token positions | 0,00054–0,00089 USD |
| Toàn bộ 31 bài, 94.717–158.985 token positions | 0,01421–0,02385 USD |

Ước tính dựa trên 3–5 ký tự/token, cửa sổ 500 tokens và overlap 100, theo đơn giá 0,15 USD/triệu tokens của Gemini Embedding. Đây là ước tính indexing, không phải hóa đơn hay giới hạn chi phí cứng. Tính lại trước từng lô dựa trên payload staging. [Giá Gemini File Search](https://ai.google.dev/gemini-api/docs/pricing#file-search)

## pip

Môi trường dự án vẫn dùng pip 24.0. Python 3.12 trong venv tạm cài thành công pip 26.3.1 từ PyPI và requirements của dự án. Kết quả `pip check` sạch, pytest 31/31 PASS, `pip-audit --local` không báo lỗ hổng đã biết tại thời điểm quét. Các advisory ở Bước 15 yêu cầu tối đa 26.2 làm ngưỡng bản vá. Sau khi duyệt, cập nhật riêng công cụ cài đặt trong venv và Docker build stage lên 26.3.1, khóa phiên bản, rồi chạy lại các bước kiểm tra trên môi trường thực tế. [Changelog của pip](https://pip.pypa.io/en/stable/news/)

## Daily job khi deploy

| Lượt | Cấu hình và lệnh |
|---|---|
| Discovery hằng ngày | `SYNC_SCRAPE_LIMIT=46` làm phạm vi khởi đầu đã kiểm thử, `SYNC_ARTICLE_IDS=` và `SYNC_MAX_MUTATING_ARTICLES=0`. Chạy `python -m pipeline.main --dry-run`. Theo dõi coverage và tăng giới hạn nếu cần trong phạm vi catalog; đây là discovery có giới hạn, không bao phủ tự động toàn bộ kho. |
| Lượt ghi đã duyệt | `SYNC_ARTICLE_IDS=<ID-đã-duyệt>`, `SYNC_SCRAPE_LIMIT` ít nhất bằng số ID và `SYNC_MAX_MUTATING_ARTICLES` bằng giới hạn lô. Chạy `python -m pipeline.main` với store/key phía server và mount state/journal writable. Dùng cho NEW hoặc UPDATED có baseline đã xác minh. |

Nhất quán store giữa hai lượt, chỉ một tiến trình ghi, duy trì log và state qua restart. Sau một lượt lỗi, mang ID pending vào đúng phạm vi đã duyệt khi đối soát. Pipeline hiện tại không chuyển kết quả discovery thành allowlist ghi. Nếu muốn tự động upload bài mới sau khi deploy, cần duyệt thêm cách áp dụng quy tắc chọn ID và ngân sách từ dry-run vào allowlist. Lịch chạy và thay đổi chính sách live chưa được thực hiện.

Bước này chỉ thêm báo cáo và bảng hash. Không gọi Gemini, ghi baseline hoặc sửa store, model, môi trường dự án và state.
