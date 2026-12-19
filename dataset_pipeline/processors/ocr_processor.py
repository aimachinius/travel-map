import importlib.util
import json
import logging
import os
from pathlib import Path
import sys
import threading
from typing import Any

logger = logging.getLogger("foodspot_ocr_service")

_OCR_LOCK = threading.Lock()
_OCR_MODULE: Any = None
_OCR_MODELS: dict[str, tuple[Any, Any]] = {}


def _load_ocr_module():
    global _OCR_MODULE
    if _OCR_MODULE is not None:
        return _OCR_MODULE

    module_dir = Path(__file__).resolve().parents[1] / "modules" / "image_to_text"
    if str(module_dir) not in sys.path:
        sys.path.insert(0, str(module_dir))

    main_path = module_dir / "main.py"
    spec = importlib.util.spec_from_file_location("foodspot_image_to_text_main", main_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load OCR module from {main_path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    _OCR_MODULE = mod
    return mod


def _resolve_device(device: str | None) -> str:
    return (device or os.getenv("AI_PART1_DEVICE", "cpu")).strip().lower()


def _get_ocr_models(device: str | None = None) -> tuple[Any, Any]:
    resolved = _resolve_device(device)
    if resolved not in _OCR_MODELS:
        mod = _load_ocr_module()
        model_dir = Path(__file__).resolve().parents[1] / "modules" / "image_to_text" / "onnx"
        detector = mod.TextDetector(model_dir=str(model_dir), device=resolved)
        recognizer = mod.load_recognizer(device=resolved)
        _OCR_MODELS[resolved] = (detector, recognizer)
        logger.info(
            "OCR models loaded in-process (device=%s, onnx_providers=%s)",
            resolved,
            detector.predictor.get_providers(),
        )
    return _OCR_MODELS[resolved]


def preload_ocr_models(device: str | None = None) -> dict[str, Any]:
    with _OCR_LOCK:
        detector, _ = _get_ocr_models(device=device)
        return {
            "device": _resolve_device(device),
            "onnx_providers": detector.predictor.get_providers(),
        }


def run_ocr_on_frames(
    manifest_path: str | Path,
    output_dir: str | Path,
    device: str | None = None,
    batch_size: int = 24,
) -> list[dict]:
    manifest_path = Path(manifest_path).resolve()
    output_dir = Path(output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    if not manifest_path.is_file():
        raise FileNotFoundError(manifest_path)

    frames = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not frames:
        return []

    mod = _load_ocr_module()
    results: list[dict] = []

    with _OCR_LOCK:
        detector, recognizer = _get_ocr_models(device=device)
        for frame in frames:
            image_path = Path(frame["image_path"])
            text = ""
            if image_path.is_file():
                text = mod.extract_text_from_image(
                    image_path,
                    detector,
                    recognizer,
                    batch_size=batch_size,
                )
            results.append({
                "frame_index": frame["frame_index"],
                "timestamp_seconds": frame["timestamp_seconds"],
                "zone": frame.get("zone", "body"),
                "image_path": str(image_path),
                "ocr_text": text,
                "has_text": bool(text),
            })

    result_path = output_dir / "ocr_results.json"
    result_path.write_text(
        json.dumps(results, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return results
