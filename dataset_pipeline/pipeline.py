import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import re
from pathlib import Path
from time import perf_counter

from processors.frame_extractor import extract_frames
from processors.get_text_processor import scrape_tiktok
from processors.ocr_processor import run_ocr_on_frames
from processors.stt_processor import transcribe_video
from processors.text_normalizer import build_extracted_record
from processors.video_downloader import download_video


def extract_video_id(video_url: str) -> str:
    match = re.search(r"/video/(\d+)", video_url)

    if not match:
        raise ValueError(
            "Cannot extract video ID. Please use a canonical TikTok video URL."
        )

    return match.group(1)


def _run_frames_and_ocr(
    video_path: Path,
    video_dir: Path,
    interval_seconds: float,
    min_scene_diff: float,
) -> tuple[list[dict], list[dict], float]:
    t0 = perf_counter()
    frames_dir = video_dir / "frames"
    frames = extract_frames(
        video_path=video_path,
        output_dir=frames_dir,
        interval_seconds=interval_seconds,
        min_scene_diff=min_scene_diff,
    )
    manifest_path = frames_dir / "frames_manifest.json"
    ocr_results = run_ocr_on_frames(
        manifest_path=manifest_path,
        output_dir=video_dir,
    )
    return frames, ocr_results, round(perf_counter() - t0, 3)


DEFAULT_OUTPUT_ROOT = Path(__file__).resolve().parent / "outputs"


def run_pipeline(
    video_url: str,
    output_root: str | Path = DEFAULT_OUTPUT_ROOT,
    interval_seconds: float = 3.0,
    min_scene_diff: float = 10.0,
    device: str = "cpu",
    align: bool = False,
) -> dict:
    total_start = perf_counter()
    video_id = extract_video_id(video_url)
    video_dir = Path(output_root).resolve() / video_id
    video_dir.mkdir(parents=True, exist_ok=True)
    errors: dict[str, str] = {}
    timings: dict[str, float] = {}

    print(f"\nProcessing video: {video_id}")

    get_text_dir = video_dir / "get_text"
    get_text_data = None
    stt_result = None
    frames: list[dict] = []
    ocr_results: list[dict] = []

    with ThreadPoolExecutor(max_workers=3) as executor:
        # Phase 1: Download video and scrape TikTok text in parallel
        print("\n[Phase 1] Downloading video + Extracting TikTok text in parallel...")
        t_dl = perf_counter()
        dl_future = executor.submit(
            download_video,
            video_url=video_url,
            output_dir=video_dir / "video",
            video_id=video_id,
        )
        t_gt = perf_counter()
        gt_future = executor.submit(scrape_tiktok, video_url, get_text_dir)

        video_path = dl_future.result()
        timings["download_seconds"] = round(perf_counter() - t_dl, 3)

        # Phase 2: Once video is ready, run STT and (Frames + OCR) in parallel
        print("\n[Phase 2] Running STT + (Frame extraction & OCR) in parallel...")
        stt_future = executor.submit(
            transcribe_video,
            video_path=video_path,
            output_dir=video_dir / "stt",
            video_id=video_id,
            device=device,
            align=align,
        )
        ocr_future = executor.submit(
            _run_frames_and_ocr,
            video_path,
            video_dir,
            interval_seconds,
            min_scene_diff,
        )

        # Collect GetText result
        try:
            get_text_data = gt_future.result()
            timings["get_text_seconds"] = round(perf_counter() - t_gt, 3)
        except Exception as exc:
            errors["get_text"] = str(exc)
            print(f"[WARN] GetText failed, continuing other modalities: {exc}")

        # Collect STT result
        try:
            stt_result = stt_future.result()
        except Exception as exc:
            errors["stt"] = str(exc)
            print(f"[WARN] STT failed, continuing other modalities: {exc}")

        # Collect Frames + OCR result
        try:
            frames, ocr_results, ocr_sec = ocr_future.result()
            timings["frames_and_ocr_seconds"] = ocr_sec
        except Exception as exc:
            errors["ocr"] = str(exc)
            print(f"[WARN] OCR failed: {exc}")

    # Phase 3: Normalize & save unified Part 1 record
    extracted_record = build_extracted_record(
        video_id=video_id,
        video_url=video_url,
        get_text_data=get_text_data,
        stt_result=stt_result,
        ocr_results=ocr_results,
        errors=errors,
    )
    extracted_path = video_dir / "extracted_record.json"
    extracted_path.write_text(
        json.dumps(extracted_record, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    timings["total_elapsed_seconds"] = round(perf_counter() - total_start, 3)
    manifest_path = video_dir / "frames" / "frames_manifest.json"

    summary = {
        "video_id": video_id,
        "video_url": video_url,
        "video_path": str(video_path),
        "get_text_output_dir": str(get_text_dir),
        "stt_output": str(video_dir / "stt" / "stt_results.json"),
        "frame_manifest": str(manifest_path),
        "ocr_output": str(video_dir / "ocr_results.json"),
        "extracted_record": str(extracted_path),
        "total_frames": len(frames),
        "frames_with_text": sum(
            1 for item in ocr_results if item.get("has_text")
        ),
        "stt_status": (stt_result or {}).get("status", "FAILED"),
        "stt_backend": (stt_result or {}).get("backend", "stt3"),
        "stt_timings_seconds": (stt_result or {}).get("timings_seconds", {}),
        "pipeline_timings_seconds": timings,
        "errors": errors,
    }

    summary_path = video_dir / "pipeline_summary.json"
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print(f"\nPipeline completed: {video_id} in {timings['total_elapsed_seconds']}s")
    print(f"Summary: {summary_path}")
    print(f"Extracted record: {extracted_path}")

    return summary


def main():
    parser = argparse.ArgumentParser(
        description="FoodSpot Part 1 dataset extraction pipeline"
    )
    parser.add_argument("url", help="TikTok video URL")
    parser.add_argument(
        "--output",
        default=str(DEFAULT_OUTPUT_ROOT),
        help="Output root directory",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=3.0,
        help="Middle-zone frame interval in seconds (intro/outro 10s use 1.0s; default: 3.0)",
    )
    parser.add_argument(
        "--min-scene-diff",
        type=float,
        default=10.0,
        help="Minimum grayscale MAD between kept frames (0 disables dedup)",
    )
    parser.add_argument(
        "--device",
        choices=["cpu", "cuda"],
        default="cpu",
        help="STT processing device",
    )
    parser.add_argument(
        "--align",
        action="store_true",
        help="Enable slow word-level alignment (disabled by default for speed)",
    )

    args = parser.parse_args()

    run_pipeline(
        video_url=args.url,
        output_root=args.output,
        interval_seconds=args.interval,
        min_scene_diff=args.min_scene_diff,
        device=args.device,
        align=args.align,
    )


if __name__ == "__main__":
    main()
