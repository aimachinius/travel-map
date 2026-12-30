import asyncio
import logging
from pathlib import Path
import time
from uuid import UUID

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, Response, UploadFile, status
from geoalchemy2.elements import WKTElement
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_optional_current_user
from app.core.config import settings
from app.core.rate_limit import rate_limit
from app.db.session import SessionLocal, get_db
from app.models.place import Place
from app.models.user import User
from app.models.video import Video
from app.models.video_place_match import VideoPlaceMatch
from app.schemas.place import (
    GeocodeCandidate,
    HotPlaceResponse,
    NearbyVideoItem,
    PlaceResponse,
    PlaceVideoMatchItem,
    ReverseGeocodeResponse,
    VisualSearchPlaceItem,
    VisualSearchResponse,
)
from app.services.analysis_service import _find_existing_place, _geocode_name_and_address
from app.services.geocoding_service import ArcGISGeocoder
from app.services.place_service import PlaceService
from app.services.video_service import extract_video_info
from app.services.vpr_service import MAX_VPR_UPLOAD_BYTES, VprService, VprServiceError

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/places",
    tags=["Places"],
)


async def _trigger_discovery_task(lat: float, lon: float, radius_m: float) -> None:
    """Kích hoạt ngầm tiến trình Discovery cào video theo vị trí thông qua BackgroundTasks."""
    logger.info(f">>> [TRIGGER DISCOVERY] Nhận yêu cầu chạy Discovery nền cho ({lat}, {lon}), bán kính {radius_m}m...")
    from app.db.session import SessionLocal
    from app.services.analysis_service import enqueue_analysis
    from app.services.discovery_service import DiscoveryService

    with SessionLocal() as bg_db:
        try:
            await DiscoveryService.discover_location(
                db=bg_db,
                lat=lat,
                lon=lon,
                radius_m=radius_m,
                enqueue_callback=enqueue_analysis,
            )
        except Exception as e:
            logger.warning(f"Background discovery task encountered error: {e}", exc_info=True)


@router.get(
    "/nearby-videos",
    response_model=list[NearbyVideoItem],
    summary="Tìm kiếm video trong bán kính xung quanh tọa độ",
)
async def get_nearby_videos(
    background_tasks: BackgroundTasks,
    lat: float = Query(..., ge=-90.0, le=90.0, description="Vĩ độ"),
    lon: float = Query(..., ge=-180.0, le=180.0, description="Kinh độ"),
    radius_m: float = Query(default=2000.0, ge=10.0, le=50000.0, description="Bán kính tính bằng mét"),
    q: str | None = Query(default=None, max_length=100, description="Từ khóa tìm tên quán, món ăn, địa chỉ"),
    ignore_radius: bool = Query(default=False, description="Bỏ giới hạn bán kính để tìm toàn hệ thống"),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User | None = Depends(get_optional_current_user),
):
    current_user_id = current_user.id if current_user else None
    results = PlaceService.get_nearby_videos(
        db=db,
        lat=lat,
        lon=lon,
        radius_m=radius_m,
        query_str=q,
        ignore_radius=ignore_radius,
        limit=limit,
        offset=offset,
        current_user_id=current_user_id,
    )

    # Chỉ chạy discovery nền khi bật cờ ENABLE_BACKGROUND_DISCOVERY=True và không tìm kiếm từ khóa
    if settings.ENABLE_BACKGROUND_DISCOVERY and not q and not ignore_radius:
        background_tasks.add_task(_trigger_discovery_task, lat, lon, radius_m)

    # Bổ sung ảnh bìa + mp4_url (giới hạn live fetch tránh block request)
    await _enrich_video_dicts_media(
        db=db,
        video_dicts=[item["video"] for item in results if isinstance(item.get("video"), dict)],
        max_live_fetches=4,
    )

    return results


