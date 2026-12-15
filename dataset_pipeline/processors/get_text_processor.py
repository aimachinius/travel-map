import json
import subprocess
import sys
from pathlib import Path


def scrape_tiktok(
    video_url: str,
    output_dir: str | Path,
) -> dict:
    output_dir = Path(output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    module_dir = (
        Path(__file__).resolve().parents[1]
        / "modules"
        / "get_text"
    )
    script_path = module_dir / "tiktok_v2.py"

    if not script_path.is_file():
        raise FileNotFoundError(script_path)

    command = [
        sys.executable,
        str(script_path),
        video_url,
        "--output",
        str(output_dir),
    ]

    subprocess.run(command, check=True)

    result_files = sorted(
        output_dir.glob("*_data.json"),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )

    if not result_files:
        raise FileNotFoundError(
            f"GetText output not found in {output_dir}"
        )

    return json.loads(
        result_files[0].read_text(encoding="utf-8")
    )
