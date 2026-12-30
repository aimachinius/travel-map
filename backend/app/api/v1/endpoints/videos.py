from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.rate_limit import rate_limit
from app.db.session import get_db
from app.models.analysis_run import AnalysisRun
from app.models.place import Place
from app.models.user import User
from app.models.video import Video
from app.models.video_place_match import VideoPlaceMatch
from app.schemas.video import (
    AnalysisStatusResponse,
    RestaurantSummary,
    VideoResponse,
    VideoSubmitRequest,
    VideoSubmitResponse,
)
from app.services.video_service import submit_video

router = APIRouter(
    prefix="/videos",
    tags=["Videos"],
)


def _place_to_summary(place: Place | None) -> RestaurantSummary | None:
    if place is None:
        return None
    return RestaurantSummary(
        id=place.id,
        name=place.name,
        address=place.normalized_address or place.address,
        latitude=place.latitude,
        longitude=place.longitude,
        category=place.category,
    )


def _get_video_places_summaries(
    db: Session,
    video_id: UUID | None,
    primary_place: Place | None = None,
) -> list[RestaurantSummary]:
    """Lấy toàn bộ danh sách quán ăn đã khớp với 1 video (phục vụ Foodtour nhiều quán).
    Đưa primary_place lên đầu nếu có.
    """
    summaries: list[RestaurantSummary] = []
    seen_ids: set[UUID] = set()
    if primary_place is not None:
        s = _place_to_summary(primary_place)
        if s is not None:
            summaries.append(s)
            seen_ids.add(primary_place.id)

    if video_id is None:
        return summaries

    matched_places = db.scalars(
        select(Place)
        .join(VideoPlaceMatch, VideoPlaceMatch.place_id == Place.id)
        .where(
            VideoPlaceMatch.video_id == video_id,
            Place.is_active.is_(True),
        )
        .order_by(VideoPlaceMatch.created_at.asc())
    ).all()
    for p in matched_places:
        if p.id in seen_ids:
            continue
        s = _place_to_summary(p)
        if s is not None:
            summaries.append(s)
            seen_ids.add(p.id)
    return summaries


def _analysis_to_response(
    analysis: AnalysisRun,
    place: Place | None,
    db: Session | None = None,
) -> AnalysisStatusResponse:
    resp = AnalysisStatusResponse.model_validate(analysis)
    resp.restaurant = _place_to_summary(place)
    if db is not None and analysis.status == "COMPLETED":
        resp.restaurants = _get_video_places_summaries(db, analysis.video_id, place)
    elif resp.restaurant is not None:
        resp.restaurants = [resp.restaurant]
    return resp


@router.post(
    "/submit",
    response_model=VideoSubmitResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Gửi link video TikTok hoặc YouTube để phân tích quán ăn (Bắt buộc đăng nhập)",
    dependencies=[Depends(rate_limit("video_submit", max_requests=5, window_seconds=60, by_user=True))],
)
async def submit_video_endpoint(
    data: VideoSubmitRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        video, analysis_run, is_cached = await submit_video(
            db=db,
            data=data,
            user_id=current_user.id,
            force_reanalyze=data.force_reanalyze,
        )

        place = db.get(Place, analysis_run.result_place_id) if analysis_run.result_place_id else None
        restaurants_list = (
            _get_video_places_summaries(db, video.id, place)
            if analysis_run.status == "COMPLETED"
            else []
        )

        return VideoSubmitResponse(
            analysis_run_id=analysis_run.id,
            video_id=video.id,
            submitted_url=analysis_run.submitted_url,
            status=analysis_run.status,
            cached=is_cached,
            restaurant=_place_to_summary(place),
            restaurants=restaurants_list,
            created_at=analysis_run.created_at,
        )

    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc


@router.get(
    "",
    response_model=list[VideoResponse],
    summary="Danh sách video do người dùng hiện tại đã gửi",
)
def get_my_videos(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    videos = db.scalars(
        select(Video)
        .join(AnalysisRun, AnalysisRun.video_id == Video.id)
        .where(AnalysisRun.user_id == current_user.id)
        .distinct()
        .order_by(Video.created_at.desc())
        .offset(offset)
        .limit(limit)
    ).all()

    return list(videos)


@router.get(
    "/analysis",
    response_model=list[AnalysisStatusResponse],
    summary="Lịch sử các lần yêu cầu phân tích video của người dùng",
)
def get_analysis_history(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    rows = db.execute(
        select(AnalysisRun, Place)
        .outerjoin(Place, Place.id == AnalysisRun.result_place_id)
        .where(AnalysisRun.user_id == current_user.id)
        .order_by(AnalysisRun.created_at.desc())
        .offset(offset)
        .limit(limit)
    ).all()

    return [_analysis_to_response(analysis, place, db=db) for analysis, place in rows]


@router.get(
    "/analysis/{analysis_run_id}",
    response_model=AnalysisStatusResponse,
    summary="Xem chi tiết trạng thái, keyframes, ocr và metrics của một lượt phân tích",
)
def get_analysis_status(
    analysis_run_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    analysis_run = db.get(AnalysisRun, analysis_run_id)

    if analysis_run is None or analysis_run.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Không tìm thấy yêu cầu phân tích",
        )

    place = db.get(Place, analysis_run.result_place_id) if analysis_run.result_place_id else None
    return _analysis_to_response(analysis_run, place, db=db)


@router.get(
    "/{video_id}",
    response_model=VideoResponse,
    summary="Xem thông tin chi tiết một video",
)
def get_video_detail(
    video_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    video = db.get(Video, video_id)
    if video is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Không tìm thấy video",
        )

    # Kiểm tra quyền truy cập (video do user gửi hoặc video trong hệ thống)
    has_access = db.scalar(
        select(AnalysisRun.id)
        .where(
            AnalysisRun.video_id == video_id,
            (AnalysisRun.user_id == current_user.id) | (AnalysisRun.trigger_source == "SYSTEM_DISCOVERY"),
        )
        .limit(1)
    )

    if has_access is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Không tìm thấy video",
        )

    return video
