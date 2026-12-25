import asyncio
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from geoalchemy2.elements import WKTElement
import httpx
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.websocket_manager import websocket_manager
from app.db.session import SessionLocal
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

# Singleton async Redis client
_redis_client = None


def get_redis_client():
    global _redis_client
    if _redis_client is not None:
        return _redis_client
    try:
        import redis.asyncio as aioredis

        _redis_client = aioredis.from_url(
            settings.REDIS_URL,
            decode_responses=True,
            socket_connect_timeout=2.0,
            socket_timeout=5.0,
        )
        return _redis_client
    except Exception as e:
        logger.warning(f"Could not connect to Redis: {e}. Falling back to in-memory queues.")
        return None


async def close_redis_client() -> None:
    global _redis_client
    if _redis_client is not None:
        try:
            await _redis_client.aclose()
        except Exception:
            pass
        _redis_client = None


def _normalize_match_text(text: str | None) -> str:
    """Chuẩn hóa nhẹ chuỗi tên quán / địa chỉ để giảm tách trùng Place do khác hoa thường, khoảng trắng, dấu phẩy."""
    if not text:
        return ""
    cleaned = re.sub(r"[,.;]+", " ", text.strip().lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def _safe_client_error(exc: Exception) -> str:
    """Không để lộ thông tin nội bộ (host/DB/stack) trong error_message trả về client."""
    if isinstance(exc, httpx.TimeoutException):
        return "AI Server phản hồi quá thời gian chờ. Vui lòng thử lại sau."
    if isinstance(exc, httpx.HTTPError):
        return "Không thể kết nối tới AI Server. Vui lòng thử lại sau."
    return "Đã xảy ra lỗi khi phân tích video. Vui lòng thử lại sau."


def recover_stale_processing_runs(db: Session, stale_minutes: int = 10) -> int:
    """Đánh dấu FAILED các bản ghi kẹt PROCESSING quá hạn (ví dụ khi backend restart giữa chừng)."""
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=stale_minutes)
    stale_runs = db.scalars(
        select(AnalysisRun).where(
            AnalysisRun.status == "PROCESSING",
            or_(
                AnalysisRun.started_at < cutoff,
                (AnalysisRun.started_at.is_(None) & (AnalysisRun.created_at < cutoff)),
            ),
        )
    ).all()
    if not stale_runs:
        return 0
    now = datetime.now(timezone.utc)
    for run in stale_runs:
        run.status = "FAILED"
        run.error_message = "Tác vụ phân tích bị gián đoạn khi máy chủ khởi động lại. Vui lòng gửi lại link."
        run.completed_at = now
    db.commit()
    return len(stale_runs)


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
    Strict Priority Blocking Pop (BLPOP):
    Redis kiểm tra queue:high_priority trước rồi tới queue:low_priority và phản hồi tức thì (0ms) khi có task.
    """
    global _redis_client
    redis_client = get_redis_client()
    if redis_client:
        try:
            res = await redis_client.blpop([QUEUE_HIGH, QUEUE_LOW], timeout=2)
            if res:
                q_name, item = res
                return item, (1 if q_name == QUEUE_HIGH else 2)
        except Exception as e:
            logger.warning(f"Redis blpop error: {e}. Resetting client & falling back to in-memory.")
            await close_redis_client()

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


async def _call_ai_and_geocode(
    submitted_url: str,
    http_client: httpx.AsyncClient | None = None,
) -> tuple[bool, dict[str, Any] | None, tuple[float | None, float | None, str | None], str | None]:
    """
    Thực hiện toàn bộ lời gọi mạng bên ngoài (AI Server + ArcGIS) MÀ KHÔNG GIỮ DB SESSION:
    - AI Server dùng timeout riêng AI_REQUEST_TIMEOUT (360s).
    - ArcGIS dùng client riêng với timeout ngắn (8s) để tránh treo worker.
    Trả về: (ok, data_dict, (lat, lon, norm_addr), error_message).
    """
    should_close_ai = False
    ai_client = http_client
    if ai_client is None:
        ai_client = httpx.AsyncClient(timeout=float(settings.AI_REQUEST_TIMEOUT))
        should_close_ai = True

    try:
        logger.info("Gửi POST tới AI Server (%s) cho URL: %s", settings.AI_SERVER_EXTRACT_URL, submitted_url)
        ai_resp = await ai_client.post(settings.AI_SERVER_EXTRACT_URL, json={"url": submitted_url})
        logger.info("AI Server phản hồi HTTP %s", ai_resp.status_code)

        if ai_resp.status_code != 200:
            logger.warning("AI Server lỗi HTTP %s: %s", ai_resp.status_code, ai_resp.text[:300])
            return (
                False,
                None,
                (None, None, None),
                f"AI Server trả về lỗi HTTP {ai_resp.status_code}. Vui lòng thử lại sau.",
            )

        resp_json = ai_resp.json()
        status_val = str(resp_json.get("status") or "").upper()
        is_success = resp_json.get("success") is True or status_val == "SUCCESS"
        if not is_success:
            err_msg = (
                resp_json.get("error_message")
                or resp_json.get("message")
                or resp_json.get("error")
                or "AI Server không trích xuất được thông tin quán ăn từ video."
            )
            return False, None, (None, None, None), str(err_msg)[:300]

        data = resp_json.get("data")
        if not isinstance(data, dict):
            data = {}

        # Geocode bằng client riêng có timeout 8s (không dùng client 360s của AI)
        lat, lon, norm_addr = None, None, None
        restaurant_data = data.get("restaurant")
        if restaurant_data and isinstance(restaurant_data, dict) and restaurant_data.get("name"):
            rest_name = str(restaurant_data.get("name")).strip()
            rest_addr = str(restaurant_data.get("address") or "").strip()
            async with httpx.AsyncClient(timeout=8.0) as geo_client:
                lat, lon, norm_addr = await ArcGISGeocoder.geocode_address(rest_addr, client=geo_client)
                if (lat is None or lon is None) and rest_name:
                    combined_query = f"{rest_name}, {rest_addr}".strip(", ")
                    if combined_query and combined_query != rest_addr:
                        lat, lon, norm_addr = await ArcGISGeocoder.geocode_address(
                            combined_query, client=geo_client
                        )
                if (lat is None or lon is None) and rest_name and rest_addr:
                    lat, lon, norm_addr = await ArcGISGeocoder.geocode_address(rest_name, client=geo_client)

        return True, data, (lat, lon, norm_addr), None
    finally:
        if should_close_ai:
            await ai_client.aclose()


def _find_existing_place(db: Session, rest_name: str, rest_addr: str) -> Place | None:
    """Tìm Place đã tồn tại theo tên & địa chỉ chuẩn hóa (không phân biệt hoa thường, khoảng trắng, dấu phẩy)."""
    norm_name = _normalize_match_text(rest_name)
    norm_addr = _normalize_match_text(rest_addr)
    if not norm_name:
        return None

    candidates = db.scalars(
        select(Place).where(
            func.lower(func.trim(Place.name)) == rest_name.strip().lower(),
        )
    ).all()

    if not candidates:
        # Thử đối chiếu rộng hơn khi khác dấu phẩy/nhiều khoảng trắng
        all_like = db.scalars(
            select(Place).where(Place.name.ilike(f"%{rest_name.strip()[:40]}%")).limit(20)
        ).all()
        candidates = [p for p in all_like if _normalize_match_text(p.name) == norm_name]

    if not candidates:
        return None

    if not norm_addr:
        return candidates[0]

    for cand in candidates:
        c_addr = _normalize_match_text(cand.address)
        c_norm = _normalize_match_text(cand.normalized_address)
        if c_addr == norm_addr or c_norm == norm_addr or (c_addr and (norm_addr in c_addr or c_addr in norm_addr)):
            return cand
    return None


def _persist_analysis_result(
    db: Session,
    analysis_run_id: UUID,
    data: dict[str, Any],
    geo_tuple: tuple[float | None, float | None, str | None],
) -> tuple[AnalysisRun, Place | None]:
    analysis = db.get(AnalysisRun, analysis_run_id)
    if not analysis:
        raise ValueError(f"AnalysisRun {analysis_run_id} not found")

    lat, lon, norm_addr = geo_tuple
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
        rest_name = str(restaurant_data.get("name")).strip()
        rest_addr = str(restaurant_data.get("address") or "").strip()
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

        if video and (not video.title or video.title.strip() == "Video review ẩm thực"):
            video.title = rest_name

        logger.info(
            "Trích xuất thành công: quán='%s', địa chỉ='%s', lat=%s, lon=%s, conf=%s",
            rest_name,
            rest_addr,
            lat,
            lon,
            confidence_status,
        )

        existing_place = _find_existing_place(db, rest_name, rest_addr)

        if existing_place:
            result_place = existing_place
            if lat is not None and lon is not None and not result_place.location:
                result_place.latitude = lat
                result_place.longitude = lon
                result_place.normalized_address = norm_addr
                result_place.location = WKTElement(f"POINT({lon} {lat})", srid=4326)
        else:
            loc_wkt = (
                WKTElement(f"POINT({lon} {lat})", srid=4326)
                if (lat is not None and lon is not None)
                else None
            )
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

    analysis = complete_analysis(
        db=db,
        analysis_run_id=analysis.id,
        result_place_id=result_place.id if result_place else None,
        keyframes_data=data.get("keyframes"),
        ocr_data=data.get("frames_ocr_details") or data.get("ocr_data"),
        execution_metrics=data.get("execution_metrics"),
    )
    return analysis, result_place


async def process_analysis_run_managed(
    analysis_run_id: UUID,
    http_client: httpx.AsyncClient | None = None,
) -> None:
    """
    Thực thi 1 AnalysisRun với vòng đời DB Session tách biệt:
    - Session 1: chuyển trạng thái PENDING -> PROCESSING rồi đóng session ngay.
    - Ngoài DB session: gọi AI Server + ArcGIS (không giữ kết nối DB nhàn rỗi suốt 360s).
    - Session 2: lưu kết quả / hoặc rollback + đánh dấu FAILED an toàn.
    """
    # Phase 1: Start analysis (short DB session)
    db1 = SessionLocal()
    try:
        analysis = start_analysis(db1, analysis_run_id)
        submitted_url = analysis.submitted_url
        trigger_source = analysis.trigger_source
        user_id = analysis.user_id
        video_id = analysis.video_id
    finally:
        db1.close()

    if trigger_source == "USER_SUBMIT" and user_id:
        await websocket_manager.broadcast_analysis_update(
            user_id=user_id,
            analysis_run_id=analysis_run_id,
            video_id=video_id,
            status="PROCESSING",
        )

    # Phase 2: External HTTP calls (AI Server + ArcGIS) with NO DB session held
    try:
        ok, data, geo_tuple, err_msg = await _call_ai_and_geocode(submitted_url, http_client=http_client)
        if not ok or data is None:
            final_err = err_msg or "AI Server không trích xuất được thông tin quán ăn."
            db_fail = SessionLocal()
            try:
                fail_analysis(db_fail, analysis_run_id, final_err)
            finally:
                db_fail.close()
            if trigger_source == "USER_SUBMIT" and user_id:
                await websocket_manager.broadcast_analysis_update(
                    user_id=user_id,
                    analysis_run_id=analysis_run_id,
                    video_id=video_id,
                    status="FAILED",
                    error_message=final_err,
                )
            return

        # Phase 3: Persist results (short DB session)
        db2 = SessionLocal()
        try:
            _, result_place = _persist_analysis_result(db2, analysis_run_id, data, geo_tuple)
            rest_dict = None
            if result_place:
                rest_dict = {
                    "id": str(result_place.id),
                    "name": result_place.name,
                    "address": result_place.normalized_address or result_place.address,
                    "latitude": result_place.latitude,
                    "longitude": result_place.longitude,
                }
        except Exception:
            db2.rollback()
            raise
        finally:
            db2.close()

        if trigger_source == "USER_SUBMIT" and user_id:
            await websocket_manager.broadcast_analysis_update(
                user_id=user_id,
                analysis_run_id=analysis_run_id,
                video_id=video_id,
                status="COMPLETED",
                restaurant=rest_dict,
                error_message=None,
            )

    except Exception as exc:
        logger.exception(f"Unexpected error analyzing run {analysis_run_id}: {exc}")
        safe_err = _safe_client_error(exc)
        db_err = SessionLocal()
        try:
            fail_analysis(db_err, analysis_run_id, safe_err)
        except Exception as fail_exc:
            db_err.rollback()
            logger.exception(f"Failed to mark run {analysis_run_id} as FAILED: {fail_exc}")
        finally:
            db_err.close()

        if trigger_source == "USER_SUBMIT" and user_id:
            await websocket_manager.broadcast_analysis_update(
                user_id=user_id,
                analysis_run_id=analysis_run_id,
                video_id=video_id,
                status="FAILED",
                error_message=safe_err,
            )


async def process_analysis_run(
    db: Session,
    analysis_run_id: UUID,
    http_client: httpx.AsyncClient | None = None,
) -> AnalysisRun:
    """Giữ tương thích ngược cho caller/test truyền sẵn Session `db`."""
    analysis = start_analysis(db, analysis_run_id)
    try:
        ok, data, geo_tuple, err_msg = await _call_ai_and_geocode(
            analysis.submitted_url, http_client=http_client
        )
        if not ok or data is None:
            return fail_analysis(
                db,
                analysis.id,
                err_msg or "AI Server không trích xuất được thông tin quán ăn.",
            )
        analysis, _ = _persist_analysis_result(db, analysis.id, data, geo_tuple)
        return analysis
    except Exception as exc:
        logger.exception(f"Unexpected error analyzing run {analysis_run_id}: {exc}")
        db.rollback()
        return fail_analysis(db, analysis.id, _safe_client_error(exc))
