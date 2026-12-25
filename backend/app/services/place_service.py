import asyncio
import logging
from typing import Any
from uuid import UUID

from geoalchemy2 import Geography
from sqlalchemy import case, cast, desc, func, or_, select
from sqlalchemy.orm import Session

from app.models.place import Place
from app.models.saved_place import SavedPlace
from app.models.saved_video import SavedVideo
from app.models.video import Video
from app.models.video_place_match import VideoPlaceMatch
from app.services.discovery_service import DiscoveryService

logger = logging.getLogger(__name__)


class PlaceService:
    @classmethod
    def get_nearby_videos(
        cls,
        db: Session,
        lat: float,
        lon: float,
        radius_m: float = 2000.0,
        query_str: str | None = None,
        ignore_radius: bool = False,
        limit: int = 20,
        offset: int = 0,
        current_user_id: UUID | None = None,
    ) -> list[dict[str, Any]]:
        """
        Luồng 4 Nhánh 1 (Phân trang theo ĐỊA ĐIỂM):
        - Mỗi địa điểm (place_id) trả về đúng 1 bản ghi với 1 video đại diện.
        - Nếu có từ khóa q: ưu tiên chọn video khớp từ khóa q trên tiêu đề/caption/transcript
          làm video đại diện, sau đó mới xét lượt lưu và độ mới.
        - video_count luôn là TỔNG số video duy nhất của quán trong toàn DB (không bị giảm theo bộ lọc q).
        - matched_video_count là số video khớp điều kiện tìm kiếm hiện tại.
        """
        # Điểm tham chiếu của người dùng WGS 84 (SRID 4326): lon trước, lat sau
        user_point = func.ST_SetSRID(func.ST_MakePoint(lon, lat), 4326)
        user_geog = cast(user_point, Geography)
        place_geog = cast(Place.location, Geography)

        # Tính khoảng cách tính bằng mét
        distance_expr = func.ST_Distance(place_geog, user_geog)

        # 1. Subquery đếm TỔNG số video duy nhất theo từng place_id trong toàn bộ DB
        total_video_stats = (
            select(
                VideoPlaceMatch.place_id.label("place_id"),
                func.count(func.distinct(VideoPlaceMatch.video_id)).label("total_video_count"),
            )
            .group_by(VideoPlaceMatch.place_id)
            .subquery()
        )

        # 2. Subquery đếm số lượt lưu của từng video (để chọn video đại diện phổ biến)
        video_save_stats = (
            select(
                SavedVideo.video_id.label("video_id"),
                func.count(func.distinct(SavedVideo.user_id)).label("save_count"),
            )
            .group_by(SavedVideo.video_id)
            .subquery()
        )

        conditions = [
            Place.location.isnot(None),
            Place.is_active.is_(True),
        ]
        if not ignore_radius:
            conditions.append(func.ST_DWithin(place_geog, user_geog, radius_m))

        kw_clean = query_str.strip() if query_str and query_str.strip() else None
        if kw_clean:
            kw = func.lower(func.unaccent(kw_clean))
            pattern = func.concat("%", kw, "%")
            video_kw_match_cond = or_(
                func.lower(func.unaccent(func.coalesce(Video.title, ""))).ilike(pattern),
                func.lower(func.unaccent(func.coalesce(Video.caption, ""))).ilike(pattern),
                func.lower(func.unaccent(func.coalesce(Video.transcript, ""))).ilike(pattern),
                func.lower(func.unaccent(func.coalesce(Video.transcript_text, ""))).ilike(pattern),
            )
            place_kw_match_cond = or_(
                func.lower(func.unaccent(func.coalesce(Place.name, ""))).ilike(pattern),
                func.lower(func.unaccent(func.coalesce(Place.address, ""))).ilike(pattern),
                func.lower(func.unaccent(func.coalesce(Place.normalized_address, ""))).ilike(pattern),
            )
            conditions.append(or_(place_kw_match_cond, video_kw_match_cond))
            kw_priority_expr = case((video_kw_match_cond, 1), else_=0)
        else:
            kw_priority_expr = case((Video.id.isnot(None), 0), else_=0)

        save_count_expr = func.coalesce(video_save_stats.c.save_count, 0)
        confidence_order = case(
            (VideoPlaceMatch.confidence_status == "HIGH", 1),
            (VideoPlaceMatch.confidence_status == "MEDIUM", 2),
            else_=3,
        )

        # 3. Xếp hạng video trong từng địa điểm (partition by Place.id) và đếm số video khớp
        ranked_subq = (
            select(
                Video.id.label("video_id"),
                Place.id.label("place_id"),
                VideoPlaceMatch.id.label("match_id"),
                distance_expr.label("distance_m"),
                kw_priority_expr.label("kw_priority"),
                save_count_expr.label("vid_save_count"),
                Video.created_at.label("vid_created_at"),
                func.row_number()
                .over(
                    partition_by=Place.id,
                    order_by=(
                        kw_priority_expr.desc(),
                        save_count_expr.desc(),
                        confidence_order.asc(),
                        Video.created_at.desc(),
                    ),
                )
                .label("rn"),
                func.count(Video.id)
                .over(partition_by=Place.id)
                .label("matched_video_count"),
            )
            .join(VideoPlaceMatch, VideoPlaceMatch.video_id == Video.id)
            .join(Place, Place.id == VideoPlaceMatch.place_id)
            .outerjoin(video_save_stats, video_save_stats.c.video_id == Video.id)
            .where(*conditions)
            .subquery()
        )

        # 4. Chỉ lấy đúng 1 dòng đại diện cho mỗi place_id rồi mới phân trang (offset/limit)
        total_v_count_expr = func.coalesce(total_video_stats.c.total_video_count, 1)
        order_clauses = (
            (
                ranked_subq.c.kw_priority.desc(),
                total_v_count_expr.desc(),
                ranked_subq.c.distance_m.asc(),
                ranked_subq.c.vid_created_at.desc(),
            )
            if ignore_radius
            else (
                ranked_subq.c.distance_m.asc(),
                ranked_subq.c.kw_priority.desc(),
                total_v_count_expr.desc(),
                ranked_subq.c.vid_created_at.desc(),
            )
        )

        query = (
            select(
                Video,
                Place,
                VideoPlaceMatch,
                ranked_subq.c.distance_m,
                total_v_count_expr.label("total_video_count"),
                ranked_subq.c.matched_video_count,
            )
            .join(ranked_subq, ranked_subq.c.video_id == Video.id)
            .join(Place, Place.id == ranked_subq.c.place_id)
            .join(VideoPlaceMatch, VideoPlaceMatch.id == ranked_subq.c.match_id)
            .outerjoin(total_video_stats, total_video_stats.c.place_id == Place.id)
            .where(ranked_subq.c.rn == 1)
            .order_by(*order_clauses)
            .offset(offset)
            .limit(limit)
        )

        results = db.execute(query).all()

        # Kiểm tra danh sách đã lưu nếu người dùng đã đăng nhập
        saved_video_ids: set[UUID] = set()
        saved_place_ids: set[UUID] = set()
        if current_user_id:
            sv_rows = db.scalars(
                select(SavedVideo.video_id).where(SavedVideo.user_id == current_user_id)
            ).all()
            saved_video_ids = set(sv_rows)

            sp_rows = db.scalars(
                select(SavedPlace.place_id).where(SavedPlace.user_id == current_user_id)
            ).all()
            saved_place_ids = set(sp_rows)

        items: list[dict[str, Any]] = []
        for video, place, match, distance_m, total_video_count, matched_video_count in results:
            items.append({
                "video": {
                    "id": str(video.id),
                    "platform": video.platform,
                    "platform_video_id": video.platform_video_id,
                    "video_url": video.video_url,
                    "title": video.title,
                    "caption": video.caption,
                    "duration_seconds": video.duration_seconds,
                    "thumbnail_url": video.thumbnail_url,
                    "author_name": video.author_name,
                    "created_at": video.created_at,
                    "is_saved": video.id in saved_video_ids,
                },
                "place": {
                    "id": str(place.id),
                    "name": place.name,
                    "address": place.normalized_address or place.address,
                    "latitude": place.latitude,
                    "longitude": place.longitude,
                    "category": place.category,
                    "video_count": int(total_video_count or 1),
                    "matched_video_count": int(matched_video_count or 1),
                    "is_saved": place.id in saved_place_ids,
                },
                "match": {
                    "confidence_status": match.confidence_status,
                    "evidence_sources": match.evidence_sources,
                },
                "distance_m": round(float(distance_m), 1) if distance_m is not None else None,
            })

        return items

    @classmethod
    def search_places(
        cls,
        db: Session,
        query_str: str | None = None,
        category: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> list[Place]:
        query = select(Place).where(Place.is_active.is_(True))

        if query_str and query_str.strip():
            kw = func.lower(func.unaccent(query_str.strip()))
            norm_name = func.lower(func.unaccent(Place.name))
            norm_addr = func.lower(func.unaccent(Place.address))

            query = query.where(
                or_(
                    norm_name.ilike(func.concat("%", kw, "%")),
                    norm_addr.ilike(func.concat("%", kw, "%")),
                    func.similarity(norm_name, kw) >= 0.3,
                )
            )

        if category and category.strip():
            query = query.where(
                func.lower(func.unaccent(Place.category)) == func.lower(func.unaccent(category.strip()))
            )

        places = list(db.scalars(query.order_by(Place.name.asc()).offset(offset).limit(limit)).all())
        if places:
            place_ids = [p.id for p in places]
            matches = db.execute(
                select(VideoPlaceMatch.place_id, Video.platform_video_id, Video.video_url)
                .join(Video, Video.id == VideoPlaceMatch.video_id)
                .where(VideoPlaceMatch.place_id.in_(place_ids))
                .order_by(Video.created_at.desc())
            ).all()
            video_map = {}
            for p_id, p_vid_id, v_url in matches:
                if p_id not in video_map:
                    video_map[p_id] = (p_vid_id, v_url)

            for p in places:
                if p.id in video_map:
                    p.platform_video_id, p.video_url = video_map[p.id]

        return places

    @classmethod
    def get_place_detail(cls, db: Session, place_id: UUID) -> Place | None:
        place = db.get(Place, place_id)
        if place and place.is_active:
            match = db.execute(
                select(Video.platform_video_id, Video.video_url)
                .join(VideoPlaceMatch, VideoPlaceMatch.video_id == Video.id)
                .where(VideoPlaceMatch.place_id == place_id)
                .order_by(Video.created_at.desc())
                .limit(1)
            ).first()
            if match:
                place.platform_video_id, place.video_url = match
            return place
        return None

    @classmethod
    def get_place_videos(
        cls,
        db: Session,
        place_id: UUID,
        query_str: str | None = None,
        limit: int = 50,
        offset: int = 0,
        current_user_id: UUID | None = None,
    ) -> list[dict[str, Any]]:
        """
        Luồng 4 Nhánh 2 (Place Review Mode):
        Trả về TOÀN BỘ video review của 1 địa điểm.
        Nếu có từ khóa q: đẩy các video khớp từ khóa lên phát trước, sau đó nối tiếp toàn bộ
        video còn lại của quán (xếp theo lượt lưu -> confidence HIGH -> mới nhất).
        """
        video_save_stats = (
            select(
                SavedVideo.video_id.label("video_id"),
                func.count(func.distinct(SavedVideo.user_id)).label("save_count"),
            )
            .group_by(SavedVideo.video_id)
            .subquery()
        )

        confidence_order = case(
            (VideoPlaceMatch.confidence_status == "HIGH", 1),
            (VideoPlaceMatch.confidence_status == "MEDIUM", 2),
            else_=3,
        )

        kw_clean = query_str.strip() if query_str and query_str.strip() else None
        if kw_clean:
            kw = func.lower(func.unaccent(kw_clean))
            pattern = func.concat("%", kw, "%")
            video_kw_match_cond = or_(
                func.lower(func.unaccent(func.coalesce(Video.title, ""))).ilike(pattern),
                func.lower(func.unaccent(func.coalesce(Video.caption, ""))).ilike(pattern),
                func.lower(func.unaccent(func.coalesce(Video.transcript, ""))).ilike(pattern),
                func.lower(func.unaccent(func.coalesce(Video.transcript_text, ""))).ilike(pattern),
            )
            kw_priority_expr = case((video_kw_match_cond, 1), else_=0)
        else:
            kw_priority_expr = case((Video.id.isnot(None), 0), else_=0)

        save_count_expr = func.coalesce(video_save_stats.c.save_count, 0)

        query = (
            select(Video, VideoPlaceMatch)
            .join(VideoPlaceMatch, VideoPlaceMatch.video_id == Video.id)
            .outerjoin(video_save_stats, video_save_stats.c.video_id == Video.id)
            .where(VideoPlaceMatch.place_id == place_id)
            .order_by(
                kw_priority_expr.desc(),
                save_count_expr.desc(),
                confidence_order.asc(),
                Video.created_at.desc(),
            )
            .offset(offset)
            .limit(limit)
        )

        results = db.execute(query).all()

        saved_video_ids: set[UUID] = set()
        if current_user_id:
            saved_video_ids = set(
                db.scalars(
                    select(SavedVideo.video_id).where(SavedVideo.user_id == current_user_id)
                ).all()
            )

        return [
            {
                "video": {
                    "id": str(video.id),
                    "platform": video.platform,
                    "platform_video_id": video.platform_video_id,
                    "video_url": video.video_url,
                    "title": video.title,
                    "caption": video.caption,
                    "duration_seconds": video.duration_seconds,
                    "thumbnail_url": video.thumbnail_url,
                    "author_name": video.author_name,
                    "created_at": video.created_at,
                    "is_saved": video.id in saved_video_ids,
                },
                "confidence_status": match.confidence_status,
                "evidence_sources": match.evidence_sources,
                "matched_at": match.matched_at,
            }
            for video, match in results
        ]

    @classmethod
    def get_hot_places(
        cls,
        db: Session,
        limit: int = 20,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """
        Thống kê Địa điểm Hot công khai (không cần đăng nhập):
        - video_count: tổng số video review duy nhất của quán.
        - save_count: tổng số người dùng duy nhất đã lưu quán (gộp cả saved_places lẫn saved_videos).
        - hot_score = video_count * 2 + save_count * 3, ưu tiên video mới nhất khi bằng điểm.
        Hỗ trợ offset cho phân trang cuốn chiếu (Infinite Feed).
        """
        import re
        from sqlalchemy import union

        video_stats = (
            select(
                VideoPlaceMatch.place_id.label("place_id"),
                func.count(func.distinct(VideoPlaceMatch.video_id)).label("video_count"),
                func.max(Video.created_at).label("latest_video_at"),
            )
            .join(Video, Video.id == VideoPlaceMatch.video_id)
            .group_by(VideoPlaceMatch.place_id)
            .subquery()
        )

        # Gộp lượt lưu từ cả bảng saved_places và saved_videos (theo từng cặp place_id + user_id duy nhất)
        saved_place_pairs = select(
            SavedPlace.place_id.label("place_id"),
            SavedPlace.user_id.label("user_id"),
        )
        saved_video_pairs = (
            select(
                VideoPlaceMatch.place_id.label("place_id"),
                SavedVideo.user_id.label("user_id"),
            )
            .join(VideoPlaceMatch, VideoPlaceMatch.video_id == SavedVideo.video_id)
        )
        all_saves_union = union(saved_place_pairs, saved_video_pairs).subquery()

        save_stats = (
            select(
                all_saves_union.c.place_id.label("place_id"),
                func.count(func.distinct(all_saves_union.c.user_id)).label("save_count"),
            )
            .group_by(all_saves_union.c.place_id)
            .subquery()
        )

        v_count_expr = func.coalesce(video_stats.c.video_count, 0)
        s_count_expr = func.coalesce(save_stats.c.save_count, 0)
        hot_score_expr = (v_count_expr * 2 + s_count_expr * 3).label("hot_score")

        rows = db.execute(
            select(
                Place,
                v_count_expr.label("video_count"),
                s_count_expr.label("save_count"),
                hot_score_expr,
            )
            .join(video_stats, video_stats.c.place_id == Place.id)
            .outerjoin(save_stats, save_stats.c.place_id == Place.id)
            .where(
                Place.is_active.is_(True),
                Place.latitude.isnot(None),
                Place.longitude.isnot(None),
                video_stats.c.video_count >= 1,
            )
            .order_by(
                hot_score_expr.desc(),
                video_stats.c.latest_video_at.desc().nullslast(),
                Place.created_at.desc(),
            )
            .offset(offset)
            .limit(limit)
        ).all()

        place_ids = [place.id for place, _, _, _ in rows]
        latest_video_map: dict[UUID, Any] = {}
        if place_ids:
            # Dùng DISTINCT ON (place_id) và chỉ chọn các cột nhẹ (tránh kéo transcript nặng về RAM)
            vid_rows = db.execute(
                select(
                    VideoPlaceMatch.place_id,
                    Video.platform_video_id,
                    Video.video_url,
                    Video.author_name,
                    Video.caption,
                    Video.title,
                    Video.thumbnail_url,
                )
                .join(Video, Video.id == VideoPlaceMatch.video_id)
                .where(VideoPlaceMatch.place_id.in_(place_ids))
                .distinct(VideoPlaceMatch.place_id)
                .order_by(VideoPlaceMatch.place_id, Video.created_at.desc())
            ).all()
            for row in vid_rows:
                latest_video_map[row.place_id] = row

        items: list[dict[str, Any]] = []
        for place, v_count, s_count, h_score in rows:
            vid = latest_video_map.get(place.id)
            author = vid.author_name if vid else None
            if not author and vid and vid.video_url:
                m = re.search(r"tiktok\.com/@([a-zA-Z0-9._-]+)", vid.video_url)
                if m:
                    author = m.group(1)

            caption_text = None
            if vid:
                if vid.caption and vid.caption.strip():
                    caption_text = vid.caption.strip()[:180]
                elif vid.title and vid.title.strip() and vid.title.strip() != "Video review ẩm thực":
                    caption_text = vid.title.strip()[:180]

            items.append({
                "id": place.id,
                "name": place.name,
                "address": place.normalized_address or place.address,
                "latitude": place.latitude,
                "longitude": place.longitude,
                "category": place.category or "Quán ăn",
                "description": place.description,
                "video_count": int(v_count or 0),
                "save_count": int(s_count or 0),
                "hot_score": int(h_score or 0),
                "platform_video_id": vid.platform_video_id if vid else None,
                "video_url": vid.video_url if vid else None,
                "author_name": author,
                "video_caption": caption_text,
                "thumbnail_url": vid.thumbnail_url if vid else None,
            })

        return items
