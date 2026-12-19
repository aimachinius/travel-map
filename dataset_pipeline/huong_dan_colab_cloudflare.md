# Hướng dẫn chạy AI Server (`ai_part1`) trên Google Colab GPU + Cloudflare Tunnel

Tài liệu này hướng dẫn cách chạy toàn bộ AI Server (GetText + OCR + Whisper STT + Classifier) trên **GPU T4 miễn phí của Google Colab**, mở công khai qua **Cloudflare Quick Tunnel** (không cần tài khoản hay tên miền) và kết nối về **Backend chạy local bằng Docker** mà không cần bật container `ai-pipeline` trên máy cá nhân (tiết kiệm RAM và ổ C).

---

## Phần 1: Thiết lập và chạy AI Server trên Google Colab

### Bước 1: Bật GPU T4
1. Mở [Google Colab](https://colab.research.google.com) và tạo một Notebook mới.
2. Trên thanh menu chọn: **Runtime → Change runtime type → Hardware accelerator: `T4 GPU` → Save**.

---

### Bước 2: Kiểm tra GPU (Cell 1)
Chạy cell sau để chắc chắn Colab đã cấp GPU T4:

```bash
!nvidia-smi
```

> Phải thấy hiển thị **Tesla T4** (VRAM ~15 GB).

---

### Bước 3: Đưa thư mục `dataset_pipeline` vào `/content` (Cell 2)
Chọn **1 trong 2 cách** dưới đây (tất cả đều chạy bằng lệnh, không cần thao tác kéo thả thủ công).

#### Cách A: Clone từ GitHub

* **Nếu repo Public:**
```bash
!rm -rf /content/project /content/dataset_pipeline
!git clone https://github.com/<USER>/<REPO>.git /content/project
!cp -r /content/project/dataset_pipeline /content/dataset_pipeline
!ls -la /content/dataset_pipeline
```

* **Nếu repo Private (dùng GitHub Personal Access Token):**
```bash
!rm -rf /content/project /content/dataset_pipeline
!git clone https://<GITHUB_TOKEN>@github.com/<USER>/<REPO>.git /content/project
!cp -r /content/project/dataset_pipeline /content/dataset_pipeline
!ls -la /content/dataset_pipeline
```

#### Cách B: Copy từ Google Drive sang `/content`
*(Trước đó bạn đã upload thư mục `dataset_pipeline` lên Google Drive, ví dụ tại `MyDrive/PBL6/dataset_pipeline` — hãy sửa lại đường dẫn cho khớp với Drive của bạn)*:

```python
from google.colab import drive
drive.mount('/content/drive')

!rm -rf /content/dataset_pipeline
!cp -r "/content/drive/MyDrive/PBL6/dataset_pipeline" /content/dataset_pipeline
!ls -la /content/dataset_pipeline
```

#### Kiểm tra nhanh các file cốt lõi đã có đủ chưa:
```bash
!ls -la /content/dataset_pipeline/ai_part1/api_server.py
!ls -la /content/dataset_pipeline/ai_part1/artifacts/best_model.joblib
!ls -la /content/dataset_pipeline/modules/image_to_text/onnx/det.onnx
```

> Cả 3 lệnh trên đều phải tìm thấy file, không được báo `No such file or directory`.

---

### Bước 4: Cài thư viện hệ thống, Python packages, ONNX GPU, Playwright & kiểm tra GPU (Cell 3)

> **Lưu ý:** Dùng `--no-deps` cho các package chính giúp giữ nguyên `NumPy`, `PyTorch` CUDA sẵn có của Colab không bị xung đột phiên bản; đồng thời bổ sung rõ `greenlet`, `pyee` (cho Playwright) và `av>=12.0.0` (cho `faster-whisper`).

```python
%cd /content/dataset_pipeline

import subprocess
import sys
import importlib

PYTHON = sys.executable

def run(cmd, description):
    print(f"\n{'='*65}\n{description}\n{'='*65}")
    result = subprocess.run(cmd, shell=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(
            f"\nTHẤT BẠI: {description}\n"
            f"Mã lỗi: {result.returncode}\n"
            "Xem thông báo lỗi phía trên."
        )

# 1. Thư viện hệ thống
run("apt-get update -qq", "Cập nhật danh sách package hệ thống")
run("apt-get install -y -qq ffmpeg libgl1 libglib2.0-0", "Cài FFmpeg và thư viện hệ thống")

# 2. Cài các package chính (--no-deps tránh pip đụng vào NumPy/PyTorch nền của Colab)
packages = [
    "yt-dlp>=2024.1.0",
    "lightgbm>=4.7.0",
    "faster-whisper>=1.1.0",
    "noisereduce>=3.0.0",
    "webrtcvad-wheels>=2.0.10",
    "pyclipper>=1.3.0.post5",
    "vietocr>=0.3.13",
    "playwright>=1.40.0",
]

run(
    f'"{PYTHON}" -m pip install --upgrade --no-deps ' +
    " ".join(f'"{p}"' for p in packages),
    "Cài các package chính"
)

# 3. Bổ sung dependencies cần thiết (gồm greenlet/pyee cho Playwright và av>=12 cho faster-whisper)
run(
    f'"{PYTHON}" -m pip install --upgrade '
    '"greenlet" "pyee" "av>=12.0.0" '
    '"tokenizers" "ctranslate2" "onnx" '
    '"opencv-python-headless" "shapely" "six" '
    '"requests" "openpyxl" "scikit-learn" '
    '"fastapi" "uvicorn" "pydantic" '
    '"sentence-transformers" "transformers" "accelerate" '
    '"matplotlib"',
    "Bổ sung dependencies cần thiết"
)

# 4. Giữ ONNX Runtime GPU, không cài bản CPU
run(
    f'"{PYTHON}" -m pip install --upgrade --no-deps "onnxruntime-gpu==1.32.0"',
    "Thiết lập ONNX Runtime GPU"
)

# 5. Cài Chromium cho Playwright
run(
    f'"{PYTHON}" -m playwright install --with-deps chromium',
    "Cài Chromium và dependencies cho Playwright"
)

# 6. Kiểm tra package
print("\n========== KIỂM TRA THƯ VIỆN ==========")

packages_check = {
    "numpy": "numpy",
    "torch": "torch",
    "yt-dlp": "yt_dlp",
    "lightgbm": "lightgbm",
    "playwright": "playwright.sync_api",
    "greenlet": "greenlet",
    "av": "av",
    "fastapi": "fastapi",
    "uvicorn": "uvicorn",
    "pydantic": "pydantic",
    "sentence-transformers": "sentence_transformers",
    "transformers": "transformers",
    "accelerate": "accelerate",
    "faster-whisper": "faster_whisper",
    "noisereduce": "noisereduce",
    "webrtcvad": "webrtcvad",
    "opencv": "cv2",
    "Pillow": "PIL",
    "onnxruntime": "onnxruntime",
    "pyclipper": "pyclipper",
    "vietocr": "vietocr",
    "matplotlib": "matplotlib",
    "shapely": "shapely",
    "six": "six",
}

errors = []

for name, module in packages_check.items():
    try:
        imported = importlib.import_module(module)
        version = getattr(imported, "__version__", "OK")
        print(f"[OK] {name}: {version}")
    except Exception as e:
        errors.append(name)
        print(f"[ERROR] {name}: {type(e).__name__}: {e}")

# 7. Kiểm tra GPU
print("\n========== KIỂM TRA GPU ==========")

import torch
print("PyTorch:", torch.__version__)
print("CUDA available:", torch.cuda.is_available())
if torch.cuda.is_available():
    print("GPU:", torch.cuda.get_device_name(0))

import onnxruntime as ort
providers = ort.get_available_providers()
print("ONNX Runtime:", ort.__version__)
print("ONNX Providers:", providers)
assert "CUDAExecutionProvider" in providers, "LỖI: ONNX chưa nhận CUDA!"

# 8. Tổng kết
print("\n========== KẾT QUẢ ==========")
if errors:
    print("CÁC PACKAGE CẦN KIỂM TRA:", ", ".join(errors))
else:
    print("TẤT CẢ PACKAGE ĐÃ IMPORT THÀNH CÔNG")

print("HOÀN TẤT CELL CÀI ĐẶT")
```

---

### Bước 5: Cài đặt Cloudflare Tunnel (`cloudflared`) (Cell 4)

```bash
!wget -q https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64 -O /usr/local/bin/cloudflared
!chmod +x /usr/local/bin/cloudflared
!cloudflared --version
```

---

### Bước 6: Khởi động AI Server (xem log trực tiếp) + Cloudflare Tunnel (Terminal hoặc Cell 5)

> **Lưu ý quan trọng — Lần đầu tải `vinai/PhoWhisper-small` (chỉ cần làm 1 lần duy nhất):**
> * `vinai/PhoWhisper-small` là gated repo trên HuggingFace. Trước lần chạy đầu tiên (khi chưa có `model.bin` trong Google Drive cache):
>   1. Mở https://huggingface.co/vinai/PhoWhisper-small → đăng nhập HuggingFace → bấm **Agree / Access repository**.
>   2. Vào https://huggingface.co/settings/tokens → tạo 1 token quyền **Read** (`hf_...`).
>   3. Export `HF_TOKEN` trước khi chạy server (từ lần sau khi đã cache vào Google Drive thì không cần bước này nữa).
> * File [run_colab_server.py](file:///e:/PBL6/refactor_project/dataset_pipeline/run_colab_server.py) sẽ tự bật **Cloudflare Quick Tunnel** và chạy **duy nhất 1 tiến trình `uvicorn`** trực tiếp trên màn hình để bạn theo dõi toàn bộ log preload model và log từng request theo thời gian thực.
> * Nếu chạy trong **Terminal của Colab** (khuyên dùng để các cell Notebook vẫn rảnh): bỏ dấu `!` ở đầu lệnh, bấm `Ctrl + C` để dừng. Nếu chạy trong **Cell Notebook**: thêm dấu `!` ở đầu lệnh, bấm nút **Stop (■)** để dừng.

* **Chạy trong Terminal Colab (có cache model lên Google Drive — khuyên dùng):**
```bash
export HF_TOKEN="hf_TOKEN_CUA_BAN"
python /content/dataset_pipeline/run_colab_server.py --device cuda --port 8002 --cache-dir /content/drive/MyDrive/foodspot_cache
```

* **Hoặc chạy mặc định (không dùng Google Drive cache):**
```bash
export HF_TOKEN="hf_TOKEN_CUA_BAN"
python /content/dataset_pipeline/run_colab_server.py --device cuda --port 8002
```

> Khi thấy màn hình in **`AI SERVER READY: {"rf_loaded": true, "ocr_loaded": true, "stt_loaded": true, ...}`** và **`EXTRACT ENDPOINT: https://xxxx.trycloudflare.com/api/v1/extract`** là cả 4 model đều đã sẵn sàng. Copy link đó rồi chuyển sang Phần 2 ở máy local.

---

### Bước 7: Kiểm tra kết nối từ bên ngoài (tùy chọn — chạy từ máy local hoặc terminal khác)
Thay `<PUBLIC_URL>` bằng link `https://xxxx.trycloudflare.com` vừa in ra ở Bước 6:

```bash
# 1. Kiểm tra health check qua Cloudflare
curl -s <PUBLIC_URL>/health

# 2. (Tùy chọn) Test thử 1 link TikTok thật xem pipeline chạy end-to-end có lỗi không
curl -s -X POST <PUBLIC_URL>/api/v1/extract \
  -H "Content-Type: application/json" \
  -d '{"url": "https://www.tiktok.com/@<user>/video/<video_id>"}'
```

---

## Phần 2: Kết nối từ máy Local (Windows)

### Bước 1: Cập nhật URL trong `docker-compose.yml`
Mở file `docker-compose.yml`, tìm phần `environment` của service `backend` (khoảng dòng 52–55), comment dòng `http://ai-pipeline:8002/api/v1/extract` và dán link Cloudflare của bạn vào:

```yaml
      # AI_SERVER_EXTRACT_URL: http://mock-ai:8001/api/v1/extract
      AI_SERVER_EXTRACT_URL: https://<link-cloudflare-vua-tao>.trycloudflare.com/api/v1/extract
      # AI_SERVER_EXTRACT_URL: http://ai-pipeline:8002/api/v1/extract
      AI_REQUEST_TIMEOUT: 360
```

### Bước 2: Khởi động Docker local (bỏ qua container `ai-pipeline`)
Mở PowerShell tại thư mục gốc dự án và chạy:

```powershell
docker compose up -d backend front
```

> **Giải thích:** Vì `backend` chỉ `depends_on` `db`, `redis`, `mock-ai`, lệnh này sẽ tự bật 5 service nhẹ (`db`, `redis`, `mock-ai`, `backend`, `front`) và **bỏ qua hoàn toàn `ai-pipeline`** — máy bạn không tốn ổ C build image AI và không tốn RAM.

### Bước 3: Xem log Backend khi test
```powershell
docker compose logs -f backend
```

### Bước 4: Khi link Cloudflare thay đổi (sau mỗi lần restart Colab)
1. Dán link `https://xxxx.trycloudflare.com/api/v1/extract` mới vào `docker-compose.yml`.
2. Chạy lại duy nhất lệnh sau để `backend` nạp lại biến môi trường mới:

```powershell
docker compose up -d backend
```

---

## Phần 3: Xử lý sự cố thường gặp

1. **Lỗi `502 Bad Gateway` khi gọi link `trycloudflare.com`:**
   - Nguyên nhân: Server `uvicorn` trên Colab bị crash hoặc chưa khởi động xong.
   - Cách kiểm tra: Chạy `!tail -n 100 /content/ai_server.log` trên Colab để xem chi tiết lỗi.

2. **Lần đầu gọi `/api/v1/extract` bị chậm (~1–2 phút) dù chạy GPU:**
   - Hoàn toàn bình thường. Lần đầu chạy sẽ tải và convert model `vinai/PhoWhisper-small` sang CTranslate2 cũng như tải weight VietOCR. Từ video thứ 2 trở đi sẽ rất nhanh.

3. **Lỗi ONNX không nhận `CUDAExecutionProvider`:**
   - Chạy lại 2 lệnh sau rồi **Restart session** (`Runtime → Restart session`), sau đó chạy tiếp từ **Bước 5**:
   ```bash
   !pip uninstall -y onnxruntime onnxruntime-gpu
   !pip install -q onnxruntime-gpu
   ```

4. **Lỗi xung đột NumPy (`A module that was compiled using NumPy 1.x cannot be run in NumPy 2.x`):**
   - Do đã import thư viện trước khi chạy `pip install -r requirements.txt`.
   - Khắc phục: Chọn **Runtime → Restart session**, sau đó chạy thẳng từ **Bước 5** (không cần cài lại thư viện).

5. **Colab tự ngắt kết nối khi để lâu:**
   - Colab bản miễn phí sẽ ngắt nếu để tab idle quá ~60–90 phút. Trong lúc đang test nên giữ tab Colab mở. Nếu bị ngắt, chạy lại từ **Bước 2** và cập nhật link Cloudflare mới vào `docker-compose.yml`.

6. **Backend báo lỗi `Tunnel/Network error`:**
   - Backend đã có sẵn cơ chế tự động `RETRY` tối đa 3 lần (mỗi lần cách nhau 15 giây).
   - Kiểm tra lại link trong `docker-compose.yml` đã có đúng đuôi `/api/v1/extract` chưa và test lại bằng `curl https://<link>.trycloudflare.com/health`.

