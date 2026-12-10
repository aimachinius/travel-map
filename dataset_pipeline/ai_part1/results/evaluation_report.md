# FoodSpot AI Part 1 — Báo cáo Đánh giá & So sánh Mô hình

> **Trạng thái dữ liệu:** `include_draft=False` | Tổng: **141 video (370 ứng viên)** | Train: `91 video (243 ứng viên)` | Val: `22 video (60 ứng viên)` | Test (khóa kín): `28 video (67 ứng viên)`

## Bảng 1: So sánh các mô hình tự train (trên tập Test khóa kín)

| Mô hình | Train (s) | Val F1 | Threshold | Test Prec | Test Rec | **Test F1** | Test VidTop1 | Exact Video |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| LogisticRegression | 0.033s | 0.897 | 0.35 | 0.854 | 0.854 | **0.854** | 69.2% | 64.3% |
| RandomForest ⭐ | 0.176s | 0.961 | 0.45 | 0.907 | 0.951 | **0.929** | 84.6% | 78.6% |
| LightGBM | 0.297s | 0.917 | 0.60 | 0.884 | 0.927 | **0.905** | 84.6% | 71.4% |
| Hybrid: E5 + MLP | 0.12s | 0.833 | 0.50 | 0.771 | 0.902 | **0.832** | 88.5% | 57.1% |
| Hybrid: E5 + LightGBM | 0.038s | 0.960 | 0.30 | 0.870 | 0.976 | **0.919** | 92.3% | 75.0% |

## Bảng 2: Ablation Study theo nguồn dữ liệu (trên tập Test)

| Tổ hợp nguồn dữ liệu | Precision | Recall | **F1-score** | VidTop1 |
| :--- | :---: | :---: | :---: | :---: |
| Caption + POI only | 0.656 | 0.976 | **0.784** | 69.2% |
| Caption + OCR (No STT) | 0.792 | 0.927 | **0.854** | 84.6% |
| Caption + OCR + Comments (No STT) | 0.800 | 0.976 | **0.879** | 92.3% |
| Full (Caption + OCR + Comments + STT) | 0.907 | 0.951 | **0.929** | 84.6% |

## Bảng 3: Top đặc trưng quan trọng nhất (Feature Importance — LightGBM)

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

## Bảng 4: Phân tích lỗi theo 6 vai trò (`role`) trên Test — Model tốt nhất: `RandomForest`

| Vai trò (`role`) | Đúng / Tổng | Độ chính xác |
| :--- | :---: | :---: |
| `COMPARISON` | 8 / 8 | 100.0% |
| `OTHER` | 11 / 15 | 73.3% |
| `PAST` | 2 / 2 | 100.0% |
| `QUESTION` | 1 / 1 | 100.0% |
| `TARGET` | 39 / 41 | 95.1% |

### Các ca dự đoán nhầm trên tập Test:
- `V0029` — **Hồng Ký Mì Gia (Các chi nhánh TP.HCM)** (`role=OTHER`): thật=`NO`, dự đoán=`YES` (`prob=0.8331`)
- `V0044` — **Bếp 3 Miền (CS1 Trung Kính)** (`role=OTHER`): thật=`NO`, dự đoán=`YES` (`prob=0.7791`)
- `V0056` — **Bánh Canh Hương - Bánh Canh Chả Cua Rời** (`role=TARGET`): thật=`YES`, dự đoán=`NO` (`prob=0.4423`)
- `V0075` — **Cổng chào Soài Chek** (`role=OTHER`): thật=`NO`, dự đoán=`YES` (`prob=0.4663`)
- `V0086` — **Trạm Nướng (Trạm 1 & Trạm 3)** (`role=OTHER`): thật=`NO`, dự đoán=`YES` (`prob=0.7262`)
- `V0131` — **Lẩu Bò Kho Campuchia Chú Hai** (`role=TARGET`): thật=`YES`, dự đoán=`NO` (`prob=0.3501`)

## Bảng 5: Quét ngưỡng `UNKNOWN` (`threshold`) trên tập Validation — `RandomForest`

| Threshold | Precision | Recall | F1-score | VidTop1 |
| :---: | :---: | :---: | :---: | :---: |
| 0.30 | 0.771 | 1.000 | 0.871 | 100.0% |
| 0.35 | 0.881 | 1.000 | 0.937 | 100.0% |
| 0.40 | 0.902 | 1.000 | 0.949 | 100.0% |
| 0.45 | 0.925 | 1.000 | 0.961 | 100.0% |
| 0.50 | 0.946 | 0.946 | 0.946 | 100.0% |
| 0.55 | 0.939 | 0.838 | 0.886 | 90.0% |
| 0.60 | 0.939 | 0.838 | 0.886 | 90.0% |
| 0.65 | 0.966 | 0.757 | 0.849 | 85.0% |
| 0.70 | 1.000 | 0.622 | 0.767 | 65.0% |
| 0.75 | 1.000 | 0.513 | 0.679 | 55.0% |
| 0.80 | 1.000 | 0.351 | 0.520 | 40.0% |
