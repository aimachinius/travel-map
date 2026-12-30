from datetime import datetime, timezone
import logging
import re
from urllib.parse import urljoin, urlparse
from uuid import UUID

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.analysis_run import AnalysisRun
from app.models.video import Video
from app.models.video_place_match import VideoPlaceMatch
from app.schemas.video import VideoSubmitRequest

logger = logging.getLogger(__name__)

TIKTOK_ALLOWED_HOSTS = {
    "tiktok.com",
    "www.tiktok.com",
    "m.tiktok.com",
    "vt.tiktok.com",
    "vm.tiktok.com",
}
TIKTOK_SHORT_HOSTS = {"vt.tiktok.com", "vm.tiktok.com"}
YOUTUBE_ALLOWED_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "youtu.be",
}


def validate_video_url(video_url: str) -> tuple[str, str]:
    """
    Kiểm tra nghiêm ngặt URL theo hostname whitelist (chống SSRF qua substring hoặc userinfo).
    Trả về (platform, hostname).
    """
    parsed = urlparse(video_url.strip())
    if parsed.scheme not in ("http", "https"):
        raise ValueError("URL phải sử dụng giao thức http hoặc https hợp lệ")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("URL không được chứa thông tin xác thực")

    hostname = (parsed.hostname or "").lower()
    if hostname in TIKTOK_ALLOWED_HOSTS:
        return "tiktok", hostname
    if hostname in YOUTUBE_ALLOWED_HOSTS:
        return "youtube", hostname

    raise ValueError("Nền tảng video chưa được hỗ trợ. Chỉ chấp nhận tên miền TikTok hoặc YouTube hợp lệ")


async def resolve_tiktok_shortlink(video_url: str, max_hops: int = 5) -> str:
    """
    Giải link rút gọn vt.tiktok.com / vm.tiktok.com an toàn chống SSRF:
    - Tắt follow_redirects tự động (follow_redirects=False), tối đa max_hops bước.
    - Xác thực lại hostname của header Location thuộc TIKTOK_ALLOWED_HOSTS trước mỗi bước.
    - Timeout ngắn 5 giây.
    """
    current_url = video_url.strip()
    platform, hostname = validate_video_url(current_url)
    if platform != "tiktok" or hostname not in TIKTOK_SHORT_HOSTS:
        return current_url

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        )
    }

    async with httpx.AsyncClient(follow_redirects=False, timeout=5.0, headers=headers) as client:
        for _ in range(max_hops):
            if re.search(r"/video/(\d+)", current_url) or re.search(r"/v/(\d+)", current_url):
                return current_url
            try:
                resp = await client.get(current_url)
            except Exception as exc:
                logger.warning(f"Lỗi resolve shortlink {current_url}: {exc}")
                raise ValueError("Không thể mở rộng link rút gọn TikTok lúc này. Vui lòng thử link đầy đủ.") from exc

            if resp.status_code in (301, 302, 303, 307, 308):
                location = resp.headers.get("location")
                if not location:
                    break
                next_url = urljoin(current_url, location.strip())
                next_platform, _ = validate_video_url(next_url)
                if next_platform != "tiktok":
                    raise ValueError("Link chuyển hướng không thuộc tên miền TikTok hợp lệ")
                current_url = next_url
                continue
            break

    return current_url


def extract_author_from_url(video_url: str) -> str | None:
    match = re.search(r"tiktok\.com/@([a-zA-Z0-9._-]+)", video_url)
    if match:
        return match.group(1)
    return None


def extract_video_info(video_url: str) -> tuple[str, str]:
    platform, _ = validate_video_url(video_url)

    if platform == "tiktok":
        patterns = [
            r"/video/(\d+)",
            r"/photo/(\d+)",
            r"/v/(\d+)",
        ]
    else:
        patterns = [
            r"[?&]v=([a-zA-Z0-9_-]{11})",
            r"youtu\.be/([a-zA-Z0-9_-]{11})",
            r"/shorts/([a-zA-Z0-9_-]{11})",
            r"/embed/([a-zA-Z0-9_-]{11})",
        ]

    for pattern in patterns:
        match = re.search(pattern, video_url)
        if match:
            return platform, match.group(1)

    raise ValueError("Không thể xác định ID video từ URL")


