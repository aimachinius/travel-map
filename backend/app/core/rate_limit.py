import logging
from typing import Callable

import redis.asyncio as aioredis
from fastapi import Depends, HTTPException, Request, status

from app.api.deps import get_optional_current_user
from app.core.config import settings
from app.models.user import User

logger = logging.getLogger(__name__)

_REDIS_CLIENT: aioredis.Redis | None = None


def _get_redis_client() -> aioredis.Redis:
    global _REDIS_CLIENT
    if _REDIS_CLIENT is None:
        _REDIS_CLIENT = aioredis.from_url(
            settings.REDIS_URL,
            encoding="utf-8",
            decode_responses=True,
            socket_connect_timeout=1.5,
            socket_timeout=1.5,
        )
    return _REDIS_CLIENT


def _extract_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        first_ip = forwarded.split(",")[0].strip()
        if first_ip:
            return first_ip
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


async def _enforce_limit(bucket: str, identity: str, max_requests: int, window_seconds: int) -> None:
    redis_key = f"rl:{bucket}:{identity}"
    try:
        client = _get_redis_client()
        current_count = await client.incr(redis_key)
        if current_count == 1:
            await client.expire(redis_key, window_seconds)
        if current_count > max_requests:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Bạn thao tác quá nhanh. Vui lòng thử lại sau {window_seconds} giây.",
            )
    except HTTPException:
        raise
    except Exception as exc:
        # Fail-open để lỗi Redis thoáng qua không làm gián đoạn API khi demo
        logger.warning(f"[RateLimit fail-open] Redis error on {redis_key}: {exc}")


def rate_limit(
    bucket: str,
    max_requests: int,
    window_seconds: int = 60,
    by_user: bool = False,
) -> Callable:
    """
    Fail-open Redis rate limiter (INCR + EXPIRE).
    Tách riêng signature IP vs User để không sinh query param thừa trong FastAPI OpenAPI.
    """
    if by_user:
        async def _dep_by_user(
            request: Request,
            current_user: User | None = Depends(get_optional_current_user),
        ) -> None:
            identity = (
                f"user:{current_user.id}"
                if current_user is not None
                else f"ip:{_extract_client_ip(request)}"
            )
            await _enforce_limit(bucket, identity, max_requests, window_seconds)

        return _dep_by_user

    async def _dep_by_ip(request: Request) -> None:
        identity = f"ip:{_extract_client_ip(request)}"
        await _enforce_limit(bucket, identity, max_requests, window_seconds)

    return _dep_by_ip
