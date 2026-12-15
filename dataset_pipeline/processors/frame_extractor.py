import json
from pathlib import Path

import cv2
import numpy as np


def extract_frames(
    video_path: str | Path,
    output_dir: str | Path,
    interval_seconds: float = 3.0,
    max_frames: int | None = None,
    min_scene_diff: float = 10.0,
    edge_seconds: float = 10.0,
    edge_interval_seconds: float = 1.0,
) -> list[dict]:
    """Extract frames densely at intro/outro (1s) and sparsely in the middle (3s),
    skipping near-duplicate consecutive frames.
    """
    video_path = Path(video_path)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    if interval_seconds <= 0 or edge_interval_seconds <= 0:
        raise ValueError("interval_seconds and edge_interval_seconds must be > 0")

    if not video_path.is_file():
        raise FileNotFoundError(video_path)

    # Clear stale frames from previous runs so OCR only processes current manifest.
    for old_frame in output_dir.glob("frame_*.jpg"):
        old_frame.unlink(missing_ok=True)

    capture = cv2.VideoCapture(str(video_path))
    if not capture.isOpened():
        raise RuntimeError(f"Cannot open video: {video_path}")

    frames = []
    fps = capture.get(cv2.CAP_PROP_FPS)
    total_video_frames = int(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0)

    if not fps or fps <= 0:
        capture.release()
        raise RuntimeError("Cannot determine video FPS")

    duration = total_video_frames / fps if total_video_frames > 0 else 0.0
    frame_index = 0
    next_capture_time = 0.0
    prev_thumb: np.ndarray | None = None

    try:
        while True:
            success, frame = capture.read()
            if not success:
                break

            timestamp = frame_index / fps
            if timestamp + 1e-6 >= next_capture_time:
                in_edge = (
                    timestamp <= edge_seconds
                    or (duration > 0 and timestamp >= max(0.0, duration - edge_seconds))
                )
                step = edge_interval_seconds if in_edge else interval_seconds
                next_capture_time = timestamp + step

                thumb = cv2.resize(
                    cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY),
                    (64, 64),
                ).astype(np.float32)

                if prev_thumb is not None and min_scene_diff > 0:
                    diff = float(np.mean(np.abs(thumb - prev_thumb)))
                    if diff < min_scene_diff:
                        frame_index += 1
                        continue

                prev_thumb = thumb
                image_path = output_dir / f"frame_{timestamp:09.3f}.jpg"

                if not cv2.imwrite(str(image_path), frame):
                    raise RuntimeError(f"Cannot save frame: {image_path}")

                frames.append({
                    "frame_index": frame_index,
                    "timestamp_seconds": round(timestamp, 3),
                    "image_path": str(image_path.resolve()),
                    "zone": "edge" if in_edge else "middle",
                })

                if max_frames is not None and len(frames) >= max_frames:
                    break

            frame_index += 1
    finally:
        capture.release()

    manifest_path = output_dir / "frames_manifest.json"
    manifest_path.write_text(
        json.dumps(frames, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    return frames
