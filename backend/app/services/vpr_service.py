"""
Client tích hợp Dịch vụ AI VPR (Module 2 — Open-Set Visual Place Recognition).

Đặc tả kết nối:
- Giao tiếp hoàn toàn từ Food Spot Backend sang VPR Server (`settings.VPR_SERVICE_URL`).
- Tự động đính kèm header `ngrok-skip-browser-warning: true` cho các domain ngrok.
- Vận hành suy giảm an toàn (Graceful Degradation): nếu `VPR_SERVICE_URL` để trống hoặc
  server Colab đang tắt/timeout, luồng phân tích Module 1 vẫn hoạt động độc lập.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)

MAX_VPR_UPLOAD_BYTES = 100 * 1024 * 1024  # 100 MB (theo đặc tả VPR Server)
ALLOWED_VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm", ".avi"}
ALLOWED_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}


class VprServiceError(Exception):
    """Lỗi có mã HTTP rõ ràng khi gọi trực tiếp VPR Server (dùng cho Visual Search)."""

    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


class VprService:
    @classmethod
    def get_base_url(cls) -> str:
        return (settings.VPR_SERVICE_URL or "").strip().rstrip("/")

    @classmethod
    def is_configured(cls) -> bool:
        base = cls.get_base_url()
        return base.startswith("http://") or base.startswith("https://")

    @classmethod
    def _headers(cls) -> dict[str, str]:
        return {"ngrok-skip-browser-warning": "true"}

    @classmethod
    def validate_extension(cls, filename: str | None, kind: str) -> str:
        ext = Path(filename or "").suffix.lower()
        allowed = ALLOWED_VIDEO_EXTENSIONS if kind == "video" else ALLOWED_IMAGE_EXTENSIONS
        if ext not in allowed:
            allowed_str = ", ".join(sorted(allowed))
            raise VprServiceError(
                400,
                f"Định dạng tệp '{ext or '(không có đuôi)'}' không được hỗ trợ. Chấp nhận: {allowed_str}.",
            )
        return ext

    @classmethod
    def try_parse_uuid(cls, raw_id: str | None) -> UUID | None:
        if not raw_id:
            return None
        try:
            return UUID(str(raw_id).strip())
        except (ValueError, TypeError):
            return None

    @classmethod
    async def query_by_url(
        cls,
        url: str,
        top_m: int = 15,
        video_id: str | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> dict[str, Any] | None:
        """
        Gọi `POST /api/v1/query/sync` bằng URL video TikTok (chạy song song với Module 1).
        Trả về dict kết quả VPR, hoặc `None` nếu VPR chưa cấu hình / lỗi mạng / timeout (graceful degradation).
        """
        if not cls.is_configured():
            return None

        endpoint = f"{cls.get_base_url()}/api/v1/query/sync"
        form_data: dict[str, str] = {
            "url": url,
            "top_m": str(top_m),
            "enroll_if_new": "false",
        }
        if video_id:
            form_data["video_id"] = str(video_id)

        should_close = False
        if client is None:
            client = httpx.AsyncClient(timeout=float(settings.VPR_TIMEOUT_SECONDS))
            should_close = True

        try:
            resp = await client.post(endpoint, data=form_data, headers=cls._headers())
            if resp.status_code != 200:
                logger.warning(
                    "VPR query_by_url trả về HTTP %s cho %s: %s",
                    resp.status_code,
                    url,
                    resp.text[:250],
                )
                return None
            payload = resp.json()
            if isinstance(payload, dict) and payload.get("decision") in ("MATCHED", "NEW_PLACE"):
                return payload
            logger.warning("VPR query_by_url phản hồi JSON không đúng chuẩn: %s", str(payload)[:200])
            return None
        except Exception as exc:
            logger.warning("VPR query_by_url thất bại (suy giảm an toàn về Module 1): %s", exc)
            return None
        finally:
            if should_close:
                await client.aclose()

    @classmethod
    async def query_by_media(
        cls,
        video_file: tuple[str, bytes, str] | None = None,
        image_files: list[tuple[str, bytes, str]] | None = None,
        top_m: int = 15,
    ) -> dict[str, Any]:
        """
        Gọi `POST /api/v1/query/sync` bằng 1 tệp video hoặc 1..N tệp ảnh (luồng Visual Search).
        Ném `VprServiceError` với thông báo thân thiện nếu chưa cấu hình hoặc lỗi từ VPR Server.
        """
        if not cls.is_configured():
            raise VprServiceError(
                503,
                "Tính năng tìm bằng hình ảnh tạm thời chưa sẵn sàng. Thử lại sau ít phút.",
            )

        if video_file and image_files:
            raise VprServiceError(400, "Vui lòng chỉ tải lên 1 tệp video HOẶC các tệp ảnh, không trộn cả hai.")
        if not video_file and not image_files:
            raise VprServiceError(400, "Vui lòng chọn ít nhất 1 tệp ảnh hoặc 1 tệp video.")

        multipart_files: list[tuple[str, tuple[str, bytes, str]]] = []
        if video_file:
            multipart_files.append(("file", video_file))
        elif image_files:
            for img_tuple in image_files:
                multipart_files.append(("images", img_tuple))

        endpoint = f"{cls.get_base_url()}/api/v1/query/sync"
        form_data = {
            "top_m": str(top_m),
            "enroll_if_new": "false",
        }

        try:
            async with httpx.AsyncClient(timeout=float(settings.VPR_TIMEOUT_SECONDS)) as client:
                resp = await client.post(
                    endpoint,
                    data=form_data,
                    files=multipart_files,
                    headers=cls._headers(),
                )
        except httpx.TimeoutException as exc:
            logger.warning("VPR visual-search timeout sau %ss: %s", settings.VPR_TIMEOUT_SECONDS, exc)
            raise VprServiceError(
                504,
                "Tìm kiếm mất quá nhiều thời gian. Vui lòng thử lại sau.",
            ) from exc
        except httpx.HTTPError as exc:
            logger.warning("Không thể kết nối VPR Server: %s", exc)
            raise VprServiceError(
                502,
                "Tính năng tìm bằng hình ảnh tạm thời gián đoạn. Thử lại sau ít phút.",
            ) from exc

        if resp.status_code == 200:
            payload = resp.json()
            if isinstance(payload, dict) and payload.get("decision") in ("MATCHED", "NEW_PLACE"):
                return payload
            raise VprServiceError(502, "Phản hồi từ máy chủ AI Module 2 không đúng định dạng.")

        if resp.status_code == 413:
            raise VprServiceError(413, "Tổng dung lượng tệp tải lên vượt quá giới hạn 100 MB.")
        if resp.status_code == 422:
            raise VprServiceError(422, "Tệp ảnh hoặc video không thể giải mã. Vui lòng chọn tệp khác.")
        if resp.status_code == 400:
            raise VprServiceError(400, "Định dạng hoặc dữ liệu tải lên không hợp lệ.")

        logger.warning("VPR visual-search lỗi HTTP %s: %s", resp.status_code, resp.text[:250])
        raise VprServiceError(
            502,
            f"Máy chủ AI Module 2 trả về lỗi HTTP {resp.status_code}. Vui lòng thử lại sau.",
        )

    @classmethod
    async def enroll_async(
        cls,
        url: str,
        group_id: str,
        video_id: str | None = None,
        venue_name: str | None = None,
        address: str | None = None,
    ) -> bool:
        """
        Gọi ngầm `POST /api/v1/enroll` (202 Accepted) khi Module 1 tìm ra quán mới
        còn Module 2 trả về `NEW_PLACE`. Không bao giờ ném ngoại lệ làm gián đoạn luồng chính.
        """
        if not cls.is_configured():
            return False

        endpoint = f"{cls.get_base_url()}/api/v1/enroll"
        form_data: dict[str, str] = {
            "url": url,
            "group_id": str(group_id),
        }
        if video_id:
            form_data["video_id"] = str(video_id)
        if venue_name:
            form_data["venue_name"] = venue_name.strip()
        if address:
            form_data["address"] = address.strip()

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(endpoint, data=form_data, headers=cls._headers())
            if resp.status_code in (200, 202):
                logger.info(
                    "Đã kích hoạt nạp ngầm VPR /enroll cho group_id=%s (%s): HTTP %s",
                    group_id,
                    venue_name,
                    resp.status_code,
                )
                return True
            logger.warning(
                "VPR /enroll trả về HTTP %s cho group_id=%s: %s",
                resp.status_code,
                group_id,
                resp.text[:200],
            )
            return False
        except Exception as exc:
            logger.warning("Không thể gọi ngầm VPR /enroll cho group_id=%s: %s", group_id, exc)
            return False
