# FoodSpot AI Part 1 — Kiểm thử mở rộng tập `UNKNOWN` độc lập (External Hold-out Stress-Test)

> **Thiết lập:** Dùng nguyên mô hình đã khóa `artifacts/best_model.joblib` (`RandomForest`, 20 đặc trưng cấu trúc, `threshold=0.45`) và `predict.py` (tự nạp bình luận từ `get_text/*_data.json`). **Không** gộp vào Train/Val/Test 141 video, **không** train lại và **không** chỉnh luật sau khi xem kết quả.
> **Dữ liệu thu thập thêm:** 16 video TikTok độc lập từ 16 kênh khác nhau (`0` trùng với 141 video gốc), trích xuất thành công `16/16` (`1,072` bình luận). Sau kiểm duyệt loại `1` video (`U001`) có thẻ POI tiếng Anh, giữ **`15` video hợp lệ** (`U002–U016`).

## 1. Tóm tắt kết quả (Stress-test bổ trợ)

| Phân nhóm kiểm duyệt | Số video | Chặn đúng `UNKNOWN` | `no_candidates` | `below_threshold` | Sai (`PRIMARY_FOUND`) | Tỷ lệ từ chối đúng |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **Tổng hợp không POI & không địa chỉ (`U002–U016`)** | 15 | **14** | 5 | 9 | 1 | **93.3%** |
| — Thuần `UNKNOWN`, không tên thương hiệu (`11` video) | 11 | 10 | 3 | 7 | 1 | 90.9% |
| — Thuần `UNKNOWN`, chỉ tiếng Việt (`10` video, trừ `U006`) | 10 | 9 | 2 | 7 | 1 | 90.0% |
| — Có tên quán trong `#hashtag`/logo, không địa chỉ (`U003, U004, U005, U008`) | 4 | 4 | 2 | 2 | 0 | 100.0% |
| — *Tham chiếu Test gốc (trong bộ 141 video, báo riêng)* | 2 | 2 | 1 | 1 | 0 | 100.0% |

- **Khoảng tin cậy 95% Clopper–Pearson (hai phía):** `14/15` (`93.3%`) có khoảng tin cậy **`68.0%–99.8%`** (nhóm thuần `UNKNOWN` tiếng Việt `9/10`: `55.5%–99.8%`). Đây là **kết quả stress-test bổ trợ**, chưa phải ước lượng chính xác tỷ lệ từ chối quy mô lớn ngoài thực tế.
- **Loại khỏi mẫu đếm `UNKNOWN` (`1` video — `U001` `@breadstoryny`):** Khi kiểm duyệt dữ liệu rút ra phát hiện video có gắn thẻ TikTok POI đầy đủ (`Bread Story — 264 1st Ave Service Rd, New York, NY 10009, USA`) và là nội dung tiếng Anh (out-of-domain), nên không tính vào tập `UNKNOWN`. *(Mô hình trả `UNKNOWN / below_threshold` với `p=0.3231` vì địa điểm chỉ xuất hiện ở duy nhất trường POI.)*
- **Tổng hợp tham khảo từ hai nguồn kiểm thử (không phải benchmark thống nhất):** `2/2` (Test gốc) + `14/15` (stress-test bổ sung) = `16/17` (`94.1%`).
- **Độ nhạy theo ngưỡng trên `U002–U016`:** `th=0.35`: 13/15, `th=0.40`: 14/15, `th=0.45`: 14/15, `th=0.50`: 14/15, `th=0.55`: 14/15, `th=0.60`: 14/15, `th=0.70`: 14/15, `th=0.75`: 15/15. *(Ngưỡng `0.45` nằm trong vùng ổn định `0.40–0.70` trên 15 mẫu này; không suy rộng thành bằng chứng threshold tối ưu chung do không đo đồng thời Recall của video có mục tiêu.)*

## 2. Chi tiết từng video

