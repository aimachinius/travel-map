"""End-to-end Part 1 Inference (Step 1 Candidate Extraction -> Step 2 Trained Classifier).

Takes an extracted_record.json (from dataset_pipeline) and outputs:
- status: PRIMARY_FOUND | UNKNOWN
- primary_targets: list of predicted TARGET places with confidence scores
- mentioned_only: list of filtered NON-TARGET distractors
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re

import joblib
import numpy as np

from candidate_extractor import extract_candidates
from features import CandidateSample, extract_semantic_features, extract_structured_features


def predict_from_record(
    record: dict,
    *,
    model_path: Path = Path(__file__).resolve().parent / "artifacts" / "best_model.joblib",
    comments_text: str = "",
) -> dict:
    bundle = joblib.load(model_path)
    clf = bundle["model"]
    threshold = float(bundle["threshold"])
    uses_semantic = bool(bundle["uses_semantic"])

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
        comments=comments_text,
    )
    if not candidates:
        return {
            "video_id": record.get("video_id"),
            "status": "UNKNOWN",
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
            comments=comments_text,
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

    return {
        "video_id": record.get("video_id"),
        "status": "PRIMARY_FOUND" if primary_targets else "UNKNOWN",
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
    args = parser.parse_args()

    record = json.loads(args.record_json.read_text(encoding="utf-8"))
    out = predict_from_record(record, model_path=args.model)
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