@router.get(
    "",
    response_model=list[PlaceResponse],
    summary="Lấy danh sách địa điểm ăn uống",
)
@router.get(
    "/search",
    response_model=list[PlaceResponse],
    summary="Tìm kiếm địa điểm theo từ khóa hoặc thể loại",
)
def search_places(
    q: str | None = Query(default=None, max_length=100, description="Từ khóa tên quán hoặc địa chỉ"),
    category: str | None = Query(default=None, max_length=50),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    places = PlaceService.search_places(
        db=db,
        query_str=q,
        category=category,
        limit=limit,
        offset=offset,
    )
    return places


_TIKTOK_MEDIA_CACHE: dict[str, tuple[float, dict[str, str | None]]] = {}
_TIKTOK_MEDIA_TTL_SEC = 6 * 3600
_TIKTOK_MEDIA_CACHE_MAX = 200
_TIKTOK_FETCH_LOCK = asyncio.Lock()
_LAST_TIKWM_TS = 0.0


def _cache_set_tiktok_media(
    clean_url: str,
    data: dict[str, str | None],
    ttl_sec: float | None = None,
) -> None:
    if len(_TIKTOK_MEDIA_CACHE) >= _TIKTOK_MEDIA_CACHE_MAX and clean_url not in _TIKTOK_MEDIA_CACHE:
        oldest_key = min(_TIKTOK_MEDIA_CACHE.items(), key=lambda kv: kv[1][0])[0]
        _TIKTOK_MEDIA_CACHE.pop(oldest_key, None)
    now = time.time()
    stored_ts = now if ttl_sec is None else (now - _TIKTOK_MEDIA_TTL_SEC + ttl_sec)
    _TIKTOK_MEDIA_CACHE[clean_url] = (stored_ts, data)


async def _warm_tiktok_media_background(video_urls: list[str]) -> None:
    """Làm ấm cache TikWM ở nền sau khi đã trả response nhanh cho client."""
    if not video_urls:
        return
    from app.db.session import SessionLocal

    fetched_covers: dict[str, tuple[str, str | None]] = {}
    async with httpx.AsyncClient(follow_redirects=True) as client:
        for url in video_urls:
            media = await _fetch_tiktok_media(client, url)
            if media.get("cover"):
                fetched_covers[url] = (str(media["cover"]), media.get("author"))

    if fetched_covers:
        with SessionLocal() as bg_db:
            try:
                videos = bg_db.query(Video).filter(Video.video_url.in_(list(fetched_covers.keys()))).all()
                for vid in videos:
                    cover, author = fetched_covers.get(vid.video_url, (None, None))
                    if cover and vid.thumbnail_url != cover:
                        vid.thumbnail_url = cover
                    if author and not vid.author_name:
                        vid.author_name = author
                bg_db.commit()
            except Exception:
                bg_db.rollback()


async def _fetch_tiktok_media(client: httpx.AsyncClient, video_url: str) -> dict[str, str | None]:
    global _LAST_TIKWM_TS
    clean_url = video_url.split("?")[0].strip()
    now = time.time()
    cached = _TIKTOK_MEDIA_CACHE.get(clean_url)
    if cached and now - cached[0] < _TIKTOK_MEDIA_TTL_SEC:
        return cached[1]

    result: dict[str, str | None] = {"cover": None, "play": None, "title": None, "author": None}
    async with _TIKTOK_FETCH_LOCK:
        # Kiểm tra lại cache sau khi vào lock
        now = time.time()
        cached = _TIKTOK_MEDIA_CACHE.get(clean_url)
        if cached and now - cached[0] < _TIKTOK_MEDIA_TTL_SEC:
            return cached[1]

        # Thử tối đa 2 lần nếu TikWM gặp rate-limit thoáng qua
        for attempt in range(2):
            elapsed = time.monotonic() - _LAST_TIKWM_TS
            min_gap = 1.15 if attempt == 0 else 1.35
            if elapsed < min_gap:
                await asyncio.sleep(min_gap - elapsed)
            _LAST_TIKWM_TS = time.monotonic()

            try:
                resp = await client.get(
                    "https://www.tikwm.com/api/",
                    params={"url": clean_url},
                    timeout=6.0,
                )
                if resp.status_code == 200:
                    payload = resp.json()
                    data = payload.get("data") if isinstance(payload, dict) else None
                    if isinstance(data, dict):
                        cover = data.get("cover") or data.get("origin_cover")
                        if isinstance(cover, str) and cover.startswith("/"):
                            cover = f"https://www.tikwm.com{cover}"
                        if isinstance(cover, str) and cover.startswith("http"):
                            result["cover"] = cover
                        play = data.get("play") or data.get("wmplay")
                        if isinstance(play, str) and play.startswith("/"):
                            play = f"https://www.tikwm.com{play}"
                        if isinstance(play, str) and play.startswith("http"):
                            result["play"] = play
                        title = data.get("title")
                        if isinstance(title, str) and title.strip():
                            result["title"] = title.strip()[:180]
                        author_obj = data.get("author")
                        if isinstance(author_obj, dict) and author_obj.get("unique_id"):
                            result["author"] = str(author_obj["unique_id"]).lstrip("@")
                        if result.get("play"):
                            break
            except Exception:
                pass

        # Lưu cache 6 giờ khi lấy được mp4; nếu thất bại thì negative-cache 5 phút để không chặn mọi request sau
        if result.get("play"):
            _cache_set_tiktok_media(clean_url, result)
        else:
            _cache_set_tiktok_media(clean_url, result, ttl_sec=300)

    return result


async def _enrich_video_dicts_media(
    db: Session,
    video_dicts: list[dict],
    max_live_fetches: int = 12,
) -> None:
    """
    Bổ sung thumbnail_url / mp4_url / author_name cho danh sách video dict từ cache 6h hoặc TikWM,
    và lưu thumbnail_url mới xuống bảng videos để tránh gọi lại không cần thiết.
    """
    now = time.time()
    to_fetch: list[dict] = []

    for v in video_dicts:
        url = str(v.get("video_url") or "")
        if "tiktok.com" not in url:
            continue
        clean_url = url.split("?")[0].strip()
        cached = _TIKTOK_MEDIA_CACHE.get(clean_url)
        if cached and now - cached[0] < _TIKTOK_MEDIA_TTL_SEC:
            media = cached[1]
            if media.get("cover"):
                v["thumbnail_url"] = media["cover"]
            if media.get("play"):
                v["mp4_url"] = media["play"]
            if not v.get("author_name") and media.get("author"):
                v["author_name"] = media["author"]
            continue

        # Nếu chưa có mp4_url (chưa vào cache) hoặc chưa có thumbnail, đưa vào danh sách fetch
        if (not v.get("mp4_url") or not v.get("thumbnail_url")) and len(to_fetch) < max_live_fetches:
            to_fetch.append(v)

    if not to_fetch:
        return

    updated_any = False
    async with httpx.AsyncClient(follow_redirects=True) as client:
        for v in to_fetch:
            media = await _fetch_tiktok_media(client, str(v["video_url"]))
            if media.get("play"):
                v["mp4_url"] = media["play"]
            if media.get("cover"):
                v["thumbnail_url"] = media["cover"]
                vid_id = v.get("id")
                if vid_id:
                    try:
                        db_vid = db.get(Video, UUID(str(vid_id)))
                        if db_vid:
                            db_vid.thumbnail_url = media["cover"]
                            if not db_vid.author_name and media.get("author"):
                                db_vid.author_name = media["author"]
                            updated_any = True
                    except Exception:
                        pass
            if not v.get("author_name") and media.get("author"):
                v["author_name"] = media["author"]

    if updated_any:
        try:
            db.commit()
        except Exception:
            db.rollback()


@router.get(
    "/hot",
    response_model=list[HotPlaceResponse],
    summary="Lấy danh sách Địa điểm Hot xếp theo số video review và lượt lưu (hỗ trợ phân trang offset)",
)
async def get_hot_places(
    background_tasks: BackgroundTasks,
    response: Response,
    limit: int = Query(default=20, ge=1, le=50),
    offset: int = Query(default=0, ge=0),
    dedupe_video: bool = Query(default=False, description="Gom 1 video = 1 mục đại diện (tránh lặp video Foodtour)"),
    db: Session = Depends(get_db),
):
    items = PlaceService.get_hot_places(db=db, limit=limit, offset=offset, dedupe_video=dedupe_video)
    total_count = PlaceService.count_hot_places(db=db, dedupe_video=dedupe_video)
    response.headers["X-Total-Count"] = str(total_count)
    response.headers["Access-Control-Expose-Headers"] = "X-Total-Count"

    now = time.time()
    uncached_indices: list[int] = []
    for idx, it in enumerate(items):
        url = str(it.get("video_url") or "")
        if "tiktok.com" not in url:
            continue
        clean_url = url.split("?")[0].strip()
        cached = _TIKTOK_MEDIA_CACHE.get(clean_url)
        if cached and now - cached[0] < _TIKTOK_MEDIA_TTL_SEC:
            media = cached[1]
            if media.get("play"):
                it["mp4_url"] = media["play"]
            if media.get("cover"):
                it["thumbnail_url"] = media["cover"]
            if not it.get("video_caption") and media.get("title"):
                it["video_caption"] = media["title"]
            if not it.get("author_name") and media.get("author"):
                it["author_name"] = media["author"]
        else:
            uncached_indices.append(idx)

    # Chỉ fetch đồng bộ tối đa 1 video đầu tiên để /places/hot phản hồi < 1.5s;
    # toàn bộ quán còn lại được làm ấm cache ngay ở nền bằng BackgroundTasks.
    live_batch = uncached_indices[:1]
    bg_urls = [str(items[i]["video_url"]) for i in uncached_indices[1:]]

    if live_batch:
        covers_to_persist: dict[str, tuple[str, str | None]] = {}
        async with httpx.AsyncClient(follow_redirects=True) as client:
            for idx in live_batch:
                url = str(items[idx]["video_url"])
                media = await _fetch_tiktok_media(client, url)
                if media.get("play"):
                    items[idx]["mp4_url"] = media["play"]
                if media.get("cover"):
                    items[idx]["thumbnail_url"] = media["cover"]
                    covers_to_persist[url] = (str(media["cover"]), media.get("author"))
                if not items[idx].get("video_caption") and media.get("title"):
                    items[idx]["video_caption"] = media["title"]
                if not items[idx].get("author_name") and media.get("author"):
                    items[idx]["author_name"] = media["author"]

        # Lưu hàng loạt (1 query thay vì N+1 query trong vòng lặp)
        if covers_to_persist:
            try:
                videos = db.query(Video).filter(Video.video_url.in_(list(covers_to_persist.keys()))).all()
                for db_vid in videos:
                    cover, author = covers_to_persist.get(db_vid.video_url, (None, None))
                    if cover and db_vid.thumbnail_url != cover:
                        db_vid.thumbnail_url = cover
                    if author and not db_vid.author_name:
                        db_vid.author_name = author
                db.commit()
            except Exception:
                db.rollback()

    if bg_urls:
        background_tasks.add_task(_warm_tiktok_media_background, bg_urls)

    return items


async def _read_upload_limited(upload: UploadFile, remaining_bytes: int) -> bytes:
    """Đọc tệp tải lên theo từng chunk 1 MB, chặn ngay nếu tổng dung lượng vượt 100 MB."""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await upload.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > remaining_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail="Tổng dung lượng tệp tải lên vượt quá giới hạn 100 MB.",
            )
        chunks.append(chunk)
    return b"".join(chunks)


