import asyncio
import logging
import math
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
from app.services.vpr_service import VprService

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


_INVALID_PLACE_NAMES = {
    "",
    "unknown",
    "n/a",
    "na",
    "none",
    "null",
    "không rõ",
    "khong ro",
    "chưa rõ",
    "chua ro",
    "không xác định",
    "khong xac dinh",
    "-",
}


def _is_valid_place_name(raw_name: Any) -> bool:
    cleaned = str(raw_name or "").strip().lower()
    return cleaned not in _INVALID_PLACE_NAMES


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


_KNOWN_VN_CITIES: list[tuple[str, tuple[str, ...]]] = [
    ("Đà Nẵng", ("đà nẵng", "da nang", "tp đn", "tp. đn", "tp.đn", "tp.dn")),
    ("Hà Nội", ("hà nội", "ha noi", "tp hn", "tp. hn", "tp.hn")),
    ("Hồ Chí Minh", ("hồ chí minh", "ho chi minh", "tphcm", "tp.hcm", "tp hcm", "tp. hcm", "sài gòn", "sai gon")),
    ("Huế", ("thừa thiên huế", "thua thien hue", "tp huế", "tp. huế", "huế")),
    ("Hội An", ("hội an", "hoi an")),
    ("Cần Thơ", ("cần thơ", "can tho")),
    ("Hải Phòng", ("hải phòng", "hai phong")),
    ("Nha Trang", ("nha trang", "khánh hòa", "khanh hoa")),
    ("Đà Lạt", ("đà lạt", "da lat")),
    ("Quy Nhơn", ("quy nhơn", "quy nhon")),
    ("Vũng Tàu", ("vũng tàu", "vung tau")),
    ("Biên Hòa", ("biên hòa", "bien hoa")),
    ("Phan Thiết", ("phan thiết", "phan thiet")),
    ("Hạ Long", ("hạ long", "ha long")),
    ("Vinh", ("tp vinh", "tp. vinh", "nghệ an", "nghe an")),
]

_TIMESTAMP_ADDR_RE = re.compile(r"^\s*\d{1,2}:\d{2}\s*[-–:]")


def _detect_city_in_text(text: str | None) -> str | None:
    if not text:
        return None
    low = text.lower()
    for canonical, aliases in _KNOWN_VN_CITIES:
        for alias in aliases:
            if re.search(rf"(?<!\w){re.escape(alias)}(?!\w)", low):
                return canonical
    # Viết tắt ngắn ở cuối địa chỉ như ", ĐN" hoặc ", HN" hoặc ", HCM"
    if re.search(r"[,\s]đn\s*$", low):
        return "Đà Nẵng"
    if re.search(r"[,\s]hn\s*$", low):
        return "Hà Nội"
    if re.search(r"[,\s]hcm\s*$", low):
        return "Hồ Chí Minh"
    return None


def _is_garbage_address(raw_addr: str) -> bool:
    return bool(_TIMESTAMP_ADDR_RE.match(raw_addr or ""))


def _infer_dominant_city(
    m1_restaurants: list[tuple[dict[str, Any], bool]],
    m1_geos: list[tuple[float | None, float | None, str | None]],
) -> str | None:
    """Suy luận thành phố chủ đạo cho video Foodtour dựa trên raw_addr + kết quả Pass 1."""
    votes: dict[str, int] = {}
    for (r_dict, _), (lat, lon, norm_addr) in zip(m1_restaurants, m1_geos):
        raw_addr = str(r_dict.get("address") or "").strip()
        raw_city = _detect_city_in_text(raw_addr)
        if raw_city:
            votes[raw_city] = votes.get(raw_city, 0) + 3
        if lat is not None and lon is not None and norm_addr and not _is_garbage_address(raw_addr):
            norm_city = _detect_city_in_text(norm_addr)
            if norm_city:
                # Ưu tiên kết quả khớp được số nhà ở đầu norm_addr (vd "115 Đường Lý Tử Tấn, ...")
                weight = 2 if re.match(r"^\d+[a-zA-Z0-9\/\-]*\s+", norm_addr.strip()) else 1
                votes[norm_city] = votes.get(norm_city, 0) + weight

    if not votes:
        return None
    ranked = sorted(votes.items(), key=lambda kv: kv[1], reverse=True)
    top_city, top_votes = ranked[0]
    if len(ranked) > 1 and ranked[1][1] == top_votes:
        return None  # Hòa điểm -> không ép city sai
    return top_city if top_votes >= 2 else None


async def _geocode_name_and_address(
    rest_name: str,
    rest_addr: str,
) -> tuple[float | None, float | None, str | None]:
    """Geocode địa chỉ bằng client ArcGIS riêng timeout 8s (không dùng chung timeout 360s của AI)."""
    if not rest_name and not rest_addr:
        return None, None, None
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
        return lat, lon, norm_addr


