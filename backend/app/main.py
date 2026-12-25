import asyncio
from contextlib import asynccontextmanager
import logging
import sys

# Configure root logger so INFO logs from services and routers are visible in Docker logs
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
logging.getLogger("app").setLevel(logging.INFO)

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from uuid import UUID

from app.api.v1.router import api_router
from app.core.config import settings
from app.db.session import SessionLocal

logger = logging.getLogger(__name__)


async def background_queue_worker():
    """
    Worker nền điều phối hàng đợi kép (Luồng 3):
    Dùng Redis BLPOP với ưu tiên queue:high_priority trước, sau đó tới queue:low_priority.
    Không giữ DB Session mở suốt thời gian gọi AI Server.
    """
    from app.services.analysis_service import (
        dequeue_next_analysis,
        process_analysis_run_managed,
    )

    logger.info("Khởi động background queue worker cho Food Spot...")
    while True:
        try:
            run_id_str, priority = await dequeue_next_analysis()
            if run_id_str:
                logger.info(f"Worker rút được task {run_id_str} (priority {priority})")
                try:
                    await process_analysis_run_managed(UUID(run_id_str))
                except Exception as ex:
                    logger.exception(f"Lỗi khi worker xử lý task {run_id_str}: {ex}")
            else:
                await asyncio.sleep(0.5)
        except asyncio.CancelledError:
            logger.info("Background queue worker đã dừng.")
            break
        except Exception as e:
            logger.warning(f"Lỗi trong vòng lặp worker: {e}")
            await asyncio.sleep(3.0)


@asynccontextmanager
async def lifespan(app: FastAPI):
    from app.services.analysis_service import (
        close_redis_client,
        recover_stale_processing_runs,
    )

    # Tự động đánh dấu FAILED cho các run bị kẹt PROCESSING quá 10 phút từ lần chạy trước
    try:
        db = SessionLocal()
        try:
            recovered = recover_stale_processing_runs(db, stale_minutes=10)
            if recovered:
                logger.warning(f"Đã thu hồi {recovered} tác vụ PROCESSING quá hạn khi khởi động.")
        finally:
            db.close()
    except Exception as ex:
        logger.warning(f"Không thể kiểm tra tác vụ PROCESSING quá hạn lúc startup: {ex}")

    # Khởi chạy worker chạy nền
    worker_task = asyncio.create_task(background_queue_worker())
    try:
        yield
    finally:
        worker_task.cancel()
        try:
            await worker_task
        except asyncio.CancelledError:
            pass
        await close_redis_client()


app = FastAPI(
    title="Food Spot API",
    description="Backend API for the Food Spot application according to System Specification",
    version="1.0.0",
    lifespan=lifespan,
)

allowed_origins = [
    origin.strip()
    for origin in settings.CORS_ORIGINS.split(",")
    if origin.strip() and origin.strip() != "*"
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health", tags=["Health"])
def health_check():
    return {
        "status": "ok",
        "service": "Food Spot Backend",
        "version": "1.0.0",
    }


app.include_router(api_router, prefix="/api/v1")
