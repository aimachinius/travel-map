import json
import os
import subprocess
import sys
from pathlib import Path
from time import perf_counter

_FASTER_MODEL_CACHE: dict[str, object] = {}
_LEGACY_MODEL_CACHE: dict[str, object] = {}

DEFAULT_CT2_MODEL_DIR = Path(
    os.environ.get(
        "PHOWHISPER_CT2_DIR",
        "/root/.cache/huggingface/phowhisper-small-ct2",
    )
)
PHOWHISPER_HF_ID = "vinai/PhoWhisper-small"


def _ensure_ct2_phowhisper_model() -> str:
    """Convert vinai/PhoWhisper-small to CTranslate2 int8 once into cache if missing."""
    if (DEFAULT_CT2_MODEL_DIR / "model.bin").is_file():
        return str(DEFAULT_CT2_MODEL_DIR)

    DEFAULT_CT2_MODEL_DIR.parent.mkdir(parents=True, exist_ok=True)
    print(f"Converting {PHOWHISPER_HF_ID} to CTranslate2 int8 (one-time setup)...")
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


def _get_faster_whisper_model(device: str = "cpu"):
    if device not in _FASTER_MODEL_CACHE:
        from faster_whisper import WhisperModel

        model_source = _ensure_ct2_phowhisper_model()
        compute_type = "float16" if device == "cuda" else "int8"
        # Use half of logical cores so parallel OCR does not thrash CPU threads.
        cpu_threads = max(2, (os.cpu_count() or 4) // 2)
        _FASTER_MODEL_CACHE[device] = WhisperModel(
            model_source,
            device=device,
            compute_type=compute_type,
            cpu_threads=cpu_threads,
        )
    return _FASTER_MODEL_CACHE[device]


def _get_legacy_stt_model(device: str = "cpu"):
    """Load and cache legacy stt3 SpeechToTextModel (used when align=True)."""
    if device not in _LEGACY_MODEL_CACHE:
        module_dir = (
            Path(__file__).resolve().parents[1]
            / "modules"
            / "speech_to_text"
        )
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
        t0 = perf_counter()
        model = _get_faster_whisper_model(device=device)
        load_sec = perf_counter() - t0

        t1 = perf_counter()
        segments, info = model.transcribe(
            str(video_path),
            language="vi",
            beam_size=1,
            best_of=1,
            condition_on_previous_text=False,
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 400},
        )
        texts = [seg.text.strip() for seg in segments if seg.text.strip()]
        recog_sec = perf_counter() - t1

        full_text = " ".join(texts).strip()
        result = {
            "schema_version": 1,
            "backend": "faster-whisper-int8",
            "model_source": str(DEFAULT_CT2_MODEL_DIR) if DEFAULT_CT2_MODEL_DIR.is_dir() else "small",
            "video_id": video_id,
            "source": str(video_path),
            "duration": round(float(getattr(info, "duration", 0.0)), 3),
            "sample_rate": 16000,
            "text": full_text,
            "text_train": " ".join(full_text.split()),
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