def _get_cached_tiktok_media(url: str | None) -> tuple[str | None, str | None]:
    """Lấy nhanh (mp4_url, cover_url) từ RAM cache nếu đã có (0ms, không gọi mạng)."""
    if not url or "tiktok.com" not in url:
        return None, None
    clean_url = url.split("?")[0].strip()
    cached = _TIKTOK_MEDIA_CACHE.get(clean_url)
    if cached and (time.time() - cached[0]) < _TIKTOK_MEDIA_TTL_SEC:
        media = cached[1]
        return media.get("play"), media.get("cover")
    return None, None


def _safe_extract_video_id(url: str | None) -> str | None:
    if not url:
        return None
    try:
        _, vid = extract_video_info(url)
        return vid
    except ValueError:
        return None


def _lookup_place_for_vpr(
    db: Session,
    group_id: str | None,
    venue_name: str | None,
    address: str | None,
) -> Place | None:
    parsed_uuid = VprService.try_parse_uuid(group_id)
    if parsed_uuid:
        place = db.get(Place, parsed_uuid)
        if place and place.is_active:
            return place
    if venue_name:
        return _find_existing_place(db, venue_name, address or "")
    return None


def _get_place_video_meta(db: Session, place_id: UUID) -> tuple[str | None, str | None, str | None, int]:
    """Lấy (video_url, platform_video_id, thumbnail_url, video_count) cho 1 Place trên PostGIS."""
    count = int(
        db.scalar(
            select(func.count(func.distinct(VideoPlaceMatch.video_id))).where(
                VideoPlaceMatch.place_id == place_id
            )
        )
        or 0
    )
    row = db.execute(
        select(Video.video_url, Video.platform_video_id, Video.thumbnail_url)
        .join(VideoPlaceMatch, VideoPlaceMatch.video_id == Video.id)
        .where(VideoPlaceMatch.place_id == place_id)
        .order_by(Video.created_at.desc())
        .limit(1)
    ).first()
    if row:
        return row.video_url, row.platform_video_id, row.thumbnail_url, max(1, count)
    return None, None, None, max(1, count)


