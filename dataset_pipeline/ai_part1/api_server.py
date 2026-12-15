"""FoodSpot AI Part 1 FastAPI Inference Server (port 8002).

Matches the exact POST /api/v1/extract contract expected by Backend AnalysisService
(backend/app/services/analysis_service.py) and mock_ai_server/main.py, while adding:
- Ephemeral TemporaryDirectory processing (deletes .mp4 and frames/ immediately after each request)
- Early-Exit mode: Stage 1 runs GetText + edge-frame OCR without STT; exits early if a clear
  restaurant with an address reaches confidence >= 0.75; otherwise runs Stage 2 (STT + remaining OCR)
- Both `data.restaurant` (top-1, 100% compatible with current Backend) and `data.primary_targets`
  (full multi-target list for Foodtour videos)
- Optional UNKNOWN handoff hook to AI Part 2 via PART2_VISUAL_URL (safe fallback when unset)
- Fast /api/v1/predict-record endpoint for testing directly on pre-extracted JSON records
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
import json
import logging
import os
from pathlib import Path
import shutil
import sys
import tempfile
from time import perf_counter, sleep
from typing import Any, Literal

import cv2
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
import requests

AI_PART1_DIR = Path(__file__).resolve().parent
PIPELINE_DIR = AI_PART1_DIR.parent
for _p in (str(AI_PART1_DIR), str(PIPELINE_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from pipeline import extract_video_id  # noqa: E402
from predict import _load_bundle, predict_from_record  # noqa: E402
from processors.frame_extractor import extract_frames  # noqa: E402
from processors.get_text_processor import scrape_tiktok  # noqa: E402
from processors.ocr_processor import run_ocr_on_frames  # noqa: E402
from processors.stt_processor import transcribe_video  # noqa: E402
from processors.text_normalizer import build_extracted_record  # noqa: E402
from processors.video_downloader import download_video  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger("foodspot_ai_part1_server")

DEFAULT_MODEL_PATH = Path(
    os.getenv("AI_PART1_MODEL_PATH", str(AI_PART1_DIR / "artifacts" / "best_model.joblib"))
)
PART2_VISUAL_URL = (os.getenv("PART2_VISUAL_URL") or "").strip()
PART2_VISUAL_TIMEOUT = float(os.getenv("PART2_VISUAL_TIMEOUT", "30"))
AI_DEVICE = os.getenv("AI_PART1_DEVICE", "cpu")
MAX_CONCURRENCY = max(1, int(os.getenv("AI_MAX_CONCURRENCY", "2")))
STAGE1_MAX_EDGE_FRAMES = max(4, int(os.getenv("AI_STAGE1_MAX_EDGE_FRAMES", "12")))

_JOB_SEMAPHORE = asyncio.Semaphore(MAX_CONCURRENCY)


def _cleanup_orphan_temp_dirs() -> int:
    tmp_base = Path(tempfile.gettempdir())
    removed = 0
    for stale in tmp_base.glob("foodspot_p1_*"):
        if stale.is_dir():
            shutil.rmtree(stale, ignore_errors=True)
            removed += 1
    return removed


@asynccontextmanager
async def lifespan(_app: FastAPI):
    cleaned = _cleanup_orphan_temp_dirs()
    if cleaned:
        logger.info("Cleaned %d stale /tmp/foodspot_p1_* directories on startup", cleaned)
    try:
        bundle = _load_bundle(DEFAULT_MODEL_PATH)
        logger.info(
            "Loaded AI Part 1 model: %s (threshold=%.2f, semantic=%s)",
            bundle.get("model_name"),
            float(bundle.get("threshold", 0.45)),
            bool(bundle.get("uses_semantic", False)),
        )
    except Exception as exc:
        logger.error("Failed to preload model %s: %s", DEFAULT_MODEL_PATH, exc)
    try:
        yield
    finally:
        _cleanup_orphan_temp_dirs()


app = FastAPI(
    title="FoodSpot AI Part 1 Extraction Server",
    description="Multimodal TikTok restaurant extractor (GetText + OCR + STT + RandomForest classifier)",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class ExtractRequest(BaseModel):
    url: str = Field(..., description="Canonical TikTok video URL")
    mode: Literal["early_exit", "full"] = Field(
        default="early_exit",
        description="early_exit skips STT when Stage 1 finds a high-confidence restaurant with address",
    )
    early_exit_confidence: float = Field(
        default=0.75,
        ge=0.45,
        le=0.99,
        description="Minimum probability for Stage 1 early-exit",
    )
    interval_seconds: float = Field(default=3.0, gt=0.0, le=15.0)
    min_scene_diff: float = Field(default=10.0, ge=0.0, le=100.0)
    use_part2_fallback: bool = Field(
        default=True,
        description="Forward UNKNOWN videos to PART2_VISUAL_URL when configured",
    )


class PredictRecordRequest(BaseModel):
    record: dict[str, Any] = Field(..., description="Pre-extracted multimodal record dict")
    comments_text: str | None = Field(default=None, description="Optional comments override")
    source_url: str | None = Field(default=None, description="Optional original TikTok URL")
    use_part2_fallback: bool = Field(default=True)


def _confidence_label(prob: float) -> str:
    if prob >= 0.75:
        return "Cao"
    if prob >= 0.55:
        return "Trung bình"
    return "Thấp"


def _probe_video_meta(video_path: Path) -> tuple[float, float]:
    size_mb = round(video_path.stat().st_size / (1024 * 1024), 2) if video_path.is_file() else 0.0
    duration_sec = 0.0
    cap = cv2.VideoCapture(str(video_path))
    try:
        if cap.isOpened():
            fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
            n_frames = float(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0.0)
            if fps > 0 and n_frames > 0:
                duration_sec = round(n_frames / fps, 1)
    finally:
        cap.release()
    return duration_sec, size_mb


def _format_frames_ocr(ocr_results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    details: list[dict[str, Any]] = []
    for item in ocr_results:
        text = str(item.get("full_text") or item.get("text") or "").strip()
        if not text:
            continue
        details.append(
            {
                "frame_idx": item.get("frame_index", 0),
                "temporal_zone": item.get("zone", "body"),
                "timestamp_sec": item.get("timestamp_seconds", 0.0),
                "final_score": 1.0,
                "image_url": None,
                "ocr_name": None,
                "ocr_address": None,
                "ocr_other": text,
            }
        )
    return details


def _call_part2_visual_handoff(
    *,
    video_url: str,
    video_id: str,
    caption: str,
    unknown_reason: str | None,
    use_part2_fallback: bool,
) -> dict[str, Any]:
    part2_url = (os.getenv("PART2_VISUAL_URL") or PART2_VISUAL_URL).strip()
    if not part2_url or not use_part2_fallback:
        return {
            "enabled": bool(part2_url),
            "triggered": False,
            "url": part2_url or None,
            "status": "disabled",
            "result": None,
            "error": None,
        }

    try:
        resp = requests.post(
            part2_url,
            json={
                "url": video_url,
                "video_id": video_id,
                "caption": caption,
                "part1_status": "UNKNOWN",
                "part1_unknown_reason": unknown_reason,
            },
            timeout=PART2_VISUAL_TIMEOUT,
        )
        resp.raise_for_status()
        body = resp.json()
        return {
            "enabled": True,
            "triggered": True,
            "url": part2_url,
            "status": "completed",
            "result": body,
            "error": None,
        }
    except Exception as exc:
        logger.warning("Part 2 handoff to %s failed (falling back to UNKNOWN): %s", part2_url, exc)
        return {
            "enabled": True,
            "triggered": True,
            "url": part2_url,
            "status": "fallback_error",
            "result": None,
            "error": str(exc),
        }


def _build_api_response(
    *,
    video_id: str,
    source_url: str,
    record: dict[str, Any],
    pred: dict[str, Any],
    stage_used: str,
    mode: str,
    timings: dict[str, Any],
    duration_seconds: float = 0.0,
    file_size_mb: float = 0.0,
    ocr_results: list[dict[str, Any]] | None = None,
    use_part2_fallback: bool = True,
) -> dict[str, Any]:
    primary_targets = pred.get("primary_targets") or []
    mentioned_only = pred.get("mentioned_only") or []
    part1_status = str(pred.get("status") or "UNKNOWN")
    unknown_reason = pred.get("unknown_reason")
    caption = str(record.get("caption_text") or "")
    transcript = str(record.get("stt_transcript") or "").strip() or None

    restaurant: dict[str, Any] | None = None
    if primary_targets:
        top = primary_targets[0]
        src = str(top.get("source_hint") or "MULTIMODAL")
        prob = float(top.get("confidence") or 0.0)
        restaurant = {
            "name": top["place_name"],
            "address": top.get("address") or "",
            "category": "Quán ăn",
            "confidence": prob,
            "confidence_status": _confidence_label(prob),
            "evidence": {
                "name_source": src,
                "address_source": src if top.get("address") else None,
            },
            "evidence_sources": [src],
        }

    handoff: dict[str, Any] = {
        "enabled": bool((os.getenv("PART2_VISUAL_URL") or PART2_VISUAL_URL).strip()),
        "triggered": False,
        "url": (os.getenv("PART2_VISUAL_URL") or PART2_VISUAL_URL).strip() or None,
        "status": "not_needed" if part1_status == "PRIMARY_FOUND" else "disabled",
        "result": None,
        "error": None,
    }

    if part1_status == "UNKNOWN":
        handoff = _call_part2_visual_handoff(
            video_url=source_url,
            video_id=video_id,
            caption=caption,
            unknown_reason=unknown_reason,
            use_part2_fallback=use_part2_fallback,
        )
        part2_res = handoff.get("result")
        if isinstance(part2_res, dict):
            p2_rest = (part2_res.get("data") or {}).get("restaurant") if isinstance(part2_res.get("data"), dict) else part2_res.get("restaurant")
            if isinstance(p2_rest, dict) and p2_rest.get("name"):
                restaurant = p2_rest
                handoff["status"] = "matched"

    platform = "tiktok" if "tiktok" in source_url.lower() else ("youtube" if "youtu" in source_url.lower() else "tiktok")

    return {
        "success": True,
        "status": "SUCCESS",
        "error_message": None,
        "data": {
            "restaurant": restaurant,
            "primary_targets": primary_targets,
            "mentioned_only": mentioned_only,
            "part1_status": part1_status,
            "unknown_reason": unknown_reason,
            "comments_source": pred.get("comments_source"),
            "stage_used": stage_used,
            "part2_visual_handoff": handoff,
            "caption": caption,
            "transcript": transcript,
            "frames_ocr_details": _format_frames_ocr(ocr_results or []),
            "keyframes": [],
            "video": {
                "video_id": video_id,
                "platform": platform,
                "source_url": source_url,
                "duration_seconds": duration_seconds,
                "file_size_mb": file_size_mb,
                "download_url": None,
            },
            "execution_metrics": {
                **timings,
                "mode": mode,
                "stage_used": stage_used,
                "model_name": pred.get("model_name"),
                "threshold": pred.get("threshold"),
            },
        },
    }


def _select_stage1_frames(frames: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Select compact intro/outro edge frames for fast Stage 1 OCR without duplicating work in Stage 2."""
    if len(frames) <= STAGE1_MAX_EDGE_FRAMES:
        return frames, []
    edge_indices = [i for i, fr in enumerate(frames) if fr.get("zone") == "edge"]
    if not edge_indices:
        half = STAGE1_MAX_EDGE_FRAMES // 2
        chosen = list(range(half)) + list(range(len(frames) - half, len(frames)))
    elif len(edge_indices) <= STAGE1_MAX_EDGE_FRAMES:
        chosen = edge_indices
    else:
        half = STAGE1_MAX_EDGE_FRAMES // 2
        chosen = edge_indices[:half] + edge_indices[-half:]
    chosen_set = set(chosen)
    s1 = [fr for i, fr in enumerate(frames) if i in chosen_set]
    s2 = [fr for i, fr in enumerate(frames) if i not in chosen_set]
    return s1, s2


