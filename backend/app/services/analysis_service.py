import asyncio
import json
import logging
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from geoalchemy2.elements import WKTElement
import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.websocket_manager import websocket_manager
from app.models.analysis_run import AnalysisRun
from app.models.place import Place
from app.models.video import Video
from app.models.video_place_match import VideoPlaceMatch
from app.services.geocoding_service import ArcGISGeocoder
from app.services.video_service import extract_author_from_url

logger = logging.getLogger(__name__)

# Redis queues
QUEUE_HIGH = "queue:high_priority"
QUEUE_LOW = "queue:low_priority"

# In-memory fallback queue for local development / testing without Redis running
_in_memory_high_queue: asyncio.Queue = asyncio.Queue()
_in_memory_low_queue: asyncio.Queue = asyncio.Queue()


def get_redis_client():
    try:
        import redis.asyncio as aioredis
        client = aioredis.from_url(settings.REDIS_URL, decode_responses=True)
        return client
    except Exception as e:
        logger.warning(f"Could not connect to Redis: {e}. Falling back to in-memory queues.")
        return None


async def enqueue_analysis(analysis_run_id: UUID | str, priority: int = 1) -> None:
    """
    Đẩy task phân tích vào Redis Queue:
    - Priority 1 -> queue:high_priority
    - Priority 2 -> queue:low_priority
    """
    run_id_str = str(analysis_run_id)
    redis_client = get_redis_client()
    queue_name = QUEUE_HIGH if priority == 1 else QUEUE_LOW

    if redis_client:
        try:
            await redis_client.rpush(queue_name, run_id_str)
            logger.info(f"Enqueued {run_id_str} to Redis {queue_name}")
            await redis_client.aclose()
            return
        except Exception as e:
            logger.warning(f"Redis rpush error: {e}. Using in-memory fallback.")

    # Fallback in-memory
    if priority == 1:
        await _in_memory_high_queue.put(run_id_str)
    else:
        await _in_memory_low_queue.put(run_id_str)
    logger.info(f"Enqueued {run_id_str} to in-memory queue (priority {priority})")


async def dequeue_next_analysis() -> tuple[str | None, int]:
    """
    Strict Priority Polling:
    Worker luôn kiểm tra queue:high_priority trước.
    Chỉ khi rỗng mới rút từ queue:low_priority.
    """
    redis_client = get_redis_client()
    if redis_client:
        try:
            # 1. Check high priority
            item = await redis_client.lpop(QUEUE_HIGH)
            if item:
                await redis_client.aclose()
                return item, 1

            # 2. Check low priority
            item = await redis_client.lpop(QUEUE_LOW)
            if item:
                await redis_client.aclose()
                return item, 2

            await redis_client.aclose()
        except Exception as e:
            logger.warning(f"Redis lpop error: {e}. Falling back to in-memory.")

    # Fallback in-memory
    if not _in_memory_high_queue.empty():
        item = await _in_memory_high_queue.get()
        return item, 1
    if not _in_memory_low_queue.empty():
        item = await _in_memory_low_queue.get()
        return item, 2

    return None, 0


def start_analysis(db: Session, analysis_run_id: UUID) -> AnalysisRun:
    analysis = db.get(AnalysisRun, analysis_run_id)
    if analysis is None:
        raise ValueError("Không tìm thấy yêu cầu phân tích")

    if analysis.status != "PENDING":
        raise ValueError("Chỉ có thể bắt đầu yêu cầu đang PENDING")

    analysis.status = "PROCESSING"
    analysis.started_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(analysis)
    return analysis