@router.post(
    "/visual-search",
    response_model=VisualSearchResponse,
    summary="Tìm kiếm quán ăn bằng tệp video hoặc nhiều hình ảnh không gian (AI Module 2 - VPR)",
    dependencies=[Depends(rate_limit("visual_search", max_requests=10, window_seconds=60, by_user=True))],
)
async def visual_search_places(
    file: UploadFile | None = File(default=None, description="1 tệp video quay không gian quán (<= 100 MB)"),
    images: list[UploadFile] | None = File(default=None, description="1..N ảnh chụp không gian quán (tổng <= 100 MB)"),
    top_m: int = Form(default=15, ge=1, le=30),
    current_user: User = Depends(get_current_user),
):
    del current_user  # đã xác thực đăng nhập qua Depends(get_current_user)
    if not VprService.is_configured():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Tính năng tìm bằng hình ảnh tạm thời chưa sẵn sàng. Thử lại sau ít phút.",
        )

    valid_images = [img for img in (images or []) if img and img.filename]
    has_video = bool(file and file.filename)
    if has_video and valid_images:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Vui lòng chỉ tải lên 1 tệp video HOẶC ảnh chụp, không chọn trộn cả hai.",
        )
    if not has_video and not valid_images:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Vui lòng chọn ít nhất 1 ảnh hoặc 1 tệp video để tìm kiếm.",
        )

    remaining = MAX_VPR_UPLOAD_BYTES
    video_tuple: tuple[str, bytes, str] | None = None
    image_tuples: list[tuple[str, bytes, str]] | None = None

    try:
        if has_video and file:
            safe_name = Path(file.filename or "upload.mp4").name or "upload.mp4"
            VprService.validate_extension(safe_name, "video")
            raw = await _read_upload_limited(file, remaining)
            if not raw:
                raise HTTPException(status_code=400, detail="Tệp video rỗng.")
            video_tuple = (safe_name, raw, file.content_type or "video/mp4")
        else:
            image_tuples = []
            for img in valid_images[:12]:
                safe_name = Path(img.filename or "photo.jpg").name or "photo.jpg"
                VprService.validate_extension(safe_name, "image")
                raw = await _read_upload_limited(img, remaining)
                remaining -= len(raw)
                if raw:
                    image_tuples.append((safe_name, raw, img.content_type or "image/jpeg"))
            if not image_tuples:
                raise HTTPException(status_code=400, detail="Không đọc được dữ liệu ảnh tải lên.")

        # Gọi VPR Server hoàn toàn NGOÀI DB session (tránh giữ kết nối PostgreSQL suốt 120s)
        vpr_res = await VprService.query_by_media(
            video_file=video_tuple,
            image_files=image_tuples,
            top_m=top_m,
        )
    except VprServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    decision = str(vpr_res.get("decision") or "NEW_PLACE")
    probability = vpr_res.get("probability")
    threshold = vpr_res.get("threshold")
    latency_ms = vpr_res.get("latency_ms")

    matched_item: VisualSearchPlaceItem | None = None
    matched_need_geo: tuple[str, str, str, str | None] | None = None
    similar_items: list[VisualSearchPlaceItem] = []
    need_geo_indices: list[tuple[int, str, str]] = []

    # Chỉ mở DB session ngắn sau khi VPR đã trả kết quả (KHÔNG await HTTP trong khối DB session)
    with SessionLocal() as db:
        # 1. Làm giàu tọa độ PostGIS cho quán khớp chính xác (MATCHED)
        if decision == "MATCHED":
            pred_group_id = str(vpr_res.get("predicted_group_id") or "")
            pred_name = str(vpr_res.get("predicted_venue_name") or "").strip()
            pred_addr = str(vpr_res.get("predicted_address") or "").strip()
            best_url = vpr_res.get("best_video_url")

            place = _lookup_place_for_vpr(db, pred_group_id, pred_name, pred_addr)
            if place is not None:
                v_url, p_vid, thumb, v_cnt = _get_place_video_meta(db, place.id)
                effective_url = v_url or best_url
                effective_pvid = p_vid or _safe_extract_video_id(effective_url)
                cached_mp4, cached_cover = _get_cached_tiktok_media(effective_url)
                matched_item = VisualSearchPlaceItem(
                    place_id=str(place.id),
                    group_id=pred_group_id or str(place.id),
                    name=place.name,
                    address=place.normalized_address or place.address,
                    latitude=place.latitude,
                    longitude=place.longitude,
                    category=place.category or "Quán ăn",
                    video_url=effective_url,
                    platform_video_id=effective_pvid,
                    thumbnail_url=thumb or cached_cover,
                    mp4_url=cached_mp4,
                    video_count=v_cnt,
                    probability=probability,
                    rank=1,
                )
            elif pred_name:
                matched_need_geo = (pred_group_id, pred_name, pred_addr, best_url)
                matched_item = VisualSearchPlaceItem(
                    place_id=None,
                    group_id=pred_group_id,
                    name=pred_name,
                    address=pred_addr or None,
                    video_url=best_url,
                    platform_video_id=_safe_extract_video_id(best_url),
                    probability=probability,
                    rank=1,
                )

        # 2. Làm giàu danh sách quán không gian tương đồng (khử trùng theo group_id, tối đa 10 quán)
        seen_groups: set[str] = set()
        raw_similar = vpr_res.get("similar_videos") or []

        for row in raw_similar:
            if not isinstance(row, dict):
                continue
            gid = str(row.get("group_id") or "").strip()
            vname = str(row.get("venue_name") or "").strip()
            vaddr = str(row.get("address") or "").strip()
            dedupe_key = gid or vname.lower()
            if not dedupe_key or dedupe_key in seen_groups:
                continue
            seen_groups.add(dedupe_key)

            place = _lookup_place_for_vpr(db, gid, vname, vaddr)
            row_url = row.get("video_url")
            if place is not None:
                v_url, p_vid, thumb, v_cnt = _get_place_video_meta(db, place.id)
                eff_url = v_url or row_url
                cached_mp4, cached_cover = _get_cached_tiktok_media(eff_url)
                similar_items.append(
                    VisualSearchPlaceItem(
                        place_id=str(place.id),
                        group_id=gid or str(place.id),
                        name=place.name,
                        address=place.normalized_address or place.address,
                        latitude=place.latitude,
                        longitude=place.longitude,
                        category=place.category or "Quán ăn",
                        video_url=eff_url,
                        platform_video_id=p_vid or _safe_extract_video_id(eff_url),
                        thumbnail_url=thumb or cached_cover,
                        mp4_url=cached_mp4,
                        video_count=v_cnt,
                        probability=row.get("probability"),
                        rank=row.get("rank"),
                    )
                )
            elif vname:
                idx = len(similar_items)
                similar_items.append(
                    VisualSearchPlaceItem(
                        place_id=None,
                        group_id=gid,
                        name=vname,
                        address=vaddr or None,
                        video_url=row_url,
                        platform_video_id=_safe_extract_video_id(row_url),
                        probability=row.get("probability"),
                        rank=row.get("rank"),
                    )
                )
                if decision == "NEW_PLACE" and len(need_geo_indices) < 3:
                    need_geo_indices.append((idx, vname, vaddr))

            if len(similar_items) >= 10:
                break

    # Khi NEW_PLACE, geocode song song tối đa 3 quán gợi ý đầu tiên chưa có trên PostGIS để vẽ ghim lên bản đồ
    if need_geo_indices:
        geo_results = await asyncio.gather(
            *[_geocode_name_and_address(vn, va) for _, vn, va in need_geo_indices],
            return_exceptions=True,
        )
        for (idx, _, _), gres in zip(need_geo_indices, geo_results):
            if isinstance(gres, Exception):
                continue
            glat, glon, gnorm = gres
            if glat is not None and glon is not None:
                similar_items[idx].latitude = glat
                similar_items[idx].longitude = glon
                if gnorm and not similar_items[idx].address:
                    similar_items[idx].address = gnorm

    # 3a. Geocode ngoài DB session cho quán MATCHED dạng seed chưa có trong PostGIS
    if matched_need_geo is not None and matched_item is not None:
        m_gid, m_name, m_addr, m_url = matched_need_geo
        lat, lon, norm_addr = await _geocode_name_and_address(m_name, m_addr)
        if lat is not None and lon is not None:
            with SessionLocal() as db_save:
                new_place = Place(
                    name=m_name,
                    address=m_addr,
                    normalized_address=norm_addr or m_addr or None,
                    location=WKTElement(f"POINT({lon} {lat})", srid=4326),
                    latitude=lat,
                    longitude=lon,
                    category="Quán ăn",
                    source="vpr_seed",
                )
                db_save.add(new_place)
                db_save.commit()
                db_save.refresh(new_place)
                matched_item.place_id = str(new_place.id)
                matched_item.latitude = new_place.latitude
                matched_item.longitude = new_place.longitude
                matched_item.address = new_place.normalized_address or new_place.address

    # 4. Bổ sung mp4_url & thumbnail_url từ TikWM cho các quán chưa có trong RAM cache (tối đa 3 quán đầu)
    # để trình phát video phát .mp4 trực tiếp thay vì rơi sang màn hình "Xem video này trên TikTok"
    all_visual_items = ([matched_item] if matched_item is not None else []) + similar_items
    need_media_items = [it for it in all_visual_items if it.video_url and not it.mp4_url][:3]
    if need_media_items:
        async with httpx.AsyncClient(timeout=6.0, follow_redirects=True) as media_client:
            media_results = await asyncio.gather(
                *[_fetch_tiktok_media(media_client, str(it.video_url)) for it in need_media_items],
                return_exceptions=True,
            )
            for it, mres in zip(need_media_items, media_results):
                if isinstance(mres, dict):
                    if mres.get("play"):
                        it.mp4_url = mres["play"]
                    if mres.get("cover") and not it.thumbnail_url:
                        it.thumbnail_url = mres["cover"]

    return VisualSearchResponse(
        decision=decision,
        probability=probability,
        threshold=threshold,
        latency_ms=latency_ms,
        matched_place=matched_item,
        similar_places=similar_items,
    )


