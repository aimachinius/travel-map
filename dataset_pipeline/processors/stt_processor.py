import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import threading
from time import perf_counter
from typing import Any

logger = logging.getLogger("foodspot_stt_service")

_STT_LOCK = threading.Lock()
_FASTER_MODEL_CACHE: dict[str, tuple[Any, str, str]] = {}
_LEGACY_MODEL_CACHE: dict[str, object] = {}

DEFAULT_CT2_MODEL_DIR = Path(
    os.environ.get(
        "PHOWHISPER_CT2_DIR",
        "/root/.cache/huggingface/phowhisper-small-ct2",
    )
)
PHOWHISPER_HF_ID = "vinai/PhoWhisper-small"


def _ensure_ct2_phowhisper_model() -> str:
    if (DEFAULT_CT2_MODEL_DIR / "model.bin").is_file():
        return str(DEFAULT_CT2_MODEL_DIR)

    DEFAULT_CT2_MODEL_DIR.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "ct2-transformers-converter",
            "--model",
            PHOWHISPER_HF_ID,
            "--output_dir",
            str(DEFAULT_CT2_MODEL_DIR),
            "--copy_files",
            "tokenizer.json",
            "preprocessor_config.json",
            "--quantization",
            "int8",
            "--force",
        ],
        check=True,
    )
    return str(DEFAULT_CT2_MODEL_DIR)


def _get_faster_whisper_model(device: str = "cpu") -> tuple[Any, str, str]:
    req_device = (device or "cpu").strip().lower()
    if req_device not in _FASTER_MODEL_CACHE:
        from faster_whisper import WhisperModel

        model_source = _ensure_ct2_phowhisper_model()
        cpu_threads = max(2, (os.cpu_count() or 4) // 2)
        env_compute = (os.getenv("AI_STT_COMPUTE_TYPE") or "").strip()

        if req_device == "cuda":
            compute_type = env_compute or "int8_float16"
            try:
                model = WhisperModel(
                    model_source,
                    device="cuda",
                    compute_type=compute_type,
                    cpu_threads=cpu_threads,
                )
                _FASTER_MODEL_CACHE[req_device] = (model, "cuda", compute_type)
                logger.info("Loaded PhoWhisper CTranslate2 on cuda (compute_type=%s)", compute_type)
            except Exception as exc:
                logger.warning("CUDA WhisperModel init failed (%s); falling back to cpu int8", exc)
                model = WhisperModel(
                    model_source,
                    device="cpu",
                    compute_type="int8",
                    cpu_threads=cpu_threads,
                )
                _FASTER_MODEL_CACHE[req_device] = (model, "cpu", "int8")
        else:
            compute_type = env_compute or "int8"
            model = WhisperModel(
                model_source,
                device="cpu",
                compute_type=compute_type,
                cpu_threads=cpu_threads,
            )
            _FASTER_MODEL_CACHE[req_device] = (model, "cpu", compute_type)
            logger.info("Loaded PhoWhisper CTranslate2 on cpu (compute_type=%s)", compute_type)

    return _FASTER_MODEL_CACHE[req_device]


def preload_stt_model(device: str | None = None) -> dict[str, Any]:
    target = (device or os.getenv("AI_PART1_DEVICE", "cpu")).strip().lower()
    with _STT_LOCK:
        _, actual_device, compute_type = _get_faster_whisper_model(device=target)
        return {
            "requested_device": target,
            "actual_device": actual_device,
            "compute_type": compute_type,
        }


def _get_legacy_stt_model(device: str = "cpu"):
    if device not in _LEGACY_MODEL_CACHE:
        module_dir = Path(__file__).resolve().parents[1] / "modules" / "speech_to_text"
        if str(module_dir) not in sys.path:
            sys.path.insert(0, str(module_dir))

        from stt3 import SpeechToTextModel

        _LEGACY_MODEL_CACHE[device] = SpeechToTextModel(device=device)
    return _LEGACY_MODEL_CACHE[device]


def transcribe_video(
    video_path: str | Path,
    output_dir: str | Path,
    video_id: str,
    device: str = "cpu",
    align: bool = False,
) -> dict:
    video_path = Path(video_path).resolve()
    output_dir = Path(output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    if not video_path.is_file():
        raise FileNotFoundError(video_path)

    if align:
        model = _get_legacy_stt_model(device=device)
        result = model.transcribe(
            str(video_path),
            video_id=video_id,
            align=True,
        )
    else:
        with _STT_LOCK:
            t0 = perf_counter()
            model, actual_device, compute_type = _get_faster_whisper_model(device=device)
            load_sec = perf_counter() - t0

            t1 = perf_counter()
            segments_iter, info = model.transcribe(
                str(video_path),
                language="vi",
                beam_size=1,
                best_of=1,
                condition_on_previous_text=False,
                vad_filter=True,
                vad_parameters={"min_silence_duration_ms": 400},
            )
            segment_items: list[dict[str, Any]] = []
            texts: list[str] = []
            for seg in segments_iter:
                seg_text = seg.text.strip()
                if not seg_text:
                    continue
                texts.append(seg_text)
                segment_items.append({
                    "start": round(float(seg.start), 3),
                    "end": round(float(seg.end), 3),
                    "text": seg_text,
                })
            recog_sec = perf_counter() - t1

        full_text = " ".join(texts).strip()
        result = {
            "schema_version": 1,
            "backend": f"faster-whisper-{actual_device}-{compute_type}",
            "device": actual_device,
            "compute_type": compute_type,
            "model_source": str(DEFAULT_CT2_MODEL_DIR) if DEFAULT_CT2_MODEL_DIR.is_dir() else "small",
            "video_id": video_id,
            "source": str(video_path),
            "duration": round(float(getattr(info, "duration", 0.0)), 3),
            "sample_rate": 16000,
            "text": full_text,
            "text_train": " ".join(full_text.split()),
            "segments": segment_items,
            "words": [],
            "status": "transcribed" if full_text else "no_transcript",
            "review_count": 0,
            "alignment_error": None,
            "timings_seconds": {
                "asr_load": round(load_sec, 3),
                "recognition": round(recog_sec, 3),
            },
        }

    result_path = output_dir / "stt_results.json"
    result_path.write_text(
        json.dumps(result, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return result
