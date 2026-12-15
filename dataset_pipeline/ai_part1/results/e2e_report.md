# FoodSpot AI Part 1 — Báo cáo Đánh giá End-to-End (Strict 1-to-1)

> **Quy tắc ghép:** Strict 1-to-1 greedy bipartite matching (`score >= 0.50`), chặn ghép sai chi nhánh khi cả hai phía đều có số nhà/tên đường khác nhau (`branch_conflict`). Giới hạn ứng viên: `max_candidates=20`.

## So sánh Trước → Sau (Baseline → Current)

| Tập | Phiên bản | Step-1 Rec | Preds | TP | FP | FN | Precision | Recall | **Strict F1** | Video Hit≥1 | Dup FP |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `val` | Trước (baseline) | 29/37 (78.4%) | 48 | 23 | 25 | 14 | 0.479 | 0.622 | **0.541** | 16/20 (80.0%) | 1 |
| `val` | Sau (updated) | 33/37 (89.2%) | 31 | 25 | 6 | 12 | 0.806 | 0.676 | **0.735** | 16/20 (80.0%) | 2 |
| `test` | Trước (baseline) | 36/41 (87.8%) | 55 | 30 | 25 | 11 | 0.545 | 0.732 | **0.625** | 20/26 (76.9%) | 4 |
| `test` | Sau (updated) | 35/41 (85.4%) | 60 | 31 | 29 | 10 | 0.517 | 0.756 | **0.614** | 20/26 (76.9%) | 6 |

## Tập `VAL` (22 video, 37 GT YES)

- **Step-1 Recall (`max_candidates=20`):** `33/37` (**89.2%**) | **Uncapped (`999`):** `33/37` (89.2%) | Video vượt ngưỡng cắt: `1`
- **End-to-End Strict 1-to-1:** `TP=25`, `FP=6`, `FN=12` → Precision **`0.8065`**, Recall **`0.6757`**, **F1 = `0.7353`** (tổng dự đoán: `31`)
- **Video có mục tiêu trúng ≥ 1 quán:** `16/20` (80.0%)
- **UNKNOWN:** Đúng `2/2` video không mục tiêu (`{'no_candidates': 1, 'below_threshold': 1}`, cỡ mẫu nhỏ — chỉ kiểm tra định tính); từ chối nhầm `4/20` video có mục tiêu.
- **Merge collision (1 ứng viên khớp ≥ 2 GT YES):** `2`

### Phân loại FP

| Loại FP | Số lượng |
| :--- | :---: |
| `duplicate_of_gt` | 2 |
| `wrong_branch_of_gt` | 0 |
| `known_distractor_no` | 0 |
| `unlabeled_noise` | 4 |

### Phân loại FN

| Loại FN | Số lượng |
| :--- | :---: |
| `missed_step1_capped` | 0 |
| `missed_step1_extractor` | 4 |
| `rejected_step2_below_th` | 8 |

<details><summary>Chi tiết toàn bộ FP</summary>

- `V0023` [`duplicate_of_gt`] **Grub & GrinsIII** | `210/115 HỒ SEN, HẢI PHÒNG` (src=`OCR`, prob=`0.6195`) — Bánh Căn An Ơi (10/115 Hồ Sen, Hải Phòng) [score=0.98]
- `V0035` [`unlabeled_noise`] **Tổ hợp ăn van** | `13 Nguyễn Thượng Hiện` (src=`OCR`, prob=`0.8493`) — best_yes=0.00, best_no=0.48
- `V0035` [`unlabeled_noise`] **Giả cầy Cường** | `35 Gia Người` (src=`OCR`, prob=`0.8077`) — best_yes=0.00, best_no=0.00
- `V0049` [`duplicate_of_gt`] **Đạm dà hương vị An Giang** | `167 DƯƠNG QUẢNG HÀM - HN` (src=`OCR`, prob=`0.8067`) — Bún Mắm Miền Tây (21C Ngõ 167 Dương Quảng Hàm, Cầu Giấy, Hà Nội) [score=0.75]
- `V0140` [`unlabeled_noise`] **17 TRƯỜNG CHÍNH** | `17 TRƯỜNG CHÍNH` (src=`OCR`, prob=`0.6593`) — best_yes=0.00, best_no=0.00
- `V0141` [`unlabeled_noise`] **NEN CHA** | `5 Huỳnh Thúc Kháng` (src=`OCR`, prob=`0.7540`) — best_yes=0.00, best_no=0.00