def _is_certain_flag(item: dict[str, Any], default_certain: bool = True) -> bool:
    if "certain" not in item:
        return default_certain
    val = item.get("certain")
    if isinstance(val, bool):
        return val
    return str(val).strip().lower() not in ("false", "0", "no", "none", "")


def _extract_m1_restaurants(data: dict[str, Any]) -> list[tuple[dict[str, Any], bool]]:
    """Trích xuất toàn bộ danh sách quán hợp lệ từ JSON mà AI Module 1 trả về.
    Trả về danh sách [(restaurant_dict, is_certain), ...], ưu tiên PRIMARY_REVIEW_TARGET lên đầu,
    lọc bỏ tên rác (UNKNOWN/N/A/...) và khử trùng theo (tên, địa chỉ) chuẩn hóa.
    """
    if not isinstance(data, dict):
        return []

    def _to_normalized_dict(item: Any, default_certain: bool = True) -> tuple[dict[str, Any] | None, bool]:
        if not isinstance(item, dict):
            return None, False
        raw_name = item.get("name") or item.get("place_name") or item.get("restaurant_name")
        if not _is_valid_place_name(raw_name):
            return None, False
        normalized = dict(item)
        normalized["name"] = str(raw_name).strip()
        normalized["address"] = str(item.get("address") or item.get("full_address") or "").strip()
        return normalized, _is_certain_flag(item, default_certain=default_certain)

    results: list[tuple[dict[str, Any], bool]] = []
    seen_keys: set[tuple[str, str]] = set()

    def _append_unique(entry: tuple[dict[str, Any] | None, bool]) -> None:
        found, cert = entry
        if not found:
            return
        dedupe_key = (
            _normalize_match_text(found.get("name")),
            _normalize_match_text(found.get("address")),
        )
        if dedupe_key in seen_keys:
            return
        seen_keys.add(dedupe_key)
        results.append((found, cert))

    # 1. Format danh sách chắc chắn: primary_targets, places, results...
    for list_key in ("primary_targets", "places", "results", "predictions", "candidates", "extracted_places"):
        items = data.get(list_key)
        if isinstance(items, list) and items:
            # Ưu tiên PRIMARY_REVIEW_TARGET lên đầu danh sách
            for item in items:
                if isinstance(item, dict) and str(item.get("role_prediction") or "").upper() == "PRIMARY_REVIEW_TARGET":
                    _append_unique(_to_normalized_dict(item, default_certain=True))
            for item in items:
                _append_unique(_to_normalized_dict(item, default_certain=True))
            if results:
                return results

    # 2. Format chuẩn 1 quán: data.restaurant
    _append_unique(_to_normalized_dict(data.get("restaurant"), default_certain=True))
    if results:
        return results

    # 3. Format không chắc chắn: uncertain_targets -> chỉ fallback sang M2 (VPR) nếu len == 1
    uncertain_items = data.get("uncertain_targets")
    if isinstance(uncertain_items, list) and uncertain_items:
        for item in uncertain_items:
            _append_unique(_to_normalized_dict(item, default_certain=False))
        if results:
            return results

    # 4. Format phẳng ở cấp data: data.place_name / data.restaurant_name / data.name
    _append_unique(_to_normalized_dict(data, default_certain=True))
    return results


def _extract_m1_restaurant(data: dict[str, Any]) -> tuple[dict[str, Any] | None, bool]:
    """Giữ tương thích ngược: trả về quán đầu tiên từ _extract_m1_restaurants."""
    items = _extract_m1_restaurants(data)
    if items:
        return items[0]
    return None, False


