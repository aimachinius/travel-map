import asyncio
import logging
import time
from uuid import UUID

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_optional_current_user
from app.db.session import get_db
from app.models.user import User
from app.models.video import Video
from app.schemas.place import (
    GeocodeCandidate,
    HotPlaceResponse,
    NearbyVideoItem,
    PlaceResponse,
    PlaceVideoMatchItem,
    ReverseGeocodeResponse,
)
from app.services.geocoding_service import ArcGISGeocoder
from app.services.place_service import PlaceService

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

    # Chỉ chạy discovery nền khi không đang tìm kiếm theo từ khóa
    if not q and not ignore_radius:
        background_tasks.add_task(_trigger_discovery_task, lat, lon, radius_m)

    # Bổ sung ảnh bìa (thumbnail_url) từ cache / TikWM và lưu xuống DB để tái sử dụng
    await _enrich_video_dicts_media(
        db=db,
        video_dicts=[item["video"] for item in results if isinstance(item.get("video"), dict)],
        max_live_fetches=8,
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
_TIKTOK_FETCH_LOCK = asyncio.Lock()
_LAST_TIKWM_TS = 0.0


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

        # Chỉ lưu cache 6 giờ khi lấy được mp4 thành công (nếu thiếu mp4 để lần sau tự thử lại)
        if result.get("play"):
            _TIKTOK_MEDIA_CACHE[clean_url] = (time.time(), result)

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
    limit: int = Query(default=20, ge=1, le=50),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    items = PlaceService.get_hot_places(db=db, limit=limit, offset=offset)

    tiktok_indices = [
        idx
        for idx, it in enumerate(items)
        if it.get("video_url") and "tiktok.com" in str(it.get("video_url"))
    ]
    if tiktok_indices:
        updated_any = False
        async with httpx.AsyncClient(follow_redirects=True) as client:
            for idx in tiktok_indices:
                url = str(items[idx]["video_url"])
                media = await _fetch_tiktok_media(client, url)
                if media.get("play"):
                    items[idx]["mp4_url"] = media["play"]
                if media.get("cover"):
                    items[idx]["thumbnail_url"] = media["cover"]
                    # Lưu xuống DB để tái sử dụng cho nearby-videos / place-videos
                    try:
                        db_vid = db.query(Video).filter(Video.video_url == url).first()
                        if db_vid and db_vid.thumbnail_url != media["cover"]:
                            db_vid.thumbnail_url = media["cover"]
                            if not db_vid.author_name and media.get("author"):
                                db_vid.author_name = media["author"]
                            updated_any = True
                    except Exception:
                        pass
                if not items[idx].get("video_caption") and media.get("title"):
                    items[idx]["video_caption"] = media["title"]
                if not items[idx].get("author_name") and media.get("author"):
                    items[idx]["author_name"] = media["author"]
        if updated_any:
            try:
                db.commit()
            except Exception:
                db.rollback()

    return items


@router.get(
    "/geocode/search",
    response_model=list[GeocodeCandidate],
    summary="Forward Geocoding: Tìm gợi ý địa chỉ xuất phát (tách biệt với tìm quán ăn)",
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