</details>

<details><summary>Chi tiết toàn bộ FN</summary>

- `V0010` [`missed_step1_extractor`] **SHOO HA** | `Nguyễn Du, Thường Tín` — not in 7 uncapped candidates
- `V0035` [`missed_step1_extractor`] **Hạnh - Miến Trộn** | `61/63 Tô Hiến Thành, Hà Nội` — not in 9 uncapped candidates
- `V0051` [`missed_step1_extractor`] **Phở Gà Bún Than Phố Cổ** | `236 Nhan Xuân, Thanh Xuân, Hà Nội` — not in 20 uncapped candidates
- `V0051` [`rejected_step2_below_th`] **Quán Kem Bơ Mẹ Mít** | `P112-B4 Trung Tự, Đống Đa, Hà Nội` — cand='Kem bơ mít' () src=OCR prob=0.3181 match=0.86
- `V0095` [`missed_step1_extractor`] **Ital Food** | `Hàng Điếu, Hoàn Kiếm, Hà Nội` — not in 3 uncapped candidates
- `V0103` [`rejected_step2_below_th`] **Bếp Cô Vi** | `Đường 385 (cách Lê Văn Việt ~300m), Tăng Nhơn Phú A, Quận 9, TP. Thủ Đức` — cand='Đường 385 Tăng Nhơn Phú A Quận 9' () src=POI prob=0.3496 match=0.62
- `V0127` [`rejected_step2_below_th`] **Cà Phê Ba Lù** | `Sài Gòn` — cand='Cafe Bốn Lù' () src=COMMENT prob=0.0086 match=0.70
- `V0140` [`rejected_step2_below_th`] **Bánh Mướt Ram Giò Vinh Tần** | `TP. Hà Tĩnh` — cand='Bánh mướt ram giô Vinh Tần' () src=OCR prob=0.4008 match=1.00
- `V0140` [`rejected_step2_below_th`] **Nhà Hàng Tuấn Thảo (Làng Vịt Thạch Tân)** | `Thạch Tân, Hà Tĩnh` — cand='NHÀ HÀNG TUẤN THẢO' () src=OCR prob=0.3844 match=0.64
- `V0140` [`rejected_step2_below_th`] **Chè Dũng Cúc** | `Chợ Hà Tĩnh` — cand='Chè Dũng Cúc Chợ Hà Tĩnh' () src=OCR prob=0.3713 match=0.84
- `V0140` [`rejected_step2_below_th`] **Nhà Hàng Tim Lam 38** | `Biển Kỳ Xuân, Kỳ Anh, Hà Tĩnh` — cand='Quán Tim Lam 38' () src=OCR prob=0.3413 match=1.00
- `V0141` [`rejected_step2_below_th`] **Ánh - Mì Quảng Phú Chiêm** | `45 Phạm Văn Nghị, Đà Nẵng` — cand='mì quảng Phú Chiêm' () src=OCR prob=0.3134 match=0.92

</details>

### Ví dụ minh họa suy luận

