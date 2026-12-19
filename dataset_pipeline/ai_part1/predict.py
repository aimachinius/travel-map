"""End-to-end Part 1 Inference (Step 1 Candidate Extraction -> Step 2 Trained Classifier).

Takes an extracted_record.json (from dataset_pipeline) and outputs:
- status: PRIMARY_FOUND | UNKNOWN
- unknown_reason: None | "no_candidates" | "below_threshold"
- comments_source: where comments text was loaded from
- primary_targets: list of predicted TARGET places with raw (uncalibrated) model probabilities
- mentioned_only: list of filtered NON-TARGET distractors
"""

from __future__ import annotations

import argparse
import json
from difflib import SequenceMatcher
from pathlib import Path
import re

import joblib
import numpy as np

from candidate_extractor import (
    _HAS_VENUE_WORD,
    _house_token,
    _is_generic_area,
    _is_similar,
    _is_valid_address,
    _street_core,
    extract_candidates,
)
from features import CandidateSample, extract_semantic_features, extract_structured_features, strip_accents_lower

_MODEL_CACHE: dict[Path, dict] = {}
_SOURCE_TRUST = {"POI": 5, "CAPTION": 4, "OCR": 3, "STT": 2, "COMMENT": 1}


def is_concrete_address(address: str) -> bool:
    addr = (address or "").strip()
    if len(addr) < 6 or _is_generic_area(addr):
        return False
    return _is_valid_address(addr, addr)


def is_same_concrete_address(a: str, b: str) -> bool:
    if not is_concrete_address(a) or not is_concrete_address(b):
        return False
    sa, sb = _street_core(a), _street_core(b)
    ha, hb = _house_token(a), _house_token(b)
    if ha and hb and len(sa) >= 5 and len(sb) >= 5:
        if SequenceMatcher(None, sa, sb).ratio() < 0.84:
            return False
        if ha == hb:
            return True
        if len(ha) == len(hb) and sum(c1 != c2 for c1, c2 in zip(ha, hb)) <= 1 and ("/" in ha or len(ha) >= 3):
            return True
        return False
    if (ha and hb and ha != hb) or (len(sa) >= 5 and len(sb) >= 5 and SequenceMatcher(None, sa, sb).ratio() < 0.84):
        return False
    return _is_similar(a, b, threshold=0.84)


def _target_name_rank(entry: dict) -> tuple[int, int, int, float]:
    name = str(entry.get("place_name") or "").strip()
    addr = str(entry.get("address") or "").strip()
    pn, pa = strip_accents_lower(name), strip_accents_lower(addr)
    is_addr_only = 1 if (addr and (not name or pn == pa or pn in pa)) else 0
    src_rank = _SOURCE_TRUST.get(str(entry.get("source_hint") or "").upper(), 0)
    has_venue = 1 if _HAS_VENUE_WORD.search(name) else 0
    return (1 - is_addr_only, src_rank, has_venue, float(entry.get("confidence") or 0.0))


def deduplicate_targets_nms(targets: list[dict]) -> list[dict]:
    if len(targets) <= 1:
        return targets

    groups: list[list[dict]] = []
    for item in targets:
        addr = str(item.get("address") or "").strip()
        if not is_concrete_address(addr):
            groups.append([item])
            continue

        placed = False
        for grp in groups:
            rep_addr = str(grp[0].get("address") or "").strip()
            if is_same_concrete_address(addr, rep_addr):
                grp.append(item)
                placed = True
                break
        if not placed:
            groups.append([item])

    deduped: list[dict] = []
    for grp in groups:
        if len(grp) == 1:
            deduped.append(grp[0])
            continue
        best_conf = max(float(it.get("confidence") or 0.0) for it in grp)
        best_name_entry = max(grp, key=_target_name_rank)
        best_addr_entry = max(
            grp,
            key=lambda it: (
                _SOURCE_TRUST.get(str(it.get("source_hint") or "").upper(), 0),
                len(str(it.get("address") or "").strip()),
            ),
        )
        merged = dict(best_name_entry)
        merged["address"] = best_addr_entry.get("address") or merged.get("address") or ""
        merged["confidence"] = round(best_conf, 4)
        deduped.append(merged)

    deduped.sort(key=lambda it: float(it.get("confidence") or 0.0), reverse=True)
    return deduped


