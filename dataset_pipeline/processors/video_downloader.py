from pathlib import Path

import yt_dlp


def download_video(
    video_url: str,
    output_dir: str | Path,
    video_id: str,
) -> Path:
    output_dir = Path(output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    # Reuse already downloaded video file if present and non-empty.
    existing = [
        path
        for path in output_dir.glob(f"{video_id}.*")
        if path.suffix.lower() in {".mp4", ".mkv", ".webm", ".mov"}
        and path.stat().st_size > 0
    ]
    if existing:
        print(f"Reusing cached video: {existing[0]}")
        return existing[0]

    options = {
        "format": "best[ext=mp4]/best",
        "outtmpl": str(output_dir / f"{video_id}.%(ext)s"),
        "merge_output_format": "mp4",
        "noplaylist": True,
        "quiet": False,
        "no_warnings": False,
    }

    with yt_dlp.YoutubeDL(options) as downloader:
        downloader.download([video_url])

    video_files = [
        path
        for path in output_dir.glob(f"{video_id}.*")
        if path.suffix.lower() in {".mp4", ".mkv", ".webm", ".mov"}
    ]

    if not video_files:
        raise FileNotFoundError(
            f"Downloaded video not found for {video_id}"
        )

    return video_files[0]
