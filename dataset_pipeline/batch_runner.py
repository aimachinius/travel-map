"""Batch runner and CSV exporter for FoodSpot Part 1 dataset collection.

Supports reading TikTok URLs from:
- Excel workbook (.xlsx) sheet 'Videos' (column 'video_url' & optional 'video_id')
- CSV file (.csv) with column 'video_url'
- Plain text file (.txt) with one URL per line

Exports two Excel-friendly (UTF-8 BOM) CSV files matching the Part 1 template:
- extracted_data.csv  -> matches sheet 'Extracted_Data'
- comments.csv        -> matches sheet 'Comments'
"""

from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
from time import perf_counter
import xml.etree.ElementTree as ET
import zipfile

from pipeline import extract_video_id, run_pipeline

EXTRACTED_DATA_COLUMNS = [
    "video_id",
    "caption_text",
    "stt_transcript",
    "ocr_text_all_frames",
    "stt_status",
    "ocr_status",
    "caption_status",
    "extraction_tool_versions",
    "extraction_notes",
]

COMMENTS_COLUMNS = [
    "comment_id",
    "video_id",
    "parent_comment_id",
    "comment_type",
    "comment_text",
    "created_time_if_available",
    "likes_if_available",
    "location_filter_result",
    "keep_for_annotation",
    "notes",
]