def complete_analysis(
    db: Session,
    analysis_run_id: UUID,
    result_place_id: UUID | None = None,
    keyframes_data: Any = None,
    ocr_data: Any = None,
    execution_metrics: Any = None,
) -> AnalysisRun:
    analysis = db.get(AnalysisRun, analysis_run_id)
    if analysis is None:
        raise ValueError("Không tìm thấy yêu cầu phân tích")

    if analysis.status != "PROCESSING":
        raise ValueError("Yêu cầu phải ở trạng thái PROCESSING")

    analysis.status = "COMPLETED"
    analysis.result_place_id = result_place_id
    analysis.error_message = None
    if keyframes_data is not None:
        analysis.keyframes_data = keyframes_data
    if ocr_data is not None:
        analysis.ocr_data = ocr_data
    if execution_metrics is not None:
        analysis.execution_metrics = execution_metrics
    analysis.completed_at = datetime.now(timezone.utc)

    db.commit()
    db.refresh(analysis)
    return analysis


def fail_analysis(
    db: Session,
    analysis_run_id: UUID,
    error_message: str,
) -> AnalysisRun:
    analysis = db.get(AnalysisRun, analysis_run_id)
    if analysis is None:
        raise ValueError("Không tìm thấy yêu cầu phân tích")

    if analysis.status not in ("PENDING", "PROCESSING"):
        raise ValueError("Không thể đánh dấu thất bại cho yêu cầu này")

    analysis.status = "FAILED"
    analysis.error_message = error_message
    analysis.completed_at = datetime.now(timezone.utc)

    db.commit()
    db.refresh(analysis)
    return analysis


