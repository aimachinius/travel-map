from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import threading
import time
import urllib.request

PIPELINE_DIR = Path(__file__).resolve().parent
TUNNEL_URL_RE = re.compile(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com")


def _watch_tunnel(proc: subprocess.Popen[str], holder: dict[str, str | None]) -> None:
    if proc.stdout is None:
        return
    for line in proc.stdout:
        match = TUNNEL_URL_RE.search(line)
        if match and not holder.get("url"):
            holder["url"] = match.group(0)
            print("\n" + "=" * 72, flush=True)
            print(f"CLOUDFLARE PUBLIC URL : {holder['url']}", flush=True)
            print(f"HEALTH CHECK          : {holder['url']}/health", flush=True)
            print(f"EXTRACT ENDPOINT      : {holder['url']}/api/v1/extract", flush=True)
            print("=" * 72 + "\n", flush=True)


def _watch_health(port: int, holder: dict[str, str | None]) -> None:
    url = f"http://127.0.0.1:{port}/health"
    for _ in range(180):
        try:
            with urllib.request.urlopen(url, timeout=2) as resp:
                if resp.status == 200:
                    data = json.loads(resp.read().decode("utf-8"))
                    print("\n" + "=" * 72, flush=True)
                    print("AI SERVER READY:", json.dumps(data.get("runtime_models"), ensure_ascii=False), flush=True)
                    if holder.get("url"):
                        print(f"EXTRACT ENDPOINT: {holder['url']}/api/v1/extract", flush=True)
                    print("=" * 72 + "\n", flush=True)
                    return
        except Exception:
            time.sleep(2)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run FoodSpot AI Part 1 Server with live logs and Cloudflare Tunnel")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=int(os.getenv("AI_PART1_PORT", "8002")))
    parser.add_argument("--device", default=os.getenv("AI_PART1_DEVICE", "cuda"))
    parser.add_argument("--concurrency", type=int, default=int(os.getenv("AI_MAX_CONCURRENCY", "2")))
    parser.add_argument("--max-frames", type=int, default=int(os.getenv("AI_STAGE1_MAX_FRAMES", "80")))
    parser.add_argument("--stt-compute-type", default=os.getenv("AI_STT_COMPUTE_TYPE", "int8_float16"))
    parser.add_argument("--cache-dir", default=None)
    parser.add_argument("--no-preload", action="store_true")
    parser.add_argument("--no-tunnel", action="store_true")
    args = parser.parse_args()

    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    env["AI_PART1_DEVICE"] = args.device
    env["AI_PART1_PORT"] = str(args.port)
    env["AI_MAX_CONCURRENCY"] = str(args.concurrency)
    env["AI_STAGE1_MAX_FRAMES"] = str(args.max_frames)
    env["AI_STT_COMPUTE_TYPE"] = args.stt_compute_type
    env["AI_PRELOAD_MODELS"] = "0" if args.no_preload else "1"

    if args.cache_dir:
        cache_root = Path(args.cache_dir)
        hf_dir = cache_root / "hf"
        torch_dir = cache_root / "torch"
        hf_dir.mkdir(parents=True, exist_ok=True)
        torch_dir.mkdir(parents=True, exist_ok=True)
        env["HF_HOME"] = str(hf_dir)
        env["TORCH_HOME"] = str(torch_dir)
        env["PHOWHISPER_CT2_DIR"] = str(hf_dir / "phowhisper-small-ct2")

    tunnel_proc: subprocess.Popen[str] | None = None
    url_holder: dict[str, str | None] = {"url": None}

    if not args.no_tunnel:
        tunnel_proc = subprocess.Popen(
            ["cloudflared", "tunnel", "--url", f"http://127.0.0.1:{args.port}"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        threading.Thread(target=_watch_tunnel, args=(tunnel_proc, url_holder), daemon=True).start()

    threading.Thread(target=_watch_health, args=(args.port, url_holder), daemon=True).start()

    uvicorn_cmd = [
        sys.executable,
        "-m",
        "uvicorn",
        "ai_part1.api_server:app",
        "--host",
        args.host,
        "--port",
        str(args.port),
    ]
    server_proc = subprocess.Popen(uvicorn_cmd, cwd=str(PIPELINE_DIR), env=env)

    def _shutdown(_signum=None, _frame=None):
        for proc in (server_proc, tunnel_proc):
            if proc is not None and proc.poll() is None:
                proc.terminate()

    signal.signal(signal.SIGINT, _shutdown)
    signal.signal(signal.SIGTERM, _shutdown)

    try:
        return server_proc.wait()
    except KeyboardInterrupt:
        _shutdown()
        return 0
    finally:
        for proc in (server_proc, tunnel_proc):
            if proc is not None and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()


if __name__ == "__main__":
    raise SystemExit(main())