def _load_urls_from_xlsx(xlsx_path: Path) -> list[dict[str, str]]:
    """Read video_url rows from sheet 'Videos' using stdlib zipfile + XML."""
    ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with zipfile.ZipFile(xlsx_path) as zf:
        shared_strings: list[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            ss_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            shared_strings = [
                "".join(si.itertext()) for si in ss_root.findall("s:si", ns)
            ]

        wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
        sheet_target = "xl/worksheets/sheet2.xml"
        for idx, sheet in enumerate(wb_root.findall(".//s:sheet", ns), start=1):
            if (sheet.attrib.get("name") or "").strip().lower() == "videos":
                sheet_target = f"xl/worksheets/sheet{idx}.xml"
                break

        sheet_root = ET.fromstring(zf.read(sheet_target))
        rows: list[list[str]] = []
        for row in sheet_root.findall(".//s:row", ns):
            vals: list[str] = []
            for cell in row.findall("s:c", ns):
                cell_type = cell.attrib.get("t")
                if cell_type == "s":
                    v = cell.find("s:v", ns)
                    vals.append(shared_strings[int(v.text)] if v is not None else "")
                elif cell_type == "inlineStr":
                    vals.append("".join(cell.itertext()))
                else:
                    v = cell.find("s:v", ns)
                    vals.append(v.text if v is not None else "")
            if any(v.strip() for v in vals):
                rows.append(vals)

    if not rows:
        return []

    header = [h.strip().lower() for h in rows[0]]
    url_idx = header.index("video_url") if "video_url" in header else 1
    id_idx = header.index("video_id") if "video_id" in header else 0

    items: list[dict[str, str]] = []
    for row in rows[1:]:
        url = row[url_idx].strip() if url_idx < len(row) else ""
        if not url or "example.com" in url or "tiktok.com" not in url.lower():
            continue
        vid = row[id_idx].strip() if id_idx < len(row) else ""
        items.append({"dataset_video_id": vid, "video_url": url})
    return items


def load_video_list(input_path: Path) -> list[dict[str, str]]:
    suffix = input_path.suffix.lower()
    if suffix == ".xlsx":
        return _load_urls_from_xlsx(input_path)

    if suffix == ".csv":
        items: list[dict[str, str]] = []
        with input_path.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                url = (row.get("video_url") or row.get("url") or "").strip()
                if not url or "example.com" in url:
                    continue
                items.append({
                    "dataset_video_id": (row.get("video_id") or "").strip(),
                    "video_url": url,
                })
        return items

    # Default: plain text file (one URL per line, '#' comments ignored)
    items = []
    for line in input_path.read_text(encoding="utf-8").splitlines():
        url = line.strip()
        if not url or url.startswith("#"):
            continue
        items.append({"dataset_video_id": "", "video_url": url})
    return items


def _format_unix_time(ts: int | float | None) -> str:
    if not ts:
        return ""
    try:
        return datetime.fromtimestamp(float(ts), tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    except Exception:
        return ""


def export_outputs_to_csv(
    output_root: Path,
    export_dir: Path,
    id_map: dict[str, str] | None = None,
) -> tuple[Path, Path]:
    """Aggregate all extracted_record.json & get_text JSONs into template CSVs."""
    export_dir.mkdir(parents=True, exist_ok=True)
    id_map = id_map or {}

    extracted_rows: list[dict[str, str]] = []
    comment_rows: list[dict[str, object]] = []

    for record_path in sorted(output_root.glob("*/extracted_record.json")):
        video_dir = record_path.parent
        rec = json.loads(record_path.read_text(encoding="utf-8"))
        summary_path = video_dir / "pipeline_summary.json"
        summary = (
            json.loads(summary_path.read_text(encoding="utf-8"))
            if summary_path.is_file()
            else {}
        )

        tiktok_id = rec.get("video_id") or video_dir.name
        display_vid = id_map.get(tiktok_id) or tiktok_id
        stt_backend = summary.get("stt_backend", "faster-whisper-int8")
        errors = rec.get("errors") or {}
        notes = "; ".join(f"{k}: {v}" for k, v in errors.items()) if errors else ""

        extracted_rows.append({
            "video_id": display_vid,
            "caption_text": rec.get("caption_text", ""),
            "stt_transcript": rec.get("stt_transcript", ""),
            "ocr_text_all_frames": rec.get("ocr_text_all_frames", ""),
            "stt_status": "DONE" if rec.get("stt_status") == "transcribed" else rec.get("stt_status", ""),
            "ocr_status": rec.get("ocr_status", ""),
            "caption_status": rec.get("caption_status", ""),
            "extraction_tool_versions": f"PhoWhisper-small ({stt_backend}); VietOCR; tiktok_v2",
            "extraction_notes": notes,
        })

        # Export comments from get_text/*_data.json
        get_text_files = sorted(
            (video_dir / "get_text").glob("*_data.json"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if not get_text_files:
            continue

        gt_data = json.loads(get_text_files[0].read_text(encoding="utf-8"))
        filtered_ids = {
            str(c.get("comment_id", ""))
            for c in gt_data.get("filtered_comments", [])
        }

        for c in gt_data.get("raw_comments", []):
            cid = str(c.get("comment_id") or "")
            raw = c.get("raw_data") or {}
            is_loc = cid in filtered_ids
            comment_rows.append({
                "comment_id": cid,
                "video_id": display_vid,
                "parent_comment_id": "",
                "comment_type": "ROOT",
                "comment_text": (c.get("text") or "").strip(),
                "created_time_if_available": _format_unix_time(raw.get("create_time")),
                "likes_if_available": c.get("like_count", raw.get("digg_count", "")),
                "location_filter_result": "LOCATION_RELATED" if is_loc else "UNFILTERED",
                "keep_for_annotation": "YES" if is_loc else "",
                "notes": f"author={c.get('author', '')}" if c.get("author") else "",
            })

        for r in gt_data.get("raw_replies", []):
            cid = str(r.get("comment_id") or "")
            raw = r.get("raw_data") or {}
            comment_rows.append({
                "comment_id": cid,
                "video_id": display_vid,
                "parent_comment_id": str(r.get("parent_comment_id") or ""),
                "comment_type": "REPLY",
                "comment_text": (r.get("text") or "").strip(),
                "created_time_if_available": _format_unix_time(raw.get("create_time")),
                "likes_if_available": r.get("like_count", raw.get("digg_count", "")),
                "location_filter_result": "REPLY",
                "keep_for_annotation": "",
                "notes": f"author={r.get('author', '')}" if r.get("author") else "",
            })

    extracted_csv = export_dir / "extracted_data.csv"
    with extracted_csv.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=EXTRACTED_DATA_COLUMNS)
        writer.writeheader()
        writer.writerows(extracted_rows)

    comments_csv = export_dir / "comments.csv"
    with comments_csv.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=COMMENTS_COLUMNS)
        writer.writeheader()
        writer.writerows(comment_rows)

    print(f"Exported {len(extracted_rows)} videos -> {extracted_csv}")
    print(f"Exported {len(comment_rows)} comments -> {comments_csv}")
    return extracted_csv, comments_csv


def main():
    parser = argparse.ArgumentParser(
        description="Batch runner & CSV exporter for FoodSpot Part 1"
    )
    parser.add_argument(
        "--input",
        type=Path,
        help="Path to .xlsx (sheet Videos), .csv, or .txt containing TikTok URLs",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(__file__).resolve().parent / "outputs",
        help="Output root directory",
    )
    parser.add_argument(
        "--export-dir",
        type=Path,
        default=None,
        help="Directory for exported CSV files (default: <output>/_exports)",
    )
    parser.add_argument("--limit", type=int, default=None, help="Process at most N videos")
    parser.add_argument("--interval", type=float, default=3.0, help="Middle-zone frame interval in seconds")
    parser.add_argument("--min-scene-diff", type=float, default=10.0, help="Frame dedup threshold")
    parser.add_argument("--device", choices=["cpu", "cuda"], default="cpu")
    parser.add_argument("--force", action="store_true", help="Re-run even if output already exists")
    parser.add_argument(
        "--export-only",
        action="store_true",
        help="Only export existing outputs to CSV without running new videos",
    )
    args = parser.parse_args()

    output_root = args.output.resolve()
    export_dir = (args.export_dir or (output_root / "_exports")).resolve()
    id_map: dict[str, str] = {}

    if not args.export_only:
        if not args.input or not args.input.is_file():
            raise SystemExit("Please provide --input <file.xlsx|file.csv|file.txt> or use --export-only")

        items = load_video_list(args.input)
        if args.limit is not None:
            items = items[: args.limit]

        print(f"Loaded {len(items)} video URL(s) from {args.input}")
        report = {"succeeded": [], "skipped": [], "failed": []}
        t_batch = perf_counter()

        for idx, item in enumerate(items, start=1):
            url = item["video_url"]
            try:
                tiktok_id = extract_video_id(url)
            except Exception as exc:
                print(f"[{idx}/{len(items)}] Invalid URL skipped: {url} ({exc})")
                report["failed"].append({"url": url, "error": str(exc)})
                continue

            if item.get("dataset_video_id"):
                id_map[tiktok_id] = item["dataset_video_id"]

            existing_record = output_root / tiktok_id / "extracted_record.json"
            if existing_record.is_file() and not args.force:
                print(f"[{idx}/{len(items)}] Skipping already extracted video: {tiktok_id}")
                report["skipped"].append(tiktok_id)
                continue

            print(f"\n[{idx}/{len(items)}] Running pipeline for {tiktok_id}...")
            try:
                run_pipeline(
                    video_url=url,
                    output_root=output_root,
                    interval_seconds=args.interval,
                    min_scene_diff=args.min_scene_diff,
                    device=args.device,
                )
                report["succeeded"].append(tiktok_id)
            except Exception as exc:
                print(f"[ERROR] Failed {tiktok_id}: {exc}")
                report["failed"].append({"video_id": tiktok_id, "url": url, "error": str(exc)})

        report["total_batch_seconds"] = round(perf_counter() - t_batch, 3)
        report_path = export_dir / "batch_report.json"
        export_dir.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nBatch finished in {report['total_batch_seconds']}s -> {report_path}")

    export_outputs_to_csv(output_root=output_root, export_dir=export_dir, id_map=id_map)


if __name__ == "__main__":
    main()
