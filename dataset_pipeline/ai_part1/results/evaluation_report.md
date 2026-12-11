# FoodSpot AI Part 1 — Báo cáo Đánh giá & So sánh Mô hình (Tầng 2 — Candidate Classification)

> **Trạng thái dữ liệu:** `include_draft=False` | Tổng: **141 video (370 ứng viên)** | Train: `91 video (243 ứng viên)` | Val: `22 video (60 ứng viên)` | Test (khóa kín): `28 video (67 ứng viên)`
>
> **Phạm vi bài toán:** Phân loại nhị phân `YES` (`PRIMARY_REVIEW_TARGET`) / `NO` (`NON_TARGET`) trên danh sách ứng viên đã chuẩn hóa, kết hợp ngưỡng từ chối `UNKNOWN` chọn hoàn toàn trên Validation (không phải phân loại đa lớp 6 vai trò; xác suất `prob` là xác suất thô chưa hiệu chuẩn). Kết quả pipeline tự động toàn trình được báo cáo riêng tại `e2e_report.md`.

## Bảng 1: So sánh các mô hình tự train (trên tập Test khóa kín)

| Mô hình | Train (s) | Val F1 | Th (Val) | Test Prec | Test Rec | **Binary F1** | Th-VidTop1 | Raw Top-1 | Exact Video |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| LogisticRegression | 0.034s | 0.897 | 0.35 | 0.854 | 0.854 | **0.854** | 69.2% | 84.6% | 64.3% |
| RandomForest ⭐ | 0.249s | 0.961 | 0.45 | 0.907 | 0.951 | **0.929** | 84.6% | 92.3% | 78.6% |
| LightGBM | 0.155s | 0.917 | 0.60 | 0.884 | 0.927 | **0.905** | 84.6% | 96.2% | 71.4% |
| Hybrid: E5 + MLP | 2.074s | 0.833 | 0.50 | 0.771 | 0.902 | **0.832** | 88.5% | 96.2% | 57.1% |
| Hybrid: E5 + LightGBM | 0.06s | 0.960 | 0.30 | 0.870 | 0.976 | **0.919** | 92.3% | 96.2% | 75.0% |

- **Chỉ số bổ sung của mô hình được chọn (`RandomForest` — 20 đặc trưng cấu trúc, không dùng E5 lúc triển khai):** Accuracy = `0.9104`, Binary F1 = `0.9286`, Macro F1 = `0.9043`, Weighted F1 = `0.9097`, Confusion Matrix = `TN=22, FP=4, FN=2, TP=39`.
- *Ghi chú chỉ số Top-1:* `Raw Top-1` chỉ kiểm tra ứng viên xác suất cao nhất có phải nhãn `YES` không (thuần xếp hạng); `Th-VidTop1` (`Thresholded Video Top-1 Accuracy`) yêu cầu thêm điều kiện xác suất đó `>= threshold`.

## Bảng 2: Ablation Study theo nguồn dữ liệu — RandomForest (trên tập Test)

| Tổ hợp nguồn dữ liệu | Th (Val) | Precision | Recall | **Binary F1** | Th-VidTop1 | Raw Top-1 | Exact Video |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| Caption + POI only | 0.35 | 0.656 | 0.976 | **0.784** | 69.2% | 73.1% | 35.7% |
| Caption + OCR (No STT) | 0.40 | 0.792 | 0.927 | **0.854** | 84.6% | 92.3% | 57.1% |
| Caption + OCR + Comments (No STT) | 0.40 | 0.800 | 0.976 | **0.879** | 92.3% | 92.3% | 60.7% |
| Full (Caption + OCR + Comments + STT) | 0.45 | 0.907 | 0.951 | **0.929** | 84.6% | 92.3% | 78.6% |

## Bảng 3A: Top đặc trưng quan trọng nhất — RandomForest (Mô hình triển khai, 20 đặc trưng cấu trúc)

| Hạng | Đặc trưng | Mức đóng góp |
| :---: | :--- | :---: |
| 1 | `name_in_ocr` | 13.4% |
| 2 | `addr_in_ocr` | 13.0% |
| 3 | `name_in_comments` | 12.1% |
| 4 | `addr_in_stt` | 10.2% |
| 5 | `name_in_stt` | 9.7% |
| 6 | `addr_in_caption` | 9.3% |
| 7 | `only_in_comments` | 4.5% |
| 8 | `addr_in_ocr_tail` | 4.3% |
| 9 | `name_in_caption` | 4.1% |
| 10 | `name_in_poi` | 4.0% |
| 11 | `name_in_ocr_tail` | 3.9% |
| 12 | `ocr_mention_count` | 3.8% |