def _load_bundle(model_path: Path) -> dict:
    key = model_path.resolve()
    if key not in _MODEL_CACHE:
        _MODEL_CACHE[key] = joblib.load(key)
    return _MODEL_CACHE[key]


def _flatten_comment_items(items: object, max_comments: int = 100) -> str:
    if isinstance(items, str):
        return items.strip()
    if not isinstance(items, list):
        return ""
    dict_items = [x for x in items if isinstance(x, dict)]
    if dict_items and any("like_count" in x for x in dict_items):
        dict_items.sort(key=lambda x: int(x.get("like_count") or 0), reverse=True)
        lines = [str(x.get("text") or "").strip() for x in dict_items]
    else:
        lines = [
            str(x.get("text") if isinstance(x, dict) else x or "").strip()
            for x in items
        ]
    lines = [ln for ln in lines if ln]
    return "\n".join(lines[:max_comments])


def load_comments_for_record(
    record: dict,
    *,
    record_path: Path | None = None,
    comments_file: Path | None = None,
    max_comments: int = 100,
) -> tuple[str, str]:
    """Resolve comments text consistently across inline records, files, and pipeline outputs."""
    if comments_file is not None:
        if comments_file.suffix.lower() == ".json":
            payload = json.loads(comments_file.read_text(encoding="utf-8"))
            if isinstance(payload, dict):
                for key in ("filtered_comments", "comments", "raw_comments"):
                    txt = _flatten_comment_items(payload.get(key), max_comments=max_comments)
                    if txt:
                        return txt, f"comments_file:{comments_file.name}"
                return "", f"comments_file:{comments_file.name}"
            return _flatten_comment_items(payload, max_comments=max_comments), f"comments_file:{comments_file.name}"
        return comments_file.read_text(encoding="utf-8").strip(), f"comments_file:{comments_file.name}"

    for key in ("comments_text", "top_comments", "filtered_comments", "raw_comments"):
        txt = _flatten_comment_items(record.get(key), max_comments=max_comments)
        if txt:
            return txt, f"record.{key}"

    if record_path is not None:
        gt_dir = record_path.resolve().parent / "get_text"
        if gt_dir.is_dir():
            vid = str(record.get("video_id") or "").strip()
            candidates: list[Path] = []
            if vid:
                exact = gt_dir / f"{vid}_data.json"
                if exact.is_file():
                    candidates.append(exact)
            candidates.extend(p for p in sorted(gt_dir.glob("*_data.json")) if p not in candidates)
            for gt_json in candidates:
                payload = json.loads(gt_json.read_text(encoding="utf-8"))
                if not isinstance(payload, dict):
                    continue
                fc = _flatten_comment_items(payload.get("filtered_comments"), max_comments=max_comments)
                if fc:
                    return fc, f"get_text:{gt_json.name}:filtered_comments"
                raw_all = list(payload.get("raw_comments") or []) + list(payload.get("raw_replies") or [])
                rc = _flatten_comment_items(raw_all, max_comments=max_comments)
                if rc:
                    return rc, f"get_text:{gt_json.name}:raw_comments"

    return "", "none"


