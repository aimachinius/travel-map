from uuid import uuid4
from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import JSONResponse

app = FastAPI(title="Mock AI Server (Module 1 + Module 2 VPR)")


@app.get("/health")
def health():
    return {"status": "ok", "service": "mock-ai-server"}


@app.get("/api/v1/health")
def vpr_health():
    return {
        "status": "ok",
        "models_loaded": True,
        "cuda_available": False,
        "gpu_name": "Mock-CPU",
        "store_consistent": True,
        "threshold": 0.581098,
    }


@app.post("/api/v1/extract")
async def extract_location(req: Request):
    try:
        body = await req.json()
    except Exception:
        body = {}

    url = body.get("url", "")
    return {
        "status": "SUCCESS",
        "success": True,
        "video_url": url,
        "data": {
            "video": {
                "title": "Review Quán Bánh Mì Huỳnh Hoa Sài Gòn Nức Tiếng",
                "duration_seconds": 45,
                "file_size_mb": 8.5,
            },
            "transcript": {
                "text": "Hôm nay tụi mình ghé quán Bánh Mì Huỳnh Hoa tại 26 Lê Thị Riêng Quận 1 để thưởng thức ổ bánh mì pate siêu nhiều thịt chả."
            },
            "restaurant": {
                "name": "Bánh Mì Huỳnh Hoa",
                "address": "26 Lê Thị Riêng, Phường Bến Thành, Quận 1, Thành phố Hồ Chí Minh",
                "category": "Ăn Vặt & Đường Phố",
                "confidence_status": "HIGH",
                "evidence_sources": ["audio_transcript", "ocr_text"],
                "evidence": "Bảng hiệu và âm thanh nhắc đến Bánh Mì Huỳnh Hoa 26 Lê Thị Riêng",
            },
            "food_items": ["Bánh mì pate chả", "Bơ tươi"],
        },
        "place": {
            "name": "Bánh Mì Huỳnh Hoa",
            "address": "26 Lê Thị Riêng, Phường Bến Thành, Quận 1, Thành phố Hồ Chí Minh",
            "latitude": 10.7719,
            "longitude": 106.6925,
            "category": "Ăn Vặt & Đường Phố",
            "confidence": 0.95,
        },
        "message": "Trích xuất thông tin thành công từ video",
    }


@app.post("/api/v1/query/sync")
async def mock_vpr_query_sync(
    url: str | None = Form(default=None),
    file: UploadFile | None = File(default=None),
    images: list[UploadFile] | None = File(default=None),
    top_m: int = Form(default=15),
    enroll_if_new: bool = Form(default=False),
    video_id: str | None = Form(default=None),
):
    del top_m, enroll_if_new, video_id
    uploaded_names: list[str] = []
    if file and file.filename:
        uploaded_names.append(file.filename.lower())
    for img in images or []:
        if img and img.filename:
            uploaded_names.append(img.filename.lower())

    similar_videos = [
        {
            "rank": 1,
            "video_id": "venue_001_v1",
            "group_id": "venue_001",
            "venue_name": "Bánh Xèo Bà Dưỡng",
            "address": "280 Hoàng Diệu, Hải Châu, Đà Nẵng",
            "video_url": "https://www.tiktok.com/@namvivu112200/video/7683466063476149524",
            "global_maxsim_score": 3.41,
            "probability": 0.8942,
            "raw_score": 12.64,
            "n_valid_pairs": 4,
            "max_inliers": 168,
            "margin": 11.2,
        },
        {
            "rank": 2,
            "video_id": "venue_002_v1",
            "group_id": "venue_002",
            "venue_name": "Lẩu Bò Vang Danh",
            "address": "Đà Nẵng",
            "video_url": "https://www.tiktok.com/@laubovangdanh/video/7699246675793071380",
            "global_maxsim_score": 2.15,
            "probability": 0.512,
            "raw_score": 5.4,
            "n_valid_pairs": 2,
            "max_inliers": 52,
            "margin": 3.1,
        },
    ]

    # Nếu tên file chứa 'new' hoặc 'khongkhop' -> giả lập NEW_PLACE để test luồng gợi ý quán tương tự
    force_new = any(("new" in n or "khongkhop" in n) for n in uploaded_names) or (
        bool(url) and "newplace" in url.lower()
    )
    if force_new:
        return {
            "decision": "NEW_PLACE",
            "predicted_group_id": None,
            "predicted_venue_name": None,
            "predicted_address": None,
            "best_video_id": None,
            "best_video_url": None,
            "probability": 0.412,
            "threshold": 0.581098,
            "num_query_keyframes": 12,
            "latency_ms": 320,
            "enrolled": False,
            "enrolled_video_id": None,
            "matched_group_videos": [],
            "similar_videos": similar_videos,
        }

    return {
        "decision": "MATCHED",
        "predicted_group_id": "venue_001",
        "predicted_venue_name": "Bánh Xèo Bà Dưỡng",
        "predicted_address": "280 Hoàng Diệu, Hải Châu, Đà Nẵng",
        "best_video_id": "venue_001_v1",
        "best_video_url": "https://www.tiktok.com/@namvivu112200/video/7683466063476149524",
        "probability": 0.8942,
        "threshold": 0.581098,
        "num_query_keyframes": 18,
        "latency_ms": 410,
        "enrolled": bool(url),
        "enrolled_video_id": f"venue_001_auto_{uuid4().hex[:8]}" if url else None,
        "matched_group_videos": [],
        "similar_videos": similar_videos,
    }


@app.post("/api/v1/enroll")
async def mock_vpr_enroll(
    url: str | None = Form(default=None),
    group_id: str = Form(...),
    video_id: str | None = Form(default=None),
    venue_name: str | None = Form(default=None),
    address: str | None = Form(default=None),
):
    del url, group_id, video_id, venue_name, address
    return JSONResponse(
        status_code=202,
        content={
            "job_id": str(uuid4()),
            "job_type": "enroll",
            "status": "queued",
        },
    )