**Đơn quán (đúng):**
- `V0007` → `PRIMARY_FOUND` (`TP=1, FP=0, FN=0`) | GT: Chân Gà Ú Nù — 477 Minh Phụng, Phường Bình Thới, TP. HCM | Dự đoán: `Chânga sốt Thái` (0.89)
- `V0009` → `PRIMARY_FOUND` (`TP=1, FP=0, FN=0`) | GT: Ghẹ Dính — 109 Trích Sài | Dự đoán: `ghẹ dính` (0.68)
**Nhiều quán / Foodtour (đúng):**
- `V0141` → `PRIMARY_FOUND` (`TP=8, FP=1, FN=1`) | GT: Bún Mắm Heo Quay Bà Đông — 145 Huỳnh Thúc Kháng, Đà Nẵng; Gỏi Cá Trích Bùi Huỳnh Như — 376 Cù Chính Lan, Thanh Khê, Đà Nẵng; Bánh Xèo Cô Ba — 248 Trưng Nữ Vương, Đà Nẵng; Bún Bò Bà Diệu — 17 Trần Tống, Đà Nẵng; Cơm Gà Tú Tài — 62 Hải Phòng, Đà Nẵng; Ánh - Mì Quảng Phú Chiêm — 45 Phạm Văn Nghị, Đà Nẵng; Chè Liên — 16 Đường 2/9, Đà Nẵng; Sữa Đậu Dì Thảo — 271 Trưng Nữ Vương, Đà Nẵng; Nexus Garden — 50 Bạch Đằng, Đà Nẵng | Dự đoán: `UCHELIN` (0.76), `NEN CHA` (0.75), `Cơm gà Tú Tài` (0.75), `Mực cuốn bánh tráng` (0.72), `Bún bò Bà Diệu` (0.72), `garden` (0.69), `Chè Liên` (0.69), `Bánhxèo Cô Ba` (0.69), `Sữa đậu dì Thảo` (0.66)
- `V0051` → `PRIMARY_FOUND` (`TP=2, FP=0, FN=2`) | GT: Phở Gà Bún Than Phố Cổ — 236 Nhan Xuân, Thanh Xuân, Hà Nội; Quán Ngan Bến Béo — 65 Phùng Hưng, Hoàn Kiếm, Hà Nội; Quán Kem Bơ Mẹ Mít — P112-B4 Trung Tự, Đống Đa, Hà Nội; Quán Ốc Thực Béo — 144 Phó Đức Chính, Ba Đình, Hà Nội | Dự đoán: `Quán Ốc Thực Béo` (0.86), `DEMITIN CÁC MÓN` (0.77)
**UNKNOWN (từ chối đúng):**
- `V0111` → `UNKNOWN / `no_candidates`` (`TP=0, FP=0, FN=0`) | GT: _(không có mục tiêu)_ | Dự đoán: _(rỗng)_
- `V0114` → `UNKNOWN / `below_threshold`` (`TP=0, FP=0, FN=0`) | GT: _(không có mục tiêu)_ | Dự đoán: _(rỗng)_
**Ca lỗi tiêu biểu:**
- `V0140` → `PRIMARY_FOUND` (`TP=2, FP=1, FN=4`) | GT: Bánh Mướt Ram Giò Vinh Tần — TP. Hà Tĩnh; Bánh Mì Thắng — Ngõ 15 Nguyễn Huy Tự, TP. Hà Tĩnh; Nhà Hàng Tuấn Thảo (Làng Vịt Thạch Tân) — Thạch Tân, Hà Tĩnh; Chè Dũng Cúc — Chợ Hà Tĩnh; Nhà Hàng Tim Lam 38 — Biển Kỳ Xuân, Kỳ Anh, Hà Tĩnh; Quán Mai Trang — 127 Trường Chinh, TP. Vinh | Dự đoán: `Bán chiều tội` (0.88), `ngõ 15 Nguyễn Huy Tự` (0.72), `17 TRƯỜNG CHÍNH` (0.66)
- `V0035` → `PRIMARY_FOUND` (`TP=1, FP=2, FN=1`) | GT: Hạnh - Miến Trộn — 61/63 Tô Hiến Thành, Hà Nội; Nướng Lẩu Anh Vinh — 22 Gầm Cầu ,Hà Nội | Dự đoán: `Tổ hợp ăn van` (0.85), `Phở xào Hồng Kông` (0.83), `Giả cầy Cường` (0.81)
- `V0051` → `PRIMARY_FOUND` (`TP=2, FP=0, FN=2`) | GT: Phở Gà Bún Than Phố Cổ — 236 Nhan Xuân, Thanh Xuân, Hà Nội; Quán Ngan Bến Béo — 65 Phùng Hưng, Hoàn Kiếm, Hà Nội; Quán Kem Bơ Mẹ Mít — P112-B4 Trung Tự, Đống Đa, Hà Nội; Quán Ốc Thực Béo — 144 Phó Đức Chính, Ba Đình, Hà Nội | Dự đoán: `Quán Ốc Thực Béo` (0.86), `DEMITIN CÁC MÓN` (0.77)
- `V0141` → `PRIMARY_FOUND` (`TP=8, FP=1, FN=1`) | GT: Bún Mắm Heo Quay Bà Đông — 145 Huỳnh Thúc Kháng, Đà Nẵng; Gỏi Cá Trích Bùi Huỳnh Như — 376 Cù Chính Lan, Thanh Khê, Đà Nẵng; Bánh Xèo Cô Ba — 248 Trưng Nữ Vương, Đà Nẵng; Bún Bò Bà Diệu — 17 Trần Tống, Đà Nẵng; Cơm Gà Tú Tài — 62 Hải Phòng, Đà Nẵng; Ánh - Mì Quảng Phú Chiêm — 45 Phạm Văn Nghị, Đà Nẵng; Chè Liên — 16 Đường 2/9, Đà Nẵng; Sữa Đậu Dì Thảo — 271 Trưng Nữ Vương, Đà Nẵng; Nexus Garden — 50 Bạch Đằng, Đà Nẵng | Dự đoán: `UCHELIN` (0.76), `NEN CHA` (0.75), `Cơm gà Tú Tài` (0.75), `Mực cuốn bánh tráng` (0.72), `Bún bò Bà Diệu` (0.72), `garden` (0.69), `Chè Liên` (0.69), `Bánhxèo Cô Ba` (0.69), `Sữa đậu dì Thảo` (0.66)