async def process_analysis_run(
    db: Session,
    analysis_run_id: UUID,
    http_client: httpx.AsyncClient | None = None,
) -> AnalysisRun:
    """
    Luồng 3: Thực thi phân tích 1 task:
    1. start_analysis -> notify WebSocket PROCESSING
    2. Gọi External AI Server qua POST AI_SERVER_EXTRACT_URL (timeout=180s)
    3. Cập nhật videos & geocode address qua ArcGIS
    4. complete_analysis -> notify WebSocket COMPLETED
    """
    analysis = db.get(AnalysisRun, analysis_run_id)
    if not analysis:
        raise ValueError(f"AnalysisRun {analysis_run_id} not found")

    # 1. Đổi status -> PROCESSING
    analysis = start_analysis(db, analysis_run_id)
    if analysis.trigger_source == "USER_SUBMIT" and analysis.user_id:
        await websocket_manager.broadcast_analysis_update(
            user_id=analysis.user_id,
            analysis_run_id=analysis.id,
            video_id=analysis.video_id,
            status="PROCESSING",
        )

    # 2. Gọi External AI Server
    should_close_client = False
    if http_client is None:
        http_client = httpx.AsyncClient(timeout=float(settings.AI_REQUEST_TIMEOUT))
        should_close_client = True

    try:
        print("\n" + "=" * 70)
        print(f"🚀 [BACKEND] BẮT ĐẦU PHÂN TÍCH VIDEO CHO RUN: {analysis_run_id}")
        print(f"🎬 [VIDEO URL] : {analysis.submitted_url}")
        print(f"🌐 [AI SERVER URL] : {settings.AI_SERVER_EXTRACT_URL}")
        print("=" * 70)
        logger.info(f">>> Gửi POST tới AI Server: {settings.AI_SERVER_EXTRACT_URL}")

        payload = {"url": analysis.submitted_url}
        ai_resp = await http_client.post(settings.AI_SERVER_EXTRACT_URL, json=payload)

        print(f"📥 [AI SERVER] Mã phản hồi HTTP: {ai_resp.status_code}")

        if ai_resp.status_code != 200:
            err_msg = f"AI Server returned HTTP {ai_resp.status_code}: {ai_resp.text[:200]}"
            print(f"❌ [LỖI AI SERVER]: {err_msg}")
            fail_analysis(db, analysis.id, err_msg)
            if analysis.trigger_source == "USER_SUBMIT" and analysis.user_id:
                await websocket_manager.broadcast_analysis_update(
                    user_id=analysis.user_id,
                    analysis_run_id=analysis.id,
                    video_id=analysis.video_id,
                    status="FAILED",
                    error_message=err_msg,
                )
            return analysis

        resp_json = ai_resp.json()
        status_val = str(resp_json.get("status") or "").upper()
        is_success = resp_json.get("success") is True or status_val == "SUCCESS"
        if not is_success:
            err_msg = (
                resp_json.get("error_message")
                or resp_json.get("message")
                or resp_json.get("error")
                or "AI extraction did not return SUCCESS"
            )
            fail_analysis(db, analysis.id, err_msg)
            if analysis.trigger_source == "USER_SUBMIT" and analysis.user_id:
                await websocket_manager.broadcast_analysis_update(
                    user_id=analysis.user_id,
                    analysis_run_id=analysis.id,
                    video_id=analysis.video_id,
                    status="FAILED",
                    error_message=err_msg,
                )
            return analysis

        data = resp_json.get("data")
        if not isinstance(data, dict):
            data = {}

        # 3. Ánh xạ response vào Database
        video = db.get(Video, analysis.video_id) if analysis.video_id else None
        v_info = data.get("video")
        if video and isinstance(v_info, dict):
            if v_info.get("duration_seconds") is not None:
                video.duration_seconds = v_info.get("duration_seconds")
            if v_info.get("file_size_mb") is not None:
                video.file_size_mb = v_info.get("file_size_mb")
            if v_info.get("title") and (not video.title or video.title.strip() == "Video review ẩm thực"):
                video.title = v_info.get("title")
            if v_info.get("author_name") and not video.author_name:
                video.author_name = str(v_info.get("author_name")).lstrip("@")

        if video and not video.author_name:
            inferred_author = extract_author_from_url(video.video_url or analysis.submitted_url or "")
            if inferred_author:
                video.author_name = inferred_author

        if video and "transcript" in data:
            t_info = data.get("transcript")
            transcript_text = None
            if isinstance(t_info, dict):
                transcript_text = t_info.get("text")
            elif isinstance(t_info, str):
                transcript_text = t_info
            video.transcript = transcript_text
            video.transcript_text = transcript_text

        result_place = None
        restaurant_data = data.get("restaurant")
        if restaurant_data and isinstance(restaurant_data, dict) and restaurant_data.get("name"):
            rest_name = restaurant_data.get("name")
            rest_addr = restaurant_data.get("address") or ""
            raw_conf = str(restaurant_data.get("confidence_status") or "MEDIUM").strip().upper()
            conf_map = {
                "CAO": "HIGH",
                "HIGH": "HIGH",
                "TRUNG BÌNH": "MEDIUM",
                "TRUNG BINH": "MEDIUM",
                "VỪA": "MEDIUM",
                "VUA": "MEDIUM",
                "MEDIUM": "MEDIUM",
                "THẤP": "LOW",
                "THAP": "LOW",
                "LOW": "LOW",
            }
            confidence_status = conf_map.get(raw_conf, "MEDIUM")
            evidence_sources = restaurant_data.get("evidence_sources") or []
            evidence = restaurant_data.get("evidence")

            # Geocode địa chỉ qua ArcGIS (kèm fallback tên quán + địa chỉ khi thiếu tọa độ)
            lat, lon, norm_addr = await ArcGISGeocoder.geocode_address(rest_addr, client=http_client)
            if (lat is None or lon is None) and rest_name:
                combined_query = f"{rest_name}, {rest_addr}".strip(", ")
                if combined_query and combined_query != rest_addr:
                    lat, lon, norm_addr = await ArcGISGeocoder.geocode_address(combined_query, client=http_client)
            if (lat is None or lon is None) and rest_name and rest_addr:
                lat, lon, norm_addr = await ArcGISGeocoder.geocode_address(rest_name, client=http_client)

            if video and (not video.title or video.title.strip() == "Video review ẩm thực"):
                video.title = rest_name

            print("\n" + "=" * 70)
            print("🎉 [KẾT QUẢ TRÍCH XUẤT THÀNH CÔNG TỪ AI SERVER & ARCGIS]")
            print(f"🏪 Quán ăn   : {rest_name}")
            print(f"🏠 Địa chỉ   : {rest_addr}")
            print(f"📍 Tọa độ GPS: Latitude={lat}, Longitude={lon}")
            print(f"🗺️ Chuẩn hóa : {norm_addr}")
            print(f"🎯 Độ tin cậy: {confidence_status}")
            print("=" * 70 + "\n")

            # Tìm kiếm place đã tồn tại (theo name + address hoặc name khi address trống)
            existing_place = None
            if rest_addr:
                existing_place = db.scalar(
                    select(Place).where(Place.name == rest_name, Place.address == rest_addr)
                )
            else:
                existing_place = db.scalar(
                    select(Place).where(Place.name == rest_name)
                )

            if existing_place:
                result_place = existing_place
                if lat is not None and lon is not None and not result_place.location:
                    result_place.latitude = lat
                    result_place.longitude = lon
                    result_place.normalized_address = norm_addr
                    result_place.location = WKTElement(f"POINT({lon} {lat})", srid=4326)
            else:
                loc_wkt = WKTElement(f"POINT({lon} {lat})", srid=4326) if (lat is not None and lon is not None) else None
                result_place = Place(
                    name=rest_name,
                    address=rest_addr,
                    normalized_address=norm_addr,
                    location=loc_wkt,
                    latitude=lat,
                    longitude=lon,
                    category=restaurant_data.get("category") or "Quán ăn",
                )
                db.add(result_place)
                db.flush()

            # Tạo hoặc cập nhật video_place_matches
            if video and result_place:
                match_existing = db.scalar(
                    select(VideoPlaceMatch).where(
                        VideoPlaceMatch.video_id == video.id,
                        VideoPlaceMatch.place_id == result_place.id,
                    )
                )
                if not match_existing:
                    match = VideoPlaceMatch(
                        video_id=video.id,
                        place_id=result_place.id,
                        confidence_status=confidence_status,
                        evidence_sources=evidence_sources,
                        evidence=evidence,
                    )
                    db.add(match)
                else:
                    match_existing.confidence_status = confidence_status
                    if evidence_sources:
                        match_existing.evidence_sources = evidence_sources
                    if evidence:
                        match_existing.evidence = evidence

        # 4. complete_analysis
        analysis = complete_analysis(
            db=db,
            analysis_run_id=analysis.id,
            result_place_id=result_place.id if result_place else None,
            keyframes_data=data.get("keyframes"),
            ocr_data=data.get("frames_ocr_details") or data.get("ocr_data"),
            execution_metrics=data.get("execution_metrics"),
        )

        # 5. Thông báo WebSocket COMPLETED
        if analysis.trigger_source == "USER_SUBMIT" and analysis.user_id:
            rest_dict = None
            if result_place:
                rest_dict = {
                    "id": str(result_place.id),
                    "name": result_place.name,
                    "address": result_place.normalized_address or result_place.address,
                    "latitude": result_place.latitude,
                    "longitude": result_place.longitude,
                }
            await websocket_manager.broadcast_analysis_update(
                user_id=analysis.user_id,
                analysis_run_id=analysis.id,
                video_id=analysis.video_id,
                status="COMPLETED",
                restaurant=rest_dict,
                error_message=None,
            )

        return analysis

    except Exception as exc:
        logger.exception(f"Unexpected error analyzing run {analysis_run_id}: {exc}")
        err_msg = str(exc)
        fail_analysis(db, analysis.id, err_msg)
        if analysis.trigger_source == "USER_SUBMIT" and analysis.user_id:
            await websocket_manager.broadcast_analysis_update(
                user_id=analysis.user_id,
                analysis_run_id=analysis.id,
                video_id=analysis.video_id,
                status="FAILED",
                error_message=err_msg,
            )
        return analysis

    finally:
        if should_close_client:
            await http_client.aclose()