## Bảng 3B: Top đặc trưng quan trọng nhất — Hybrid: E5 + LightGBM (Chỉ dùng so sánh thực nghiệm)

| Hạng | Đặc trưng | Mức đóng góp |
| :---: | :--- | :---: |
| 1 | `name_in_stt` | 11.6% |
| 2 | `e5_sim_ocr` | 10.8% |
| 3 | `e5_sim_comments` | 10.5% |
| 4 | `addr_in_stt` | 8.1% |
| 5 | `e5_sim_caption` | 7.4% |
| 6 | `addr_in_ocr` | 6.4% |
| 7 | `e5_sim_max_core` | 6.3% |
| 8 | `e5_sim_stt` | 6.2% |
| 9 | `name_in_poi` | 4.8% |
| 10 | `name_in_comments` | 4.2% |
| 11 | `addr_in_caption` | 4.1% |
| 12 | `name_in_ocr` | 3.4% |

## Bảng 4: Phân tích lỗi theo 6 vai trò (`role`) trên Test — Model tốt nhất: `RandomForest`

| Vai trò (`role`) | Đúng / Tổng | Độ chính xác |
| :--- | :---: | :---: |
| `TARGET` | 39 / 41 | 95.1% |
| `OTHER` | 11 / 15 | 73.3% |
| `COMPARISON` | 8 / 8 | 100.0% |
| `PAST` | 2 / 2 | 100.0% |
| `QUESTION` | 1 / 1 | 100.0% |
| `FUTURE` | 0 / 0 | _N/A (0 mẫu trên Test)_ |

### Các ca dự đoán nhầm trên tập Test:
- `V0029` — **Hồng Ký Mì Gia (Các chi nhánh TP.HCM)** (`role=OTHER`): thật=`NO`, dự đoán=`YES` (`prob=0.8331`)
- `V0044` — **Bếp 3 Miền (CS1 Trung Kính)** (`role=OTHER`): thật=`NO`, dự đoán=`YES` (`prob=0.7791`)
- `V0056` — **Bánh Canh Hương - Bánh Canh Chả Cua Rời** (`role=TARGET`): thật=`YES`, dự đoán=`NO` (`prob=0.4423`)
- `V0075` — **Cổng chào Soài Chek** (`role=OTHER`): thật=`NO`, dự đoán=`YES` (`prob=0.4663`)
- `V0086` — **Trạm Nướng (Trạm 1 & Trạm 3)** (`role=OTHER`): thật=`NO`, dự đoán=`YES` (`prob=0.7262`)
- `V0131` — **Lẩu Bò Kho Campuchia Chú Hai** (`role=TARGET`): thật=`YES`, dự đoán=`NO` (`prob=0.3501`)

## Bảng 5: Quét ngưỡng `UNKNOWN` (`threshold`) trên tập Validation — `RandomForest`

| Threshold | Precision | Recall | Binary F1 | Th-VidTop1 | Raw Top-1 |
| :---: | :---: | :---: | :---: | :---: | :---: |
| 0.30 | 0.771 | 1.000 | 0.871 | 100.0% | 100.0% |
| 0.35 | 0.881 | 1.000 | 0.937 | 100.0% | 100.0% |
| 0.40 | 0.902 | 1.000 | 0.949 | 100.0% | 100.0% |
| 0.45 | 0.925 | 1.000 | 0.961 | 100.0% | 100.0% |
| 0.50 | 0.946 | 0.946 | 0.946 | 100.0% | 100.0% |
| 0.55 | 0.939 | 0.838 | 0.886 | 90.0% | 100.0% |
| 0.60 | 0.939 | 0.838 | 0.886 | 90.0% | 100.0% |
| 0.65 | 0.966 | 0.757 | 0.849 | 85.0% | 100.0% |
| 0.70 | 1.000 | 0.622 | 0.767 | 65.0% | 100.0% |
| 0.75 | 1.000 | 0.513 | 0.679 | 55.0% | 100.0% |
| 0.80 | 1.000 | 0.351 | 0.520 | 40.0% | 100.0% |