## Tập `TEST` (28 video, 41 GT YES)

- **Step-1 Recall (`max_candidates=20`):** `35/41` (**85.4%**) | **Uncapped (`999`):** `35/41` (85.4%) | Video vượt ngưỡng cắt: `0`
- **End-to-End Strict 1-to-1:** `TP=31`, `FP=29`, `FN=10` → Precision **`0.5167`**, Recall **`0.7561`**, **F1 = `0.6139`** (tổng dự đoán: `60`)
- **Video có mục tiêu trúng ≥ 1 quán:** `20/26` (76.9%)
- **UNKNOWN:** Đúng `2/2` video không mục tiêu (`{'no_candidates': 1, 'below_threshold': 1}`, cỡ mẫu nhỏ — chỉ kiểm tra định tính); từ chối nhầm `6/26` video có mục tiêu.
- **Merge collision (1 ứng viên khớp ≥ 2 GT YES):** `5`

### Phân loại FP

| Loại FP | Số lượng |
| :--- | :---: |
| `duplicate_of_gt` | 6 |
| `wrong_branch_of_gt` | 3 |
| `known_distractor_no` | 7 |
| `unlabeled_noise` | 13 |

### Phân loại FN

| Loại FN | Số lượng |
| :--- | :---: |
| `missed_step1_capped` | 0 |
| `missed_step1_extractor` | 6 |
| `rejected_step2_below_th` | 4 |

<details><summary>Chi tiết toàn bộ FP</summary>