@router.get(
    "/geocode/search",
    response_model=list[GeocodeCandidate],
    summary="Forward Geocoding: Tìm gợi ý địa chỉ xuất phát (tách biệt với tìm quán ăn)",
    dependencies=[Depends(rate_limit("geocode_search", max_requests=30, window_seconds=60))],
)
async def geocode_search(
    q: str = Query(..., min_length=2, max_length=200, description="Địa chỉ cần tìm (hỗ trợ có dấu & không dấu)"),
    lat: float | None = Query(default=None, ge=-90.0, le=90.0, description="Vĩ độ ưu tiên gần khu vực hiện tại"),
    lon: float | None = Query(default=None, ge=-180.0, le=180.0, description="Kinh độ ưu tiên gần khu vực hiện tại"),
    limit: int = Query(default=5, ge=1, le=8),
):
    return await ArcGISGeocoder.search_address_candidates(
        query=q,
        near_lat=lat,
        near_lon=lon,
        limit=limit,
    )


@router.get(
    "/geocode/reverse",
    response_model=ReverseGeocodeResponse,
    summary="Reverse Geocoding: Chuyển tọa độ bản đồ thành tên đường/địa chỉ gần đúng",
    dependencies=[Depends(rate_limit("geocode_reverse", max_requests=30, window_seconds=60))],
)
async def geocode_reverse(
    lat: float = Query(..., ge=-90.0, le=90.0),
    lon: float = Query(..., ge=-180.0, le=180.0),
):
    info = await ArcGISGeocoder.reverse_geocode(lat=lat, lon=lon)
    label = info.get("label") or info.get("match_addr") or f"{lat:.4f}, {lon:.4f}"
    return {
        "label": label,
        "street": info.get("street") or None,
        "district": info.get("district") or None,
        "city": info.get("city") or None,
    }