def _run_ocr_subset(subset_frames: list[dict[str, Any]], manifest_path: Path, out_dir: Path) -> list[dict[str, Any]]:
    if not subset_frames:
        return []
    manifest_path.write_text(json.dumps(subset_frames, ensure_ascii=False, indent=2), encoding="utf-8")
    return run_ocr_on_frames(manifest_path=manifest_path, output_dir=out_dir)


def _should_early_exit(pred: dict[str, Any], min_conf: float) -> bool:
    for item in pred.get("primary_targets") or []:
        addr = str(item.get("address") or "").strip()
        prob = float(item.get("confidence") or 0.0)
        if len(addr) >= 5 and prob >= min_conf:
            return True
    return False


def _timed_call(fn, *args, **kwargs):
    t0 = perf_counter()
    res = fn(*args, **kwargs)
    return res, round(perf_counter() - t0, 3)


def _download_video_with_retry(
    *,
    video_url: str,
    output_dir: Path,
    video_id: str,
    attempts: int = 3,
    delay_sec: float = 2.0,
) -> Path:
    last_exc: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            return download_video(video_url=video_url, output_dir=output_dir, video_id=video_id)
        except Exception as exc:
            last_exc = exc
            if attempt < attempts:
                logger.warning(
                    "[%s] Video download attempt %d/%d failed (%s), retrying in %.1fs...",
                    video_id,
                    attempt,
                    attempts,
                    exc,
                    delay_sec,
                )
                sleep(delay_sec)
    assert last_exc is not None
    raise last_exc