| ID | Kênh | Phân nhóm kiểm duyệt | Số ứng viên | Ứng viên điểm cao nhất (`source`, `prob`) | Kết quả pipeline | Lý do `UNKNOWN` | Đánh giá |
| :---: | :--- | :--- | :---: | :--- | :---: | :---: | :---: |
| U001 | `@breadstoryny` | `excluded_has_poi_ood` | 2 | `Bread Story` (`POI`, `0.3231`) | `UNKNOWN` | `below_threshold` | Loại (có POI) |
| U002 | `@maimocmac_` | `pure_unknown` | 18 | `cơm gia đình thật ngon và ấm áp` (`COMMENT`, `0.0149`) | `UNKNOWN` | `below_threshold` | Đúng |
| U003 | `@warningzone.saigon` | `no_address_brand_only` | 0 | _(rỗng)_ | `UNKNOWN` | `no_candidates` | Đúng |
| U004 | `@bokchicken_vuphamham` | `no_address_brand_only` | 1 | `Quán có chỗ ngồi lại ăn k vậy` (`COMMENT`, `0.0073`) | `UNKNOWN` | `below_threshold` | Đúng |
| U005 | `@buffetchayvovi` | `no_address_brand_only` | 9 | `nhà hàng chay` (`OCR`, `0.3837`) | `UNKNOWN` | `below_threshold` | Đúng |
| U006 | `@shotbymile` | `pure_unknown_intl` | 0 | _(rỗng)_ | `UNKNOWN` | `no_candidates` | Đúng |
| U007 | `@nt_2305` | `pure_unknown` | 10 | `0 trùng món nào` (`CAPTION`, `0.3162`) | `UNKNOWN` | `below_threshold` | Đúng |
| U008 | `@otis_2x` | `no_address_brand_only` | 0 | _(rỗng)_ | `UNKNOWN` | `no_candidates` | Đúng |
| U009 | `@tamtu.d` | `pure_unknown` | 0 | _(rỗng)_ | `UNKNOWN` | `no_candidates` | Đúng |
| U010 | `@fengmeihe_117` | `pure_unknown` | 1 | `1 was an245-1` (`OCR`, `0.7238`) | `PRIMARY_FOUND` | — | **Sai (FP)** |
| U011 | `@dungmedia` | `pure_unknown` | 1 | `phở thủ công` (`OCR`, `0.2351`) | `UNKNOWN` | `below_threshold` | Đúng |
| U012 | `@thichdiphuot1186` | `pure_unknown` | 1 | `phở mà no cả ngày` (`CAPTION`, `0.1837`) | `UNKNOWN` | `below_threshold` | Đúng |
| U013 | `@dimsienglen` | `pure_unknown` | 0 | _(rỗng)_ | `UNKNOWN` | `no_candidates` | Đúng |
| U014 | `@dunghoian` | `pure_unknown` | 1 | `bánh xèo thuần chay nha` (`CAPTION`, `0.1827`) | `UNKNOWN` | `below_threshold` | Đúng |
| U015 | `@nghesinganquynh` | `pure_unknown` | 2 | `2 VỢ CHỒNG ĂN NGON MIỆNG, NẤU ĂN NGON SẠCH SẼ, NẤU TẤT CẢ MÓN` (`COMMENT`, `0.2756`) | `UNKNOWN` | `below_threshold` | Đúng |
| U016 | `@lynhci` | `pure_unknown` | 4 | `1 tỉ thứ trên đời` (`COMMENT`, `0.0639`) | `UNKNOWN` | `below_threshold` | Đúng |

## 3. Phân tích ca sai duy nhất (`U010` — `@fengmeihe_117`)

- Video mukbang tấu hài không có tên quán hay địa chỉ, nhưng nền video có nhiều chữ làm VietOCR đọc ra chuỗi rác alphanumeric **`1 was an245-1`**.
- Chuỗi này lọt qua `_is_valid_address()` vì có 2 token chữ chứa nguyên âm (`was`, `an`) và tỷ lệ chữ số là `5/10 = 0.50` (chưa vượt ngưỡng chặn `0.62`).
- Khi đưa vào `RandomForest`, do ứng viên chỉ có địa chỉ (`place_name == address`), cả `name_in_ocr` (`13.4%`) và `addr_in_ocr` (`13.0%`) đều đạt `1.0`, đẩy xác suất lên **`0.7238`** (`>= 0.45`) — ví dụ điển hình của lỗi lan truyền từ Step 1 sang Step 2.
- **Giữ nguyên, không vá luật ngược theo `U010`** để bảo toàn tính độc lập của hold-out; ghi nhận hướng cải tiến là chặn các token trộn chữ–số bất thường (không đúng định dạng hẻm/mã phòng) trước khi đưa vào Tầng 2.
