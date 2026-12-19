import json
from pathlib import Path

import cv2
import numpy as np


def compute_adaptive_interval(duration_seconds: float) -> float:
    if duration_seconds <= 60.0:
        return 1.0
    if duration_seconds <= 120.0:
        return 1.5
    return 2.0


def extract_frames(
    video_path: str | Path,
    output_dir: str | Path,
    interval_seconds: float = 3.0,
    max_frames: int | None = None,
    min_scene_diff: float = 10.0,
    edge_seconds: float = 10.0,
    edge_interval_seconds: float = 1.0,
    adaptive: bool = False,
) -> list[dict]:
    video_path = Path(video_path)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    if interval_seconds <= 0 or edge_interval_seconds <= 0:
        raise ValueError("interval_seconds and edge_interval_seconds must be > 0")

    if not video_path.is_file():
        raise FileNotFoundError(video_path)

    for old_frame in output_dir.glob("frame_*.jpg"):
        old_frame.unlink(missing_ok=True)

    capture = cv2.VideoCapture(str(video_path))
    if not capture.isOpened():
        raise RuntimeError(f"Cannot open video: {video_path}")

    frames: list[dict] = []
    fps = capture.get(cv2.CAP_PROP_FPS)
    total_video_frames = int(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0)

    if not fps or fps <= 0:
        capture.release()
        raise RuntimeError("Cannot determine video FPS")

    duration = total_video_frames / fps if total_video_frames > 0 else 0.0
    uniform_step = compute_adaptive_interval(duration) if adaptive else None
    frame_index = 0
    next_capture_time = 0.0
    prev_thumb: np.ndarray | None = None

    try:
        while True:
            if not capture.grab():
                break

            timestamp = frame_index / fps
            if timestamp + 1e-6 >= next_capture_time:
                in_edge = (
                    timestamp <= edge_seconds
                    or (duration > 0 and timestamp >= max(0.0, duration - edge_seconds))
                )
                if uniform_step is not None:
                    step = uniform_step
                else:
                    step = edge_interval_seconds if in_edge else interval_seconds
                next_capture_time = timestamp + step

                success, frame = capture.retrieve()
                if not success or frame is None:
                    frame_index += 1
                    continue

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
                    "sampling_interval": step,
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


def extract_frames_in_windows(
    video_path: str | Path,
    output_dir: str | Path,
    windows: list[tuple[float, float]],
    interval_seconds: float = 0.5,
    min_scene_diff: float = 6.0,
    max_frames: int = 10,
    existing_timestamps: set[float] | None = None,
) -> list[dict]:
    if not windows or max_frames <= 0:
        return []

    video_path = Path(video_path)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    sorted_wins = sorted((max(0.0, s), max(0.0, e)) for s, e in windows if e > s)
    merged: list[list[float]] = []
    for s, e in sorted_wins:
        if merged and s <= merged[-1][1] + 0.5:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    if not merged:
        return []

    capture = cv2.VideoCapture(str(video_path))
    if not capture.isOpened():
        raise RuntimeError(f"Cannot open video: {video_path}")

    fps = capture.get(cv2.CAP_PROP_FPS)
    if not fps or fps <= 0:
        capture.release()
        raise RuntimeError("Cannot determine video FPS")

    existing_ts = sorted(existing_timestamps or set())
    frames: list[dict] = []
    frame_index = 0
    win_idx = 0
    next_capture_time = merged[0][0]
    prev_thumb: np.ndarray | None = None
    max_end = merged[-1][1]

    try:
        while win_idx < len(merged):
            if not capture.grab():
                break

            timestamp = frame_index / fps
            if timestamp > max_end + 1e-3:
                break

            while win_idx < len(merged) and timestamp > merged[win_idx][1] + 1e-6:
                win_idx += 1
                if win_idx < len(merged):
                    next_capture_time = max(next_capture_time, merged[win_idx][0])

            if win_idx >= len(merged):
                break

            cur_start, cur_end = merged[win_idx]
            if cur_start - 1e-6 <= timestamp <= cur_end + 1e-6 and timestamp + 1e-6 >= next_capture_time:
                next_capture_time = timestamp + interval_seconds

                if any(abs(timestamp - ts) < 0.35 for ts in existing_ts):
                    frame_index += 1
                    continue

                success, frame = capture.retrieve()
                if not success or frame is None:
                    frame_index += 1
                    continue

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
                image_path = output_dir / f"micro_{timestamp:09.3f}.jpg"
                if not cv2.imwrite(str(image_path), frame):
                    raise RuntimeError(f"Cannot save micro frame: {image_path}")

                frames.append({
                    "frame_index": frame_index,
                    "timestamp_seconds": round(timestamp, 3),
                    "image_path": str(image_path.resolve()),
                    "zone": "micro_stt",
                })
                existing_ts.append(timestamp)

                if len(frames) >= max_frames:
                    break

            frame_index += 1
    finally:
        capture.release()

    return frames
