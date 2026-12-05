import json
import os
import subprocess
import sys
from pathlib import Path


def run_ocr_on_frames(
    manifest_path: str | Path,
    output_dir: str | Path,
) -> list[dict]:
    manifest_path = Path(manifest_path).resolve()
    output_dir = Path(output_dir).resolve()

    if not manifest_path.is_file():
        raise FileNotFoundError(manifest_path)

    frames = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not frames:
        raise ValueError("Frame manifest is empty")

    image_dir = Path(frames[0]["image_path"]).parent
    ocr_dir = output_dir / "ocr"
    ocr_dir.mkdir(parents=True, exist_ok=True)

    module_dir = (
        Path(__file__).resolve().parents[1]
        / "modules"
        / "image_to_text"
    )
    main_script = module_dir / "main.py"
    model_dir = module_dir / "onnx"

    command = [
        sys.executable,
        str(main_script),
        "--input",
        str(image_dir),
        "--output",
        str(ocr_dir),
        "--model_dir",
        str(model_dir),
    ]

    env = os.environ.copy()
    half_threads = str(max(2, (os.cpu_count() or 4) // 2))
    env.setdefault("OMP_NUM_THREADS", half_threads)
    env.setdefault("MKL_NUM_THREADS", half_threads)

    subprocess.run(command, check=True, env=env)

    results = []

    for frame in frames:
        image_path = Path(frame["image_path"])
        text_path = ocr_dir / f"{image_path.stem}_full.txt"

        text = ""
        if text_path.is_file():
            text = text_path.read_text(encoding="utf-8").strip()

        results.append({
            "frame_index": frame["frame_index"],
            "timestamp_seconds": frame["timestamp_seconds"],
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