- `V0019` [`duplicate_of_gt`] **Độc quyền tại Hải Phòng** | `244 Phan Bội Châu - HP` (src=`OCR`, prob=`0.7023`) — Hàu Né Vũng Tàu (44 Phan Bội Châu, Hải Phòng) [score=0.84]
- `V0029` [`unlabeled_noise`] **Z chinhánh ở Sài Gòn** | `4/17A Quốc lộ 1A Xã Tân Kiên, NP. HCM` (src=`OCR`, prob=`0.8190`) — best_yes=0.00, best_no=0.00
- `V0029` [`unlabeled_noise`] **2 Đường số 4 Phương An Lac/TPNHCM** | `2 Đường số 4 Phường An Lạc, TP. HCM` (src=`OCR`, prob=`0.8166`) — best_yes=0.00, best_no=0.00
- `V0029` [`unlabeled_noise`] **6A Trần Quý Khoách Phương Tân Định, TP** | `16A Trần Quý Khoách Phương Tân Định, TP.HCM` (src=`OCR`, prob=`0.7926`) — best_yes=0.00, best_no=0.00
- `V0029` [`unlabeled_noise`] **86B Song Hành Phương Bình Trung, TP.HCM** | `86B Song Hành Phường Bình Trưng, TP. HCM` (src=`OCR`, prob=`0.7858`) — best_yes=0.00, best_no=0.36
- `V0029` [`known_distractor_no`] **3 Âu Cơ, Phường Hoa Bình, TR HCM** | `3 Âu Cơ, Phường Hoa Bình, TR HCM` (src=`OCR`, prob=`0.7661`) — [OTHER] Hồng Ký Mì Gia (Các chi nhánh TP.HCM) (TP. HCM (Âu Cơ, Hoàng Diệu, Song Hành...)) [score=0.57]
- `V0029` [`unlabeled_noise`] **612A Hoàng Diệu, Phương Cầu Kiệu, TP. HCM** | `612A Hoàng Diệu, Phương Cầu Kiệu, TP. HCM` (src=`OCR`, prob=`0.7428`) — best_yes=0.00, best_no=0.49
- `V0029` [`unlabeled_noise`] **3586B Song Hành Phường Bình Trưng, TP.HCM** | `3586B Song Hành Phường Bình Trưng, TP.HCM` (src=`OCR`, prob=`0.7413`) — best_yes=0.00, best_no=0.36
- `V0029` [`known_distractor_no`] **203 Âu Cơ, Phường Hoà Bình, TP.HCM** | `203 Âu Cơ, Phường Hoà Bình, TP.HCM` (src=`OCR`, prob=`0.7367`) — [OTHER] Hồng Ký Mì Gia (Các chi nhánh TP.HCM) (TP. HCM (Âu Cơ, Hoàng Diệu, Song Hành...)) [score=0.52]
- `V0029` [`unlabeled_noise`] **CN 6: 2ATHoàng Diệu, Phương Cầu Kiệu, TP.HCM** | `7A Bình Thành, Bình Tân, TP.HCM` (src=`OCR`, prob=`0.7260`) — best_yes=0.00, best_no=0.17
- `V0032` [`unlabeled_noise`] **[Nem Rán** | `4 Dối Rán% Chà Cốm` (src=`OCR`, prob=`0.5934`) — best_yes=0.00, best_no=0.00
- `V0039` [`unlabeled_noise`] **CHI NHÁNK5** | `116 LÊ VĂN SÝ` (src=`OCR`, prob=`0.7558`) — best_yes=0.00, best_no=0.00
- `V0039` [`unlabeled_noise`] **CHI NHÁNH 3** | `420 NGUYỄN TRI PHƯƠNG` (src=`OCR`, prob=`0.7547`) — best_yes=0.00, best_no=0.00
- `V0039` [`unlabeled_noise`] **11/4 NGUYỄN THỊ MINH KHA** | `11/4 NGUYỄN THỊ MINH KHA` (src=`OCR`, prob=`0.7142`) — best_yes=0.00, best_no=0.00
- `V0039` [`unlabeled_noise`] **cổng số bảy nhà và đặc biệt một món này rất là món thử khi tay tâm khăn gi** | `cổng số bảy nhà và đặc biệt một món này rất là món thử khi tay tâm khăn gi` (src=`STT`, prob=`0.5265`) — best_yes=0.41, best_no=0.00
- `V0044` [`known_distractor_no`] **Bepomiền** | `116 Trung Kính` (src=`OCR`, prob=`0.6842`) — [OTHER] Bếp 3 Miền (CS1 Trung Kính) (116 Trung Kính, Hà Nội) [score=1.00]
- `V0046` [`wrong_branch_of_gt`] **Quán Cuốn Xuân Thái Restaurant** | `3 miền, topping đa dạng, rau & nước chấm ăn` (src=`POI`, prob=`0.5763`) — Quán Cuốn Xuân Thái (50 Phạm Huy Thông, Phường Hạnh Thông, Gò Vấp) [name_sim=0.86]
- `V0061` [`wrong_branch_of_gt`] **2 Kem trứng bà Khanh** | `2 Kem trứng bà Khanh` (src=`OCR`, prob=`0.8119`) — Kem Trứng Bà Khanh (55B Hai Bà Trưng, Hoàn Kiếm, Hà Nội) [name_sim=0.97]
- `V0065` [`duplicate_of_gt`] **Oc Kim Anh** | `96 Tran Phu Tha Trang` (src=`OCR`, prob=`0.8990`) — Ốc Kim Anh (96 Trần Phú, Nha Trang) [score=1.00]
- `V0065` [`duplicate_of_gt`] **Bánh can** | `8 Ôcở Nha Trang` (src=`OCR`, prob=`0.8091`) — Bánh Căn Thủy (34 Tống Văn Quang, Nha Trang) [score=0.87]
- `V0065` [`wrong_branch_of_gt`] **QUẢN ỐC** | `430 VŨ THỊ SÁU` (src=`OCR`, prob=`0.8006`) — Ốc Chị Luốc (426 Võ Thị Sáu, Nha Trang) [name_sim=0.67]
- `V0065` [`duplicate_of_gt`] **ANHCAN** | `34 TỔNG VĂN` (src=`OCR`, prob=`0.6434`) — Bánh Căn Thủy (34 Tống Văn Quang, Nha Trang) [score=0.79]
- `V0066` [`unlabeled_noise`] **1970 Ly Thuong Kiet, Hoa** | `1970 Ly Thuong Kiet, Hoa` (src=`OCR`, prob=`0.6820`) — best_yes=0.00, best_no=0.00
- `V0071` [`duplicate_of_gt`] **Nghia Tan** | `` (src=`POI`, prob=`0.4786`) — Bánh Tráng Cuốn Thịt Heo Thanh Vị (Số 8 B20 Ngõ 1 Nghĩa Tân, Cầu Giấy, Hà Nội) [score=0.55]
- `V0075` [`known_distractor_no`] **được tặng nè** | `1 Bò lá giang` (src=`OCR`, prob=`0.6092`) — [OTHER] Cổng chào Soài Chek (Tri Tôn, An Giang) [score=0.67]
- `V0086` [`known_distractor_no`] **BÒ NƯỚNG THAN HOA** | `73 TRẦN THÁI TÔNG` (src=`OCR`, prob=`0.7992`) — [OTHER] Trạm Nướng (Trạm 1 & Trạm 3) (62 Trần Thái Tông & 10 Đại La, Hà Nội) [score=0.65]
- `V0086` [`known_distractor_no`] **62 Trần Thái Tông** | `62 Trần Thái Tông` (src=`OCR`, prob=`0.7601`) — [OTHER] Trạm Nướng (Trạm 1 & Trạm 3) (62 Trần Thái Tông & 10 Đại La, Hà Nội) [score=0.74]
- `V0086` [`known_distractor_no`] **10 Đại La** | `10 Đại La` (src=`OCR`, prob=`0.6823`) — [OTHER] Trạm Nướng (Trạm 1 & Trạm 3) (62 Trần Thái Tông & 10 Đại La, Hà Nội) [score=0.60]
- `V0090` [`duplicate_of_gt`] **Khu tập thể Bắc Thành Công** | `102A K5ngõ10 Láng Hạ` (src=`POI`, prob=`0.7321`) — Bánh Tráng Cuốn Thịt Heo Phương Mai (102A K5 Ngõ 10 Láng Hạ (KTT Bắc Thành Công), Hà Nội) [score=0.63]

</details>

<details><summary>Chi tiết toàn bộ FN</summary>

- `V0012` [`rejected_step2_below_th`] **Sườn Mười** | `Tầng 4, Vincom Phạm Ngọc Thạch` — cand='Sườn Mười' () src=OCR prob=0.3767 match=1.00
- `V0022` [`missed_step1_extractor`] **Bò Bía A Sển** | `Dưới cầu Quang Trung, Cần Thơ` — not in 3 uncapped candidates
- `V0022` [`missed_step1_extractor`] **Bánh Mì Ba Cô** | `Đường Nam Kỳ Khởi Nghĩa, Cần Thơ` — not in 3 uncapped candidates
- `V0022` [`rejected_step2_below_th`] **Nem Nướng / Bò Lá Lốt Cái Răng** | `Cái Răng, Cần Thơ` — cand='Nem nướng bò lá lốt nó dở' () src=COMMENT prob=0.3113 match=0.76
- `V0039` [`missed_step1_extractor`] **TEM Restaurant** | `2C Hồ Xuân Hương, Xuân Hòa, TP. HCM` — not in 8 uncapped candidates
- `V0056` [`missed_step1_extractor`] **Bánh Canh Hương - Bánh Canh Chả Cua Rời** | `393 Phạm Văn Đồng, Huế` — not in 2 uncapped candidates
- `V0076` [`rejected_step2_below_th`] **Khánh Linh Vịt Giòn Da Bắc Kinh** | `81 Phùng Hưng, Hà Đông, Hà Nội` — cand='vịt giòn da Bắc Kinh' () src=CAPTION prob=0.2641 match=0.88
- `V0122` [`rejected_step2_below_th`] **Bánh Xèo Thảo Vy** | `Sài Gòn` — cand='bánh xèo vàng ruộm' () src=CAPTION prob=0.2172 match=0.50
- `V0131` [`missed_step1_extractor`] **Lẩu Bò Kho Campuchia Chú Hai** | `Sài Gòn` — not in 3 uncapped candidates
- `V0137` [`missed_step1_extractor`] **Trứng Cút Nướng Hồng Đào** | `Nguyễn Chí Thanh, TP. HCM` — not in 12 uncapped candidates

</details>

### Ví dụ minh họa suy luận

**Đơn quán (đúng):**
- `V0004` → `PRIMARY_FOUND` (`TP=1, FP=0, FN=0`) | GT: Quán Ốc Bụi — 42C Xóm Đất, Phường Bình Thới, TP. HCM | Dự đoán: `Ốc Bụi` (0.77)
- `V0014` → `PRIMARY_FOUND` (`TP=1, FP=0, FN=0`) | GT: Xô Cajun Seafood Restaurant — 36/3A Nguyễn Gia Trí, P.25, Bình Thạnh | Dự đoán: `Xô Cajun Seafood Restaurant` (0.71)
**Nhiều quán / Foodtour (đúng):**
- `V0061` → `PRIMARY_FOUND` (`TP=6, FP=1, FN=0`) | GT: Mỳ Thái Chua Cay — 106 Trần Nhật Duật, Hoàn Kiếm, Hà Nội; Kem Trứng Bà Khanh — 55B Hai Bà Trưng, Hoàn Kiếm, Hà Nội; Bánh Tráng Cuốn Thịt Heo — 33 Phan Chu Trinh, Hoàn Kiếm, Hà Nội; Bánh Mì Dân Tổ — Ngã ba Cao Thắng & Trần Nhật Duật, Hoàn Kiếm, Hà Nội; Bún Mắm — 42 Lý Thường Kiệt, Hoàn Kiếm, Hà Nội; Lẩu Cá Tầm — 41 Nguyễn Siêu, Hoàn Kiếm, Hà Nội | Dự đoán: `Bánh mì dân tổ` (0.87), `Bánh tráng cuốn thịt heo` (0.87), `Mỹ thái chua cay` (0.87), `2. Kem trứng bà Khanh` (0.81), `2 Kem trứng bà Khanh` (0.81), `6. Lầu cá tầm` (0.81), `5. Bún mắm` (0.56)
- `V0137` → `PRIMARY_FOUND` (`TP=5, FP=0, FN=1`) | GT: Hủ Tiếu Sườn Sụn Chị Mén — 648/28 CMT8, Quận 3, TP. HCM; Bò Bít Tết / Súp Gà 134/5/28 Lạc Long Quân — 134/5/28 Lạc Long Quân, P.3, Quận 10, TP. HCM; Trứng Cút Nướng Hồng Đào — Nguyễn Chí Thanh, TP. HCM; Đậu Hủ Thúi Nhà Họ La — 108/9/10K Nguyễn Kiệm, Gò Vấp, TP. HCM; Bánh Flan 893 Hoàng Sa — 893 Hoàng Sa, Quận 3, TP. HCM; Bánh Tráng Nướng Phan Rang — 42 Đường Số 1, P.10, Tân Bình, TP. HCM | Dự đoán: `Hù Tiểu sườn sun chị mén` (0.91), `Hù Tiểu sườn sụn chị mén` (0.83), `Đậu hù thúi nhà họ la` (0.83), `Bánh tráng nướng Phan Rang` (0.81), `893 Hoàng Sa Q3` (0.74)
**UNKNOWN (từ chối đúng):**
- `V0116` → `UNKNOWN / `no_candidates`` (`TP=0, FP=0, FN=0`) | GT: _(không có mục tiêu)_ | Dự đoán: _(rỗng)_
- `V0128` → `UNKNOWN / `below_threshold`` (`TP=0, FP=0, FN=0`) | GT: _(không có mục tiêu)_ | Dự đoán: _(rỗng)_
**Ca lỗi tiêu biểu:**
- `V0029` → `PRIMARY_FOUND` (`TP=1, FP=9, FN=0`) | GT: Hồng Ký Mì Gia — 131D Trần Hưng Đạo, Ninh Kiều, Cần Thơ | Dự đoán: `MÌ VIT TIÊM HOÀNH THỊ` (0.86), `Z chinhánh ở Sài Gòn` (0.82), `2 Đường số 4 Phương An Lac/TPNHCM` (0.82), `6A Trần Quý Khoách Phương Tân Định, TP` (0.79), `86B Song Hành Phương Bình Trung, TP.HCM` (0.79), `3 Âu Cơ, Phường Hoa Bình, TR HCM` (0.77), `612A Hoàng Diệu, Phương Cầu Kiệu, TP. HCM` (0.74), `3586B Song Hành Phường Bình Trưng, TP.HCM` (0.74), `203 Âu Cơ, Phường Hoà Bình, TP.HCM` (0.74), `CN 6: 2ATHoàng Diệu, Phương Cầu Kiệu, TP.HCM` (0.73)
- `V0039` → `PRIMARY_FOUND` (`TP=1, FP=4, FN=1`) | GT: TEM Restaurant — 2C Hồ Xuân Hương, Xuân Hòa, TP. HCM; Bánh Canh Cua - Bành Bèo Huế — Cổng số 7, Chợ Bến Thành, TP. HCM | Dự đoán: `CHI NHÁNK5` (0.76), `CHI NHÁNH 3` (0.75), `11/4 NGUYỄN THỊ MINH KHA` (0.71), `Bánhbeohuế` (0.61), `cổng số bảy nhà và đặc biệt một món này rất là món thử khi tay tâm khăn gi` (0.53)
- `V0065` → `PRIMARY_FOUND` (`TP=3, FP=4, FN=0`) | GT: Ốc Kim Anh — 96 Trần Phú, Nha Trang; Ốc Chị Luốc — 426 Võ Thị Sáu, Nha Trang; Bánh Căn Thủy — 34 Tống Văn Quang, Nha Trang | Dự đoán: `ốc kim anh` (0.90), `Oc Kim Anh` (0.90), `Ốc Chị Luốc` (0.88), `Bánh can` (0.81), `QUẢN ỐC` (0.80), `bánh căn chị Thuỷ` (0.78), `ANHCAN` (0.64)
- `V0022` → `UNKNOWN / `below_threshold`` (`TP=0, FP=0, FN=3`) | GT: Bò Bía A Sển — Dưới cầu Quang Trung, Cần Thơ; Bánh Mì Ba Cô — Đường Nam Kỳ Khởi Nghĩa, Cần Thơ; Nem Nướng / Bò Lá Lốt Cái Răng — Cái Răng, Cần Thơ | Dự đoán: _(rỗng)_