async def _call_module1(
    submitted_url: str,
    http_client: httpx.AsyncClient | None = None,
) -> tuple[bool, dict[str, Any] | None, str | None]:
    should_close_ai = False
    ai_client = http_client
    if ai_client is None:
        ai_client = httpx.AsyncClient(timeout=float(settings.AI_REQUEST_TIMEOUT))
        should_close_ai = True

    try:
        logger.info("Gửi POST tới AI Module 1 (%s) cho URL: %s", settings.AI_SERVER_EXTRACT_URL, submitted_url)
        ai_resp = await ai_client.post(settings.AI_SERVER_EXTRACT_URL, json={"url": submitted_url})
        logger.info("AI Module 1 phản hồi HTTP %s", ai_resp.status_code)

        if ai_resp.status_code != 200:
            logger.warning("AI Module 1 lỗi HTTP %s: %s", ai_resp.status_code, ai_resp.text[:300])
            return (
                False,
                None,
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
            return False, None, str(err_msg)[:300]

        data = resp_json.get("data")
        if isinstance(data, list):
            data = {"results": data}
        elif not isinstance(data, dict):
            data = dict(resp_json) if isinstance(resp_json, dict) else {}
        else:
            # Nếu kết quả quán nằm ở top-level ngoài data, ghép thêm vào để _extract_m1_restaurant đọc được
            for top_key in (
                "restaurant",
                "primary_targets",
                "uncertain_targets",
                "extracted_places",
                "places",
                "results",
                "predictions",
                "candidates",
            ):
                if top_key in resp_json and top_key not in data:
                    data[top_key] = resp_json[top_key]
        return True, data, None
    except Exception as exc:
        logger.warning("AI Module 1 gặp ngoại lệ: %s", exc)
        return False, None, _safe_client_error(exc)
    finally:
        if should_close_ai:
            await ai_client.aclose()


async def _call_ai_and_geocode(
    submitted_url: str,
    http_client: httpx.AsyncClient | None = None,
    platform_video_id: str | None = None,
) -> tuple[
    bool,
    dict[str, Any] | None,
    tuple[float | None, float | None, str | None],
    dict[str, Any] | None,
    tuple[float | None, float | None, str | None],
    str | None,
]:
    """
    Chạy song song AI Module 1 (OCR/STT) và AI Module 2 (Open-Set VPR) MÀ KHÔNG GIỮ DB SESSION:
    - Nếu VPR chưa cấu hình hoặc lỗi/timeout -> graceful degradation, chỉ dùng kết quả Module 1.
    - Nếu Module 1 không tìm ra chữ/lỗi nhưng VPR trả về MATCHED -> vẫn thành công bằng kết quả VPR.
    - Geocode chạy bằng client ArcGIS riêng timeout 8s ngoài DB session.
    """
    if VprService.is_configured():
        m1_res, vpr_res = await asyncio.gather(
            _call_module1(submitted_url, http_client=http_client),
            VprService.query_by_url(submitted_url, top_m=15, video_id=platform_video_id),
            return_exceptions=True,
        )
        if isinstance(m1_res, Exception):
            m1_ok, m1_data, m1_err = False, None, _safe_client_error(m1_res)
        else:
            m1_ok, m1_data, m1_err = m1_res
        vpr_data: dict[str, Any] | None = None if isinstance(vpr_res, Exception) else vpr_res
    else:
        m1_ok, m1_data, m1_err = await _call_module1(submitted_url, http_client=http_client)
        vpr_data = None

    vpr_matched = bool(vpr_data and vpr_data.get("decision") == "MATCHED")

    # Nếu Module 1 lỗi hoàn toàn VÀ Module 2 không MATCHED -> trả lỗi
    if not m1_ok and not vpr_matched:
        return False, None, (None, None, None), vpr_data, (None, None, None), m1_err

    data: dict[str, Any] = m1_data if isinstance(m1_data, dict) else {}

    # Ma trận 3 quy tắc phối hợp M1 (Hậu) <-> M2 (Lợi):
    # 1. M1 trả >= 2 quán (Foodtour): Chặn hoàn toàn fallback sang M2, geocode song song tất cả quán bằng Semaphore(5).
    # 2. M1 trả 0 quán HOẶC 1 quán nhưng certain=False: Cho phép fallback sang M2 nếu M2 MATCHED.
    # 3. M1 trả đúng 1 quán chắc chắn (certain=True): Ưu tiên M1 (+ /enroll nếu M2 NEW_PLACE).
    m1_restaurants = _extract_m1_restaurants(data)
    is_foodtour = len(m1_restaurants) >= 2
    m1_certain = m1_restaurants[0][1] if len(m1_restaurants) == 1 else False
    use_m1_restaurants = is_foodtour or (
        len(m1_restaurants) == 1 and (m1_certain or not vpr_matched)
    )

    m1_geo: tuple[float | None, float | None, str | None] = (None, None, None)
    m1_geos: list[tuple[float | None, float | None, str | None]] = []
    if use_m1_restaurants and m1_restaurants:
        if len(m1_restaurants) == 1:
            rest_dict, _ = m1_restaurants[0]
            m1_geo = await _geocode_name_and_address(
                str(rest_dict.get("name") or "").strip(),
                str(rest_dict.get("address") or "").strip(),
            )
            m1_geos = [m1_geo]
        else:
            # Foodtour: geocode toàn bộ danh sách với Semaphore(5) để không bị ArcGIS chặn rate-limit
            sem = asyncio.Semaphore(5)

            async def _geo_limited(r_name: str, r_addr: str) -> tuple[float | None, float | None, str | None]:
                async with sem:
                    return await _geocode_name_and_address(r_name, r_addr)

            geo_results = await asyncio.gather(
                *[
                    _geo_limited(
                        str(r_dict.get("name") or "").strip(),
                        str(r_dict.get("address") or "").strip(),
                    )
                    for r_dict, _ in m1_restaurants
                ],
                return_exceptions=True,
            )
            m1_geos = [
                (None, None, None) if isinstance(gres, Exception) else gres
                for gres in geo_results
            ]

            # Pass 2 (2-Pass City Context): Suy luận thành phố chủ đạo cho Foodtour
            # rồi geocode lại các quán thiếu tọa độ hoặc bị bay sang tỉnh/thành khác
            dominant_city = _infer_dominant_city(m1_restaurants, m1_geos)
            if dominant_city:
                regeo_indices: list[int] = []
                for idx, (r_dict, _) in enumerate(m1_restaurants):
                    raw_addr = str(r_dict.get("address") or "").strip()
                    _, _, norm_addr = m1_geos[idx]
                    detected = _detect_city_in_text(norm_addr)
                    if norm_addr is None or detected != dominant_city or _is_garbage_address(raw_addr):
                        regeo_indices.append(idx)

                if regeo_indices:
                    logger.info(
                        "Foodtour City Context='%s': kiểm tra/geocode lại %d/%d quán",
                        dominant_city,
                        len(regeo_indices),
                        len(m1_restaurants),
                    )

                    async def _regeo_with_city(idx: int) -> tuple[int, tuple[float | None, float | None, str | None]]:
                        r_dict, _ = m1_restaurants[idx]
                        r_name = str(r_dict.get("name") or "").strip()
                        r_addr = str(r_dict.get("address") or "").strip()
                        if _is_garbage_address(r_addr):
                            # Địa chỉ dạng mốc thời gian rác (vd "16:00 - Bánh bèo nậm lọc") -> không geocode bừa ra tỉnh khác
                            return idx, (None, None, None)
                        async with sem:
                            city_addr = f"{r_addr}, {dominant_city}" if r_addr else ""
                            # Thử rút gọn khoảng số nhà (vd "53-55 Nguyễn Văn Linh" -> "53 Nguyễn Văn Linh") nếu cần
                            candidates_to_try = []
                            if city_addr:
                                candidates_to_try.append(city_addr)
                                single_num = re.sub(r"^(\d+)\s*-\s*\d+\s+", r"\1 ", r_addr)
                                if single_num != r_addr:
                                    candidates_to_try.append(f"{single_num}, {dominant_city}")
                            if r_name and r_addr:
                                candidates_to_try.append(f"{r_name}, {r_addr}, {dominant_city}")
                            elif r_name:
                                candidates_to_try.append(f"{r_name}, {dominant_city}")

                            async with httpx.AsyncClient(timeout=8.0) as geo_client:
                                for q in candidates_to_try:
                                    lat, lon, norm = await ArcGISGeocoder.geocode_address(q, client=geo_client)
                                    if lat is not None and lon is not None and _detect_city_in_text(norm) == dominant_city:
                                        return idx, (lat, lon, norm)
                        return idx, (None, None, None)

                    regeo_results = await asyncio.gather(
                        *[_regeo_with_city(idx) for idx in regeo_indices],
                        return_exceptions=True,
                    )
                    for item in regeo_results:
                        if isinstance(item, Exception):
                            continue
                        r_idx, new_geo = item
                        m1_geos[r_idx] = new_geo

            m1_geo = m1_geos[0]
    elif m1_ok and not m1_restaurants:
        logger.warning(
            "AI Module 1 HTTP 200 nhưng không tìm thấy tên quán hợp lệ. data keys=%s",
            list(data.keys()),
        )

    # Lưu kèm mảng tọa độ vào data tạm trong RAM để _persist_analysis_result không cần đổi chữ ký
    if m1_geos:
        data = dict(data)
        data["_foodspot_m1_geos"] = m1_geos

    # Chỉ khi KHÔNG phải Foodtour và KHÔNG dùng kết quả M1 thì mới geocode kết quả VPR MATCHED
    vpr_geo: tuple[float | None, float | None, str | None] = (None, None, None)
    if not use_m1_restaurants and vpr_matched and vpr_data:
        pred_group_id = vpr_data.get("predicted_group_id")
        if not VprService.try_parse_uuid(pred_group_id):
            vpr_name = str(vpr_data.get("predicted_venue_name") or "").strip()
            vpr_addr = str(vpr_data.get("predicted_address") or "").strip()
            if vpr_name or vpr_addr:
                vpr_geo = await _geocode_name_and_address(vpr_name, vpr_addr)

    return True, data, m1_geo, vpr_data, vpr_geo, None


def _haversine_meters(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Khoảng cách đường chim bay (mét) giữa 2 tọa độ WGS84."""
    r = 6_371_000.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def _extract_primary_house_number(addr: str | None) -> str | None:
    """Tách số nhà / số kiệt chính từ địa chỉ (vd: 'K280/23 Hoàng Diệu' -> '280', 'Kiệt 280 Đường Hoàng Diệu' -> '280')."""
    if not addr:
        return None
    text = addr.strip().lower()
    # Bỏ qua chuỗi dạng giờ mở cửa kiểu '16:00 - ...'
    if re.match(r"^\d{1,2}:\d{2}\b", text):
        return None
    for seg in re.split(r"[,;]+", text):
        seg = seg.strip()
        if not seg:
            continue
        m = re.match(r"^(?:số|so|kiệt|kiet|ngõ|ngo|hẻm|hem|k\.?)\s*(\d{1,5})(?:[/\\-]\d+)*\b", seg)
        if m:
            return m.group(1)
        m2 = re.match(r"^(\d{1,5})(?:[a-zA-Z]?)(?:[/\\-]\d+)*\s+\D", seg)
        if m2:
            # Tránh nhầm mã bưu chính 5-6 chữ số đứng một mình
            num = m2.group(1)
            if len(num) <= 4:
                return num
    return None


def _extract_street_names(addr: str | None) -> set[str]:
    """Tách tên đường chuẩn hóa từ các đoạn địa chỉ (phục vụ so khớp khi 1 bên thiếu số nhà)."""
    if not addr:
        return set()
    streets: set[str] = set()
    ignore = {
        "đà nẵng", "da nang", "hà nội", "ha noi", "hồ chí minh", "ho chi minh",
        "tp hcm", "tp đà nẵng", "tp hà nội", "việt nam", "viet nam", "vnm",
        "hải châu", "bình hiên", "ba đình", "hoàn kiếm", "thanh khê", "sơn trà",
        "cẩm lệ", "ngũ hành sơn", "quận 1", "quận 3", "quận 7", "bình thạnh",
    }
    for seg in re.split(r"[,;]+", addr.lower()):
        s = seg.strip()
        if not s:
            continue
        # Chỉ ưu tiên đoạn có tiền tố đường/phố hoặc đã bỏ số nhà/kiệt
        has_street_prefix = bool(re.search(r"\b(?:đường|duong|phố|pho)\b", s))
        s = re.sub(r"^(?:số|so|kiệt|kiet|ngõ|ngo|hẻm|hem|k\.?)\s*\d{1,5}(?:[/\\-]\d+)*\s*", "", s)
        s = re.sub(r"^\d{1,5}[a-zA-Z]?(?:[/\\-]\d+)*\s+", "", s)
        s = re.sub(r"\b(?:đường|duong|phố|pho|p\.?|phường|phuong|q\.?|quận|quan)\b", " ", s)
        s = re.sub(r"\s+", " ", s).strip()
        if has_street_prefix and len(s) >= 4 and s not in ignore:
            streets.add(s)
        elif not has_street_prefix and len(s) >= 5 and s not in ignore and not s.isdigit():
            # Vẫn thêm đoạn tên đường không có tiền tố 'Đường' (vd: 'K280/23 Hoàng Diệu')
            if not re.match(r"^(?:tp|tx|tt)\b", s):
                streets.add(s)
    return streets


def _find_existing_place(
    db: Session,
    rest_name: str,
    rest_addr: str,
    *,
    lat: float | None = None,
    lon: float | None = None,
    norm_addr: str | None = None,
) -> Place | None:
    """Tìm Place đã tồn tại theo tên chuẩn hóa + so khớp 3 tầng:
    1) Địa chỉ / địa chỉ chuẩn hóa trùng hoặc chứa nhau.
    2) Cả hai đều có số nhà: cùng số nhà + <= 200m thì gộp; khác số nhà KHÔNG gộp (bảo vệ chi nhánh 2).
    3) Một bên thiếu số nhà (địa chỉ mơ hồ): chỉ gộp khi cùng tên đường + khoảng cách <= 150m.
    """
    norm_name = _normalize_match_text(rest_name)
    in_addr_norm = _normalize_match_text(rest_addr)
    in_geo_norm = _normalize_match_text(norm_addr)
    if not norm_name:
        return None

    candidates = db.scalars(
        select(Place).where(
            func.lower(func.trim(Place.name)) == rest_name.strip().lower(),
        )
    ).all()

    if not candidates:
        all_like = db.scalars(
            select(Place).where(Place.name.ilike(f"%{rest_name.strip()[:40]}%")).limit(20)
        ).all()
        candidates = [p for p in all_like if _normalize_match_text(p.name) == norm_name]

    if not candidates:
        return None

    if not in_addr_norm and not in_geo_norm:
        return candidates[0]

    # Tầng 1: Trùng hoặc chứa chuỗi địa chỉ (nhanh, chính xác cao)
    for cand in candidates:
        c_addr = _normalize_match_text(cand.address)
        c_norm = _normalize_match_text(cand.normalized_address)
        for incoming in (in_addr_norm, in_geo_norm):
            if not incoming:
                continue
            if c_addr == incoming or c_norm == incoming:
                return cand
            if c_addr and (incoming in c_addr or c_addr in incoming):
                return cand
            if c_norm and (incoming in c_norm or c_norm in incoming):
                return cand

    # Tầng 2 & 3: So số nhà / tên đường + khoảng cách GPS Haversine
    in_best_addr = norm_addr or rest_addr
    in_house = _extract_primary_house_number(norm_addr) or _extract_primary_house_number(rest_addr)
    in_streets = _extract_street_names(norm_addr) | _extract_street_names(rest_addr)

    for cand in candidates:
        c_house = _extract_primary_house_number(cand.normalized_address) or _extract_primary_house_number(cand.address)
        has_coords = (
            lat is not None
            and lon is not None
            and cand.latitude is not None
            and cand.longitude is not None
        )
        dist_m = _haversine_meters(lat, lon, cand.latitude, cand.longitude) if has_coords else None

        if in_house and c_house:
            # Cả 2 đều có số nhà: khác số nhà thì tuyệt đối KHÔNG gộp (chi nhánh 2 gần nhau)
            if in_house != c_house:
                continue
            if dist_m is None or dist_m <= 200.0:
                return cand
            continue

        # 1 bên thiếu số nhà (địa chỉ mơ hồ): cần cùng tên đường + <= 150m
        if not has_coords or dist_m is None or dist_m > 150.0:
            continue
        c_streets = _extract_street_names(cand.normalized_address) | _extract_street_names(cand.address)
        if in_streets and c_streets and (in_streets & c_streets):
            return cand
        # Fallback nhẹ khi tên đường nằm nguyên dạng trong chuỗi địa chỉ kia (vd khác tiền tố)
        if in_best_addr and cand.normalized_address:
            for st in in_streets:
                if len(st) >= 5 and st in (cand.normalized_address or "").lower():
                    return cand

    return None


def _persist_analysis_result(
    db: Session,
    analysis_run_id: UUID,
    data: dict[str, Any],
    geo_tuple: tuple[float | None, float | None, str | None],
    vpr_data: dict[str, Any] | None = None,
    vpr_geo_tuple: tuple[float | None, float | None, str | None] = (None, None, None),
) -> tuple[AnalysisRun, Place | None, dict[str, Any] | None]:
    """
    Hợp nhất kết quả Module 1 + Module 2 theo đúng ma trận quyết định 4 trường hợp:
    1. M1 ra quán + M2 NEW_PLACE -> lưu Place & trả về `enroll_payload` để gọi ngầm POST /api/v1/enroll.
    2. M1 ra quán + M2 MATCHED   -> lưu Place & ghi nhận thêm nguồn "VPR" (không cần enroll).
    3. M1 rỗng    + M2 MATCHED   -> tra/tạo Place từ `predicted_group_id` + lưu VideoPlaceMatch (nguồn "VPR").
    4. M1 rỗng    + M2 NEW_PLACE -> hoàn tất không có Place, lưu metadata gợi ý `similar_videos` vào execution_metrics.
    """
    analysis = db.get(AnalysisRun, analysis_run_id)
    if not analysis:
        raise ValueError(f"AnalysisRun {analysis_run_id} not found")

    lat, lon, norm_addr = geo_tuple
    vpr_decision = vpr_data.get("decision") if isinstance(vpr_data, dict) else None
    enroll_payload: dict[str, Any] | None = None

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

    result_place: Place | None = None
    m1_restaurants = _extract_m1_restaurants(data)
    is_foodtour = len(m1_restaurants) >= 2
    m1_certain = m1_restaurants[0][1] if len(m1_restaurants) == 1 else False
    # 3 quy tắc phối hợp M1 <-> M2:
    # - Foodtour (>= 2 quán M1): luôn dùng toàn bộ quán M1, chặn fallback M2 & không gọi /enroll.
    # - 1 quán M1 certain=False + M2 MATCHED: nhường cho M2.
    # - 1 quán M1 certain=True + M2 NEW_PLACE: lưu quán & gọi /enroll ngầm.
    has_m1_restaurants = is_foodtour or (
        len(m1_restaurants) == 1 and (m1_certain or vpr_decision != "MATCHED")
    )

    if has_m1_restaurants and m1_restaurants:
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
        m1_geos_raw = data.get("_foodspot_m1_geos")
        saved_places: list[Place] = []
        first_with_coords: Place | None = None

        for idx, (restaurant_data, _) in enumerate(m1_restaurants):
            rest_name = str(restaurant_data.get("name")).strip()
            rest_addr = str(restaurant_data.get("address") or "").strip()
            if isinstance(m1_geos_raw, list) and idx < len(m1_geos_raw):
                r_lat, r_lon, r_norm_addr = m1_geos_raw[idx]
            else:
                r_lat, r_lon, r_norm_addr = geo_tuple if idx == 0 else (None, None, None)

            raw_conf = str(restaurant_data.get("confidence_status") or "MEDIUM").strip().upper()
            confidence_status = conf_map.get(raw_conf, "MEDIUM")
            evidence_sources = list(restaurant_data.get("evidence_sources") or [])
            if not is_foodtour and vpr_decision == "MATCHED" and "VPR" not in evidence_sources:
                evidence_sources.append("VPR")
            evidence = restaurant_data.get("evidence")

            existing_place = _find_existing_place(
                db,
                rest_name,
                rest_addr,
                lat=r_lat,
                lon=r_lon,
                norm_addr=r_norm_addr,
            )
            if existing_place:
                cur_place = existing_place
                if r_lat is not None and r_lon is not None and not cur_place.location:
                    cur_place.latitude = r_lat
                    cur_place.longitude = r_lon
                    cur_place.normalized_address = r_norm_addr
                    cur_place.location = WKTElement(f"POINT({r_lon} {r_lat})", srid=4326)
            else:
                loc_wkt = (
                    WKTElement(f"POINT({r_lon} {r_lat})", srid=4326)
                    if (r_lat is not None and r_lon is not None)
                    else None
                )
                cur_place = Place(
                    name=rest_name,
                    address=rest_addr,
                    normalized_address=r_norm_addr,
                    location=loc_wkt,
                    latitude=r_lat,
                    longitude=r_lon,
                    category=restaurant_data.get("category") or "Quán ăn",
                )
                db.add(cur_place)
                db.flush()

            saved_places.append(cur_place)
            if first_with_coords is None and cur_place.latitude is not None and cur_place.longitude is not None:
                first_with_coords = cur_place

            if video and cur_place:
                match_existing = db.scalar(
                    select(VideoPlaceMatch).where(
                        VideoPlaceMatch.video_id == video.id,
                        VideoPlaceMatch.place_id == cur_place.id,
                    )
                )
                if not match_existing:
                    db.add(
                        VideoPlaceMatch(
                            video_id=video.id,
                            place_id=cur_place.id,
                            confidence_status=confidence_status,
                            evidence_sources=evidence_sources,
                            evidence=evidence,
                        )
                    )
                else:
                    match_existing.confidence_status = confidence_status
                    if evidence_sources:
                        match_existing.evidence_sources = evidence_sources
                    if evidence:
                        match_existing.evidence = evidence

        # Ưu tiên quán đầu tiên có tọa độ làm result_place đại diện cho lịch sử & luồng cũ
        result_place = first_with_coords or (saved_places[0] if saved_places else None)

        if video and result_place and (not video.title or video.title.strip() == "Video review ẩm thực"):
            video.title = (
                f"Foodtour {len(saved_places)} quán ({result_place.name}...)"
                if is_foodtour
                else result_place.name
            )

        logger.info(
            "Trích xuất Module 1 thành công (%d quán, foodtour=%s): đại diện='%s', vpr=%s",
            len(saved_places),
            is_foodtour,
            result_place.name if result_place else None,
            vpr_decision,
        )

        # Trường hợp 3: CHỈ khi M1 trả đúng 1 quán chắc chắn (certain=True) + M2 trả NEW_PLACE -> nạp ngầm /enroll
        if not is_foodtour and m1_certain and vpr_decision == "NEW_PLACE" and result_place is not None:
            enroll_payload = {
                "url": (video.video_url if video and video.video_url else analysis.submitted_url),
                "group_id": str(result_place.id),
                "video_id": video.platform_video_id if video else None,
                "venue_name": result_place.name,
                "address": result_place.normalized_address or result_place.address or "",
            }

    elif vpr_decision == "MATCHED" and isinstance(vpr_data, dict):
        # Trường hợp 3 của ma trận: Module 1 không ra chữ nhưng Module 2 (VPR) nhận diện thành công
        pred_group_id = vpr_data.get("predicted_group_id")
        vpr_name = str(vpr_data.get("predicted_venue_name") or "").strip()
        vpr_addr = str(vpr_data.get("predicted_address") or "").strip()
        vpr_prob = float(vpr_data.get("probability") or 0.0)
        vpr_lat, vpr_lon, vpr_norm_addr = vpr_geo_tuple

        parsed_uuid = VprService.try_parse_uuid(pred_group_id)
        if parsed_uuid:
            found_by_id = db.get(Place, parsed_uuid)
            if found_by_id and found_by_id.is_active:
                result_place = found_by_id

        if result_place is None and vpr_name:
            result_place = _find_existing_place(
                db,
                vpr_name,
                vpr_addr,
                lat=vpr_lat,
                lon=vpr_lon,
                norm_addr=vpr_norm_addr,
            )

        if result_place is None and vpr_name:
            loc_wkt = (
                WKTElement(f"POINT({vpr_lon} {vpr_lat})", srid=4326)
                if (vpr_lat is not None and vpr_lon is not None)
                else None
            )
            result_place = Place(
                name=vpr_name,
                address=vpr_addr,
                normalized_address=vpr_norm_addr or vpr_addr or None,
                location=loc_wkt,
                latitude=vpr_lat,
                longitude=vpr_lon,
                category="Quán ăn",
                source="vpr_seed",
            )
            db.add(result_place)
            db.flush()

        if result_place is not None:
            if video and (not video.title or video.title.strip() == "Video review ẩm thực"):
                video.title = result_place.name

            conf_status = "HIGH" if vpr_prob >= 0.8 else ("MEDIUM" if vpr_prob >= 0.6 else "LOW")
            logger.info(
                "Nhận diện thành công qua AI Module 2 (VPR): quán='%s', group_id='%s', prob=%.3f",
                result_place.name,
                pred_group_id,
                vpr_prob,
            )
            if video:
                match_existing = db.scalar(
                    select(VideoPlaceMatch).where(
                        VideoPlaceMatch.video_id == video.id,
                        VideoPlaceMatch.place_id == result_place.id,
                    )
                )
                vpr_evidence = {
                    "vpr_group_id": pred_group_id,
                    "vpr_probability": vpr_prob,
                    "vpr_best_video_id": vpr_data.get("best_video_id"),
                }
                if not match_existing:
                    db.add(
                        VideoPlaceMatch(
                            video_id=video.id,
                            place_id=result_place.id,
                            confidence_status=conf_status,
                            evidence_sources=["VPR"],
                            evidence=vpr_evidence,
                        )
                    )
                else:
                    match_existing.confidence_status = conf_status
                    cur_sources = list(match_existing.evidence_sources or [])
                    if "VPR" not in cur_sources:
                        cur_sources.append("VPR")
                    match_existing.evidence_sources = cur_sources

    exec_metrics = data.get("execution_metrics")
    if isinstance(vpr_data, dict):
        metrics_dict = dict(exec_metrics) if isinstance(exec_metrics, dict) else {}
        metrics_dict["vpr"] = {
            "decision": vpr_decision,
            "probability": vpr_data.get("probability"),
            "threshold": vpr_data.get("threshold"),
            "latency_ms": vpr_data.get("latency_ms"),
            "enrolled": vpr_data.get("enrolled"),
            "similar_count": len(vpr_data.get("similar_videos") or []),
        }
        exec_metrics = metrics_dict

    analysis = complete_analysis(
        db=db,
        analysis_run_id=analysis.id,
        result_place_id=result_place.id if result_place else None,
        keyframes_data=data.get("keyframes"),
        ocr_data=data.get("frames_ocr_details") or data.get("ocr_data"),
        execution_metrics=exec_metrics,
    )
    return analysis, result_place, enroll_payload


async def process_analysis_run_managed(
    analysis_run_id: UUID,
    http_client: httpx.AsyncClient | None = None,
) -> None:
    """
    Thực thi 1 AnalysisRun với vòng đời DB Session tách biệt:
    - Session 1: chuyển trạng thái PENDING -> PROCESSING rồi đóng session ngay.
    - Ngoài DB session: chạy song song AI Module 1 + Module 2 (VPR) + ArcGIS (timeout 8s).
    - Session 2: lưu kết quả / hoặc rollback + đánh dấu FAILED an toàn.
    - Sau khi đóng Session 2: nếu cần nạp kho VPR (/api/v1/enroll), gọi ngầm bất đồng bộ.
    """
    # Phase 1: Start analysis (short DB session)
    db1 = SessionLocal()
    try:
        analysis = start_analysis(db1, analysis_run_id)
        submitted_url = analysis.submitted_url
        trigger_source = analysis.trigger_source
        user_id = analysis.user_id
        video_id = analysis.video_id
        video_obj = db1.get(Video, video_id) if video_id else None
        platform_video_id = video_obj.platform_video_id if video_obj else None
    finally:
        db1.close()

    if trigger_source == "USER_SUBMIT" and user_id:
        await websocket_manager.broadcast_analysis_update(
            user_id=user_id,
            analysis_run_id=analysis_run_id,
            video_id=video_id,
            status="PROCESSING",
        )

    # Phase 2: External HTTP calls (Module 1 + Module 2 VPR + ArcGIS) with NO DB session held
    try:
        ok, data, geo_tuple, vpr_data, vpr_geo_tuple, err_msg = await _call_ai_and_geocode(
            submitted_url,
            http_client=http_client,
            platform_video_id=platform_video_id,
        )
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
        enroll_payload: dict[str, Any] | None = None
        db2 = SessionLocal()
        try:
            _, result_place, enroll_payload = _persist_analysis_result(
                db2,
                analysis_run_id,
                data,
                geo_tuple,
                vpr_data=vpr_data,
                vpr_geo_tuple=vpr_geo_tuple,
            )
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

        # Phase 4: Nạp ngầm vào kho VPR nếu Module 1 ra quán mới & Module 2 trả về NEW_PLACE
        if enroll_payload:
            await VprService.enroll_async(**enroll_payload)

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
        video_obj = db.get(Video, analysis.video_id) if analysis.video_id else None
        platform_video_id = video_obj.platform_video_id if video_obj else None
        ok, data, geo_tuple, vpr_data, vpr_geo_tuple, err_msg = await _call_ai_and_geocode(
            analysis.submitted_url,
            http_client=http_client,
            platform_video_id=platform_video_id,
        )
        if not ok or data is None:
            return fail_analysis(
                db,
                analysis.id,
                err_msg or "AI Server không trích xuất được thông tin quán ăn.",
            )
        analysis, _, enroll_payload = _persist_analysis_result(
            db,
            analysis.id,
            data,
            geo_tuple,
            vpr_data=vpr_data,
            vpr_geo_tuple=vpr_geo_tuple,
        )
        if enroll_payload:
            await VprService.enroll_async(**enroll_payload)
        return analysis
    except Exception as exc:
        logger.exception(f"Unexpected error analyzing run {analysis_run_id}: {exc}")
        db.rollback()
        return fail_analysis(db, analysis.id, _safe_client_error(exc))