async def submit_video(
    db: Session,
    data: VideoSubmitRequest,
    user_id: UUID,
    force_reanalyze: bool = False,
) -> tuple[Video, AnalysisRun, bool]:
    """
    Luồng 1: Người dùng gửi link video phân tích.
    Trả về (video, analysis_run, is_cached_completed).
    - Kiểm tra hostname whitelist + resolve an toàn link rút gọn TikTok.
    - Nếu video đã có kết quả COMPLETED có địa điểm từ user khác: tạo bản ghi COMPLETED
      thuộc sở hữu của chính user hiện tại để không lộ run_id chéo user và không bị 404 khi poll.
    """
    raw_url = str(data.video_url).strip()
    video_url = await resolve_tiktok_shortlink(raw_url)
    platform, platform_video_id = extract_video_info(video_url)
    author_name = extract_author_from_url(video_url)

    # 1. Get or Create Video
    video = db.scalar(
        select(Video).where(
            Video.platform == platform,
            Video.platform_video_id == platform_video_id,
        )
    )

    if video is None:
        video = Video(
            platform=platform,
            platform_video_id=platform_video_id,
            video_url=video_url,
            author_name=author_name,
        )
        db.add(video)
        db.flush()
    elif author_name and not video.author_name:
        video.author_name = author_name
        db.flush()

    # 2. Kiểm tra nếu đã có kết quả phân tích COMPLETED có địa điểm trước đó
    if not force_reanalyze:
        completed_run = db.scalar(
            select(AnalysisRun)
            .where(
                AnalysisRun.video_id == video.id,
                AnalysisRun.status == "COMPLETED",
                AnalysisRun.result_place_id.isnot(None),
            )
            .order_by(AnalysisRun.created_at.desc())
            .limit(1)
        )
        if completed_run is not None:
            # Nếu đã là bản ghi của chính user này -> trả thẳng
            if completed_run.user_id == user_id:
                db.commit()
                return video, completed_run, True

            # Nếu do user khác phân tích trước -> kiểm tra user hiện tại đã có bản ghi chưa,
            # nếu chưa thì tạo bản ghi COMPLETED thuộc sở hữu user hiện tại (chống IDOR & lỗi 404)
            own_completed = db.scalar(
                select(AnalysisRun)
                .where(
                    AnalysisRun.video_id == video.id,
                    AnalysisRun.user_id == user_id,
                    AnalysisRun.status == "COMPLETED",
                    AnalysisRun.result_place_id == completed_run.result_place_id,
                )
                .order_by(AnalysisRun.created_at.desc())
                .limit(1)
            )
            if own_completed is not None:
                db.commit()
                return video, own_completed, True

            now = datetime.now(timezone.utc)
            cloned_run = AnalysisRun(
                user_id=user_id,
                video_id=video.id,
                submitted_url=video_url,
                status="COMPLETED",
                result_place_id=completed_run.result_place_id,
                trigger_source="USER_SUBMIT",
                priority=1,
                started_at=now,
                completed_at=now,
            )
            db.add(cloned_run)
            try:
                db.commit()
                db.refresh(video)
                db.refresh(cloned_run)
            except Exception:
                db.rollback()
                raise
            return video, cloned_run, True

        # 2a-bis. Dự phòng: Nếu video đã có sẵn địa điểm trong video_place_matches (vd dữ liệu seed)
        # nhưng chưa từng có bản ghi AnalysisRun -> tái sử dụng luôn, không gọi lại AI
        existing_match = db.scalar(
            select(VideoPlaceMatch)
            .where(VideoPlaceMatch.video_id == video.id)
            .order_by(VideoPlaceMatch.created_at.desc())
            .limit(1)
        )
        if existing_match is not None:
            now = datetime.now(timezone.utc)
            seeded_run = AnalysisRun(
                user_id=user_id,
                video_id=video.id,
                submitted_url=video_url,
                status="COMPLETED",
                result_place_id=existing_match.place_id,
                trigger_source="USER_SUBMIT",
                priority=1,
                started_at=now,
                completed_at=now,
            )
            db.add(seeded_run)
            try:
                db.commit()
                db.refresh(video)
                db.refresh(seeded_run)
            except Exception:
                db.rollback()
                raise
            return video, seeded_run, True

        # 2b. Chặn gửi trùng khi CHÍNH USER HIỆN TẠI đã có run đang PENDING hoặc PROCESSING
        own_inflight = db.scalar(
            select(AnalysisRun)
            .where(
                AnalysisRun.video_id == video.id,
                AnalysisRun.user_id == user_id,
                AnalysisRun.status.in_(["PENDING", "PROCESSING"]),
            )
            .order_by(AnalysisRun.created_at.desc())
            .limit(1)
        )
        if own_inflight is not None:
            db.commit()
            return video, own_inflight, False

    # 3. Tạo analysis_runs mới thuộc về user_id hiện tại với priority = 1
    analysis_run = AnalysisRun(
        user_id=user_id,
        video_id=video.id,
        submitted_url=video_url,
        status="PENDING",
        trigger_source="USER_SUBMIT",
        priority=1,
    )

    db.add(analysis_run)
    try:
        db.commit()
        db.refresh(video)
        db.refresh(analysis_run)
    except Exception:
        db.rollback()
        raise

    # 4. Đẩy task vào hàng đợi ưu tiên cao
    from app.services.analysis_service import enqueue_analysis

    await enqueue_analysis(analysis_run.id, priority=1)

    return video, analysis_run, False