def _extract_ephemeral_sync(req: ExtractRequest) -> dict[str, Any]:
    t_total = perf_counter()
    video_id = extract_video_id(req.url)
    errors: dict[str, str] = {}
    timings: dict[str, float | int] = {
        "download_time_sec": 0.0,
        "get_text_time_sec": 0.0,
        "frame_extract_time_sec": 0.0,
        "ocr_stage1_time_sec": 0.0,
        "ocr_stage2_time_sec": 0.0,
        "stt_time_sec": 0.0,
        "inference_time_sec": 0.0,
        "sampled_frames_count": 0,
        "ocr_frames_processed": 0,
    }

    tmp_root = Path(tempfile.mkdtemp(prefix=f"foodspot_p1_{video_id}_"))
    try:
        video_dir = tmp_root / video_id
        video_dir.mkdir(parents=True, exist_ok=True)
        get_text_dir = video_dir / "get_text"
        frames_dir = video_dir / "frames"
        record_path = video_dir / "extracted_record.json"

        get_text_data = None
        stt_result = None
        ocr_results: list[dict[str, Any]] = []

        # Phase 1: Download video + GetText in parallel
        with ThreadPoolExecutor(max_workers=2) as pool:
            dl_fut = pool.submit(
                _timed_call,
                _download_video_with_retry,
                video_url=req.url,
                output_dir=video_dir / "video",
                video_id=video_id,
            )
            gt_fut = pool.submit(_timed_call, scrape_tiktok, req.url, get_text_dir)

            video_path, dl_sec = dl_fut.result()
            timings["download_time_sec"] = dl_sec

            try:
                get_text_data, gt_sec = gt_fut.result()
                timings["get_text_time_sec"] = gt_sec
            except Exception as exc:
                errors["get_text"] = str(exc)
                logger.warning("[%s] GetText failed, continuing: %s", video_id, exc)

        duration_sec, file_size_mb = _probe_video_meta(video_path)

        # Frame extraction (shared between Stage 1 and Stage 2)
        t_fe = perf_counter()
        frames = extract_frames(
            video_path=video_path,
            output_dir=frames_dir,
            interval_seconds=req.interval_seconds,
            min_scene_diff=req.min_scene_diff,
        )
        timings["frame_extract_time_sec"] = round(perf_counter() - t_fe, 3)
        timings["sampled_frames_count"] = len(frames)

        stage_used = "stage2_full"
        pred: dict[str, Any] | None = None
        extracted_record: dict[str, Any] | None = None

        if req.mode == "early_exit":
            s1_frames, s2_frames = _select_stage1_frames(frames)
            t_o1 = perf_counter()
            try:
                ocr_results = _run_ocr_subset(
                    s1_frames,
                    frames_dir / "stage1_manifest.json",
                    video_dir / "ocr_stage1",
                )
            except Exception as exc:
                errors["ocr_stage1"] = str(exc)
                logger.warning("[%s] Stage 1 OCR failed: %s", video_id, exc)
            timings["ocr_stage1_time_sec"] = round(perf_counter() - t_o1, 3)
            timings["ocr_frames_processed"] = len(s1_frames)

            extracted_record = build_extracted_record(
                video_id=video_id,
                video_url=req.url,
                get_text_data=get_text_data,
                stt_result=None,
                ocr_results=ocr_results,
                errors=errors,
            )
            t_inf = perf_counter()
            pred = predict_from_record(
                extracted_record,
                model_path=DEFAULT_MODEL_PATH,
                record_path=record_path,
            )
            timings["inference_time_sec"] = round(perf_counter() - t_inf, 3)

            if _should_early_exit(pred, req.early_exit_confidence):
                stage_used = "stage1_early_exit"
            else:
                # Stage 2: run STT and remaining-frame OCR in parallel
                with ThreadPoolExecutor(max_workers=2) as pool:
                    stt_fut = pool.submit(
                        _timed_call,
                        transcribe_video,
                        video_path=video_path,
                        output_dir=video_dir / "stt",
                        video_id=video_id,
                        device=AI_DEVICE,
                        align=False,
                    )
                    o2_fut = pool.submit(
                        _timed_call,
                        _run_ocr_subset,
                        s2_frames,
                        frames_dir / "stage2_manifest.json",
                        video_dir / "ocr_stage2",
                    )

                    try:
                        stt_result, stt_sec = stt_fut.result()
                        timings["stt_time_sec"] = stt_sec
                    except Exception as exc:
                        errors["stt"] = str(exc)
                        logger.warning("[%s] Stage 2 STT failed: %s", video_id, exc)

                    try:
                        ocr_s2, o2_sec = o2_fut.result()
                        timings["ocr_stage2_time_sec"] = o2_sec
                        ocr_results = sorted(
                            ocr_results + ocr_s2,
                            key=lambda it: float(it.get("timestamp_seconds") or 0.0),
                        )
                        timings["ocr_frames_processed"] = len(frames)
                    except Exception as exc:
                        errors["ocr_stage2"] = str(exc)
                        logger.warning("[%s] Stage 2 OCR failed: %s", video_id, exc)

                extracted_record = build_extracted_record(
                    video_id=video_id,
                    video_url=req.url,
                    get_text_data=get_text_data,
                    stt_result=stt_result,
                    ocr_results=ocr_results,
                    errors=errors,
                )
                t_inf2 = perf_counter()
                pred = predict_from_record(
                    extracted_record,
                    model_path=DEFAULT_MODEL_PATH,
                    record_path=record_path,
                )
                timings["inference_time_sec"] = round(perf_counter() - t_inf2, 3)
                stage_used = "stage2_full"
        else:
            # Full mode: run STT + full OCR in parallel directly
            with ThreadPoolExecutor(max_workers=2) as pool:
                stt_fut = pool.submit(
                    _timed_call,
                    transcribe_video,
                    video_path=video_path,
                    output_dir=video_dir / "stt",
                    video_id=video_id,
                    device=AI_DEVICE,
                    align=False,
                )
                ocr_fut = pool.submit(
                    _timed_call,
                    _run_ocr_subset,
                    frames,
                    frames_dir / "frames_manifest.json",
                    video_dir,
                )

                try:
                    stt_result, stt_sec = stt_fut.result()
                    timings["stt_time_sec"] = stt_sec
                except Exception as exc:
                    errors["stt"] = str(exc)
                    logger.warning("[%s] STT failed: %s", video_id, exc)

                try:
                    ocr_results, o_sec = ocr_fut.result()
                    timings["ocr_stage2_time_sec"] = o_sec
                    timings["ocr_frames_processed"] = len(frames)
                except Exception as exc:
                    errors["ocr"] = str(exc)
                    logger.warning("[%s] OCR failed: %s", video_id, exc)

            extracted_record = build_extracted_record(
                video_id=video_id,
                video_url=req.url,
                get_text_data=get_text_data,
                stt_result=stt_result,
                ocr_results=ocr_results,
                errors=errors,
            )
            t_inf = perf_counter()
            pred = predict_from_record(
                extracted_record,
                model_path=DEFAULT_MODEL_PATH,
                record_path=record_path,
            )
            timings["inference_time_sec"] = round(perf_counter() - t_inf, 3)
            stage_used = "stage2_full"

        timings["total_time_sec"] = round(perf_counter() - t_total, 3)

        response = _build_api_response(
            video_id=video_id,
            source_url=req.url,
            record=extracted_record,
            pred=pred,
            stage_used=stage_used,
            mode=req.mode,
            timings=timings,
            duration_seconds=duration_sec,
            file_size_mb=file_size_mb,
            ocr_results=ocr_results,
            use_part2_fallback=req.use_part2_fallback,
        )
        return response
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)