def predict_from_record(
    record: dict,
    *,
    model_path: Path = Path(__file__).resolve().parent / "artifacts" / "best_model.joblib",
    comments_text: str | None = None,
    record_path: Path | None = None,
    comments_file: Path | None = None,
    max_candidates: int = 20,
) -> dict:
    bundle = _load_bundle(model_path)
    clf = bundle["model"]
    threshold = float(bundle["threshold"])
    uses_semantic = bool(bundle["uses_semantic"])

    if comments_text is None:
        resolved_comments, comments_source = load_comments_for_record(
            record,
            record_path=record_path,
            comments_file=comments_file,
        )
    else:
        resolved_comments = comments_text
        comments_source = "explicit" if comments_text.strip() else "explicit_empty"

    cap_full = str(record.get("caption_text") or "")
    places_gt = record.get("places_from_get_text") or []
    poi_entries = []
    for p in places_gt:
        if isinstance(p, dict):
            nm = str(p.get("name") or "").strip()
            ad = str(p.get("address") or "").strip()
            if nm:
                poi_entries.append(f"{nm} ({ad})" if ad else nm)
        elif str(p).strip():
            poi_entries.append(str(p).strip())
    poi_text = " | ".join(poi_entries)
    if not poi_text:
        m_poi = re.search(r"\[TikTok POI:\s*([^\]]+)\]", cap_full)
        poi_text = m_poi.group(1).strip() if m_poi else ""
    cap_clean = re.sub(r"\[TikTok POI:[^\]]+\]\s*", "", cap_full).strip()

    stt = str(record.get("stt_transcript") or "")
    ocr = str(record.get("ocr_text_all_frames") or "")

    candidates = extract_candidates(
        caption=cap_clean,
        poi_text=poi_text,
        stt=stt,
        ocr=ocr,
        comments=resolved_comments,
        max_candidates=max_candidates,
    )
    if not candidates:
        return {
            "video_id": record.get("video_id"),
            "status": "UNKNOWN",
            "unknown_reason": "no_candidates",
            "comments_source": comments_source,
            "model_name": bundle["model_name"],
            "threshold": threshold,
            "primary_targets": [],
            "mentioned_only": [],
        }

    samples = [
        CandidateSample(
            video_id=str(record.get("video_id") or ""),
            place_name=c.place_name,
            address=c.address,
            role="UNKNOWN",
            label=0,
            review_status="INFERENCE",
            caption=cap_clean,
            poi_text=poi_text,
            stt=stt,
            ocr=ocr,
            comments=resolved_comments,
        )
        for c in candidates
    ]

    X = extract_structured_features(samples)
    if uses_semantic:
        X = np.hstack([X, extract_semantic_features(samples)])

    probs = clf.predict_proba(X)[:, 1]

    primary_targets = []
    mentioned_only = []
    for cand, prob in sorted(zip(candidates, probs), key=lambda t: float(t[1]), reverse=True):
        entry = {
            "place_name": cand.place_name,
            "address": cand.address,
            "confidence": round(float(prob), 4),
            "source_hint": cand.raw_source,
            "role_prediction": "PRIMARY_REVIEW_TARGET" if prob >= threshold else "MENTIONED_ONLY",
        }
        if prob >= threshold:
            primary_targets.append(entry)
        else:
            mentioned_only.append(entry)

    primary_targets = deduplicate_targets_nms(primary_targets)

    status = "PRIMARY_FOUND" if primary_targets else "UNKNOWN"
    return {
        "video_id": record.get("video_id"),
        "status": status,
        "unknown_reason": None if primary_targets else "below_threshold",
        "comments_source": comments_source,
        "model_name": bundle["model_name"],
        "threshold": threshold,
        "primary_targets": primary_targets,
        "mentioned_only": mentioned_only,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Part 1 inference on an extracted_record.json")
    parser.add_argument("record_json", type=Path, help="Path to extracted_record.json")
    parser.add_argument(
        "--model",
        type=Path,
        default=Path(__file__).resolve().parent / "artifacts" / "best_model.joblib",
    )
    parser.add_argument(
        "--comments-file",
        type=Path,
        default=None,
        help="Optional comments .txt or .json file (otherwise auto-loaded from record or sibling get_text/*_data.json)",
    )
    parser.add_argument("--max-candidates", type=int, default=20)
    args = parser.parse_args()

    record = json.loads(args.record_json.read_text(encoding="utf-8"))
    out = predict_from_record(
        record,
        model_path=args.model,
        record_path=args.record_json,
        comments_file=args.comments_file,
        max_candidates=args.max_candidates,
    )
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