@router.get(
    "/{place_id}",
    response_model=PlaceResponse,
    summary="Xem chi tiết một địa điểm ăn uống",
)
def get_place_detail(
    place_id: UUID,
    db: Session = Depends(get_db),
):
    place = PlaceService.get_place_detail(db, place_id)
    if place is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Không tìm thấy địa điểm",
        )
    return place


@router.get(
    "/{place_id}/videos",
    response_model=list[PlaceVideoMatchItem],
    summary="Lấy toàn bộ video review của một quán ăn (ưu tiên khớp từ khóa, lượt lưu và confidence HIGH)",
)
async def get_place_videos(
    place_id: UUID,
    q: str | None = Query(default=None, max_length=100, description="Từ khóa tìm kiếm để ưu tiên xếp video khớp lên đầu"),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User | None = Depends(get_optional_current_user),
):
    place = PlaceService.get_place_detail(db, place_id)
    if place is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Không tìm thấy địa điểm",
        )

    current_user_id = current_user.id if current_user else None
    results = PlaceService.get_place_videos(
        db=db,
        place_id=place_id,
        query_str=q,
        limit=limit,
        offset=offset,
        current_user_id=current_user_id,
    )

    await _enrich_video_dicts_media(
        db=db,
        video_dicts=[item["video"] for item in results if isinstance(item.get("video"), dict)],
        max_live_fetches=8,
    )

    return results