@app.get("/")
@app.get("/health")
def health_check() -> dict[str, Any]:
    bundle = _load_bundle(DEFAULT_MODEL_PATH)
    part2_url = (os.getenv("PART2_VISUAL_URL") or PART2_VISUAL_URL).strip()
    return {
        "status": "healthy",
        "service": "FoodSpot AI Part 1 Extraction Server",
        "model_loaded": True,
        "model_name": bundle.get("model_name"),
        "threshold": float(bundle.get("threshold", 0.45)),
        "uses_semantic": bool(bundle.get("uses_semantic", False)),
        "part2_visual_enabled": bool(part2_url),
        "endpoints": ["GET /health", "POST /api/v1/extract", "POST /api/v1/predict-record"],
    }


@app.post("/api/v1/extract")
async def extract_endpoint(req: ExtractRequest) -> dict[str, Any]:
    try:
        extract_video_id(req.url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    async with _JOB_SEMAPHORE:
        try:
            return await asyncio.to_thread(_extract_ephemeral_sync, req)
        except HTTPException:
            raise
        except Exception as exc:
            logger.exception("Extraction failed for %s", req.url)
            return {
                "success": False,
                "status": "FAILED",
                "error_message": str(exc),
                "data": None,
            }


@app.post("/api/v1/predict-record")
def predict_record_endpoint(req: PredictRecordRequest) -> dict[str, Any]:
    """Run Part 1 candidate extraction + trained classifier directly on a pre-extracted record."""
    t0 = perf_counter()
    pred = predict_from_record(
        req.record,
        model_path=DEFAULT_MODEL_PATH,
        comments_text=req.comments_text,
    )
    elapsed = round(perf_counter() - t0, 4)
    vid = str(req.record.get("video_id") or "record")
    url = req.source_url or str(req.record.get("video_url") or f"https://www.tiktok.com/@unknown/video/{vid}")
    return _build_api_response(
        video_id=vid,
        source_url=url,
        record=req.record,
        pred=pred,
        stage_used="preextracted_record",
        mode="record",
        timings={"inference_time_sec": elapsed, "total_time_sec": elapsed},
        use_part2_fallback=req.use_part2_fallback,
    )


if __name__ == "__main__":
    import uvicorn

    port = int(os.getenv("AI_PART1_PORT", "8002"))
    uvicorn.run("api_server:app", host="0.0.0.0", port=port, reload=False)
