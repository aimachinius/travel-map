"""Reproducible End-to-End evaluation for FoodSpot AI Part 1 (Step 1 + Step 2).

Evaluates the full automatic pipeline (candidate_extractor -> features ->
trained classifier saved in artifacts/best_model.joblib) on fixed splits from
splits.json using strict 1-to-1 greedy bipartite matching.

Outputs:
- Step-1 Recall (at default max_candidates and uncapped max_candidates=999 to
  verify whether truncation ever drops a true target)
- Strict 1-to-1 End-to-End Precision / Recall / F1 (TP, FP, FN)
- Target-video Hit@any rate and UNKNOWN decision breakdown (no_candidates vs
  below_threshold)
- Categorized FP analysis:
    * duplicate_of_gt     : extra span matching an already-matched YES target
    * wrong_branch_of_gt  : same brand name as a YES target but distinct address
    * known_distractor_no : matches an annotated NO candidate (with role)
    * unlabeled_noise     : does not match any annotated candidate
- Categorized FN analysis:
    * missed_step1_capped    : extracted only when max_candidates is uncapped
    * missed_step1_extractor : missed completely by Step 1 extractor
    * rejected_step2_below_th: extracted in Step 1 but scored below threshold
- Merge collision check: single candidate matching >= 2 distinct GT YES targets
- Concrete success and failure examples for report documentation
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from difflib import SequenceMatcher
import json
from pathlib import Path
import re

import openpyxl

from candidate_extractor import extract_candidates
from features import strip_accents_lower
from predict import predict_from_record

_GENERIC_NAME_TOKENS = {
    "quan", "tiem", "nha", "hang", "an", "ngon", "co", "so", "cs", "cn",
    "chi", "nhanh", "tp", "pho", "duong", "phuong", "quan", "hem", "ngo", "kiet",
}
_ADDR_STOP_TOKENS = {
    "so", "dia", "chi", "dc", "duong", "pho", "phuong", "quan", "tp",
    "thanh", "hcm", "tphcm", "ha", "noi", "da", "nang", "tinh", "huyen", "xa",
    "viet", "nam", "hem", "ngo", "kiet", "lo", "tang",
}


def _tokens(text: str, drop: set[str] | None = None) -> list[str]:
    toks = [t for t in re.findall(r"[a-z0-9]+", strip_accents_lower(text)) if len(t) >= 2 or t.isdigit()]
    if drop:
        filtered = [t for t in toks if t not in drop]
        if filtered:
            return filtered
    return toks


def _dice(a_toks: list[str], b_toks: list[str]) -> float:
    if not a_toks or not b_toks:
        return 0.0
    sa, sb = set(a_toks), set(b_toks)
    return 2.0 * len(sa & sb) / (len(sa) + len(sb))


def _street_core(addr: str) -> str:
    norm = strip_accents_lower(addr).split(",")[0].strip()
    norm = re.sub(r"^(?:so|dia chi|dc|hem|ngo|kiet|lo|tang|doi dien|ke ben)\s+", "", norm)
    norm = re.sub(r"^\d+[a-z]?(?:[/-]\d+[a-z]?){0,2}\s+", "", norm)
    norm = re.sub(r"^(?:duong|pho|ngo|hem|kiet|d|p)\s+", "", norm)
    return norm.strip()


def _house_num(addr: str) -> str:
    m = re.search(r"\b(\d+[a-z]?(?:[/-]\d+[a-z]?){0,2})\b", strip_accents_lower(addr))
    return m.group(1) if m else ""


def address_similarity(a: str, b: str) -> float:
    na, nb = strip_accents_lower(a), strip_accents_lower(b)
    if len(na) < 5 or len(nb) < 5:
        return 0.0
    if na == nb:
        return 1.0
    ta = _tokens(na, _ADDR_STOP_TOKENS)
    tb = _tokens(nb, _ADDR_STOP_TOKENS)
    dice = _dice(ta, tb)
    shared = len(set(ta) & set(tb))
    first_a, first_b = na.split(",")[0].strip(), nb.split(",")[0].strip()
    seq_raw = max(SequenceMatcher(None, na, nb).ratio(), SequenceMatcher(None, first_a, first_b).ratio())
    # Ignore accidental low char-level matches (e.g. "62 hai phong" vs "17 tran tong") with zero shared tokens
    seq = seq_raw if (shared >= 1 or seq_raw >= 0.72) else 0.0
    ha, hb = _house_num(first_a), _house_num(first_b)
    sa, sb = _street_core(first_a), _street_core(first_b)
    street_sim = SequenceMatcher(None, sa, sb).ratio() if sa and sb else 0.0
    if ha and hb and (ha == hb or ha.split("/")[0] == hb.split("/")[0]) and street_sim >= 0.80:
        return round(max(dice, seq, 0.90), 4)
    # Require either street similarity or >= 2 shared tokens if both contain house numbers
    if ha and hb and street_sim < 0.65 and shared < 2:
        return round(min(dice, 0.35), 4)
    return round(max(dice, seq), 4)


def has_branch_address_conflict(a: str, b: str) -> bool:
    """Return True if both strings look like concrete addresses referring to different locations."""
    na, nb = strip_accents_lower(a).split(",")[0].strip(), strip_accents_lower(b).split(",")[0].strip()
    ha, hb = _house_num(na), _house_num(nb)
    sa, sb = _street_core(na), _street_core(nb)
    if not (ha and hb and len(sa) >= 4 and len(sb) >= 4):
        return False
    street_sim = SequenceMatcher(None, sa, sb).ratio()
    # Allow 1-char OCR drift on house number on the exact same street (e.g. "24" vs "244", "10/115" vs "19/115")
    same_len_1diff = len(ha) == len(hb) and sum(c1 != c2 for c1, c2 in zip(ha, hb)) <= 1
    same_house = (
        ha == hb
        or same_len_1diff
        or (ha in hb and abs(len(ha) - len(hb)) <= 1)
        or (hb in ha and abs(len(ha) - len(hb)) <= 1)
    )
    if street_sim >= 0.82:
        return not same_house
    return address_similarity(a, b) < 0.45


def name_similarity(a: str, b: str) -> float:
    na, nb = strip_accents_lower(a), strip_accents_lower(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    ta = _tokens(na, _GENERIC_NAME_TOKENS)
    tb = _tokens(nb, _GENERIC_NAME_TOKENS)
    dice = _dice(ta, tb)
    shared = len(set(ta) & set(tb))
    seq_raw = SequenceMatcher(None, na, nb).ratio()
    seq_compact = SequenceMatcher(None, na.replace(" ", ""), nb.replace(" ", "")).ratio()
    best_seq = max(seq_raw, seq_compact)
    # Require >= 1 shared meaningful token unless compact spelling ratio is genuinely high (OCR spacing drift)
    seq = best_seq if (shared >= 1 and best_seq >= 0.62) or seq_compact >= 0.76 else 0.0
    contain = 0.0
    sa_clean = " ".join(ta)
    sb_clean = " ".join(tb)
    if len(sa_clean) >= 5 and len(sb_clean) >= 5 and (sa_clean in sb_clean or sb_clean in sa_clean):
        ratio_len = min(len(sa_clean), len(sb_clean)) / max(len(sa_clean), len(sb_clean))
        if ratio_len >= 0.35:
            contain = 0.72 + 0.25 * ratio_len
    return round(max(dice, seq, contain), 4)


def pair_match_score(pred_name: str, pred_addr: str, gt_name: str, gt_addr: str) -> tuple[float, str]:
    """Compute strict match score in [0, 1] between a predicted candidate and a GT row."""
    nsim = name_similarity(pred_name, gt_name)
    asim = address_similarity(pred_addr, gt_addr)
    # Also handle address-only predictions (place_name == address)
    if strip_accents_lower(pred_name) == strip_accents_lower(pred_addr) and pred_addr:
        nsim = 0.0
    elif not pred_addr and gt_addr:
        asim = max(asim, address_similarity(pred_name, gt_addr))

    if has_branch_address_conflict(pred_addr, gt_addr):
        return (round(min(0.35, nsim * 0.5), 4), "branch_conflict")

    if asim >= nsim:
        return (asim, "address")
    return (nsim, "name")


def greedy_bipartite_match(
    preds: list[dict],
    gts: list[dict],
    match_threshold: float = 0.50,
) -> list[tuple[int, int, float, str]]:
    """Strict 1-to-1 greedy bipartite matching sorted by descending pair score."""
    edges: list[tuple[float, int, int, str]] = []
    for pi, p in enumerate(preds):
        for gi, g in enumerate(gts):
            sc, via = pair_match_score(p["place_name"], p["address"], g["place_name"], g["address"])
            if sc >= match_threshold:
                edges.append((sc, pi, gi, via))
    edges.sort(key=lambda t: t[0], reverse=True)
    used_p: set[int] = set()
    used_g: set[int] = set()
    matches: list[tuple[int, int, float, str]] = []
    for sc, pi, gi, via in edges:
        if pi in used_p or gi in used_g:
            continue
        used_p.add(pi)
        used_g.add(gi)
        matches.append((pi, gi, sc, via))
    return matches


def load_excel_by_video(xlsx_path: Path, include_draft: bool = False) -> tuple[dict[str, dict], dict[str, list[dict]]]:
    wb = openpyxl.load_workbook(xlsx_path, read_only=True, data_only=True)
    ws_e = wb["Extracted_Data"]
    ws_p = wb["Place_Candidates"]

    records: dict[str, dict] = {}
    for i, row in enumerate(ws_e.iter_rows(values_only=True)):
        if i == 0 or not row or not row[0]:
            continue
        vid = str(row[0]).strip()
        cap_full = str(row[1] or "")
        records[vid] = {
            "video_id": vid,
            "caption_text": cap_full,
            "stt_transcript": str(row[2] or ""),
            "ocr_text_all_frames": str(row[3] or ""),
            "comments_text": str(row[4] or ""),
            "places_from_get_text": [],
        }

    gt_by_vid: dict[str, list[dict]] = defaultdict(list)
    for i, row in enumerate(ws_p.iter_rows(values_only=True)):
        if i == 0 or not row or not row[0]:
            continue
        vid = str(row[0]).strip()
        place_name = str(row[1] or "").strip()
        address = str(row[2] or "").strip()
        role = str(row[3] or "OTHER").strip().upper()
        is_primary = str(row[4] or "").strip().upper()
        review_status = str(row[7] or "DRAFT").strip().upper()
        if not place_name or is_primary not in {"YES", "NO"}:
            continue
        if not include_draft and review_status != "VERIFIED":
            continue
        gt_by_vid[vid].append({
            "place_name": place_name,
            "address": address,
            "role": role,
            "label": 1 if is_primary == "YES" else 0,
        })
    return records, gt_by_vid


def evaluate_split(
    split_name: str,
    video_ids: list[str],
    records: dict[str, dict],
    gt_by_vid: dict[str, list[dict]],
    *,
    model_path: Path,
    match_threshold: float = 0.50,
    max_candidates: int = 12,
) -> dict:
    total_gt_yes = 0
    step1_hits = 0
    step1_hits_uncapped = 0
    tp = 0
    fp = 0
    fn = 0
    target_videos = 0
    target_videos_hit = 0
    unknown_gt_videos = 0
    unknown_gt_correct = 0
    unknown_gt_reasons: Counter[str] = Counter()
    false_reject_videos: list[dict] = []
    fp_details: list[dict] = []
    fn_details: list[dict] = []
    merge_collisions: list[dict] = []
    video_outputs: list[dict] = []
    total_raw_candidates_capped = 0
    total_predicted_targets = 0
    videos_hitting_cap = 0

    for vid in sorted(video_ids):
        rec = records.get(vid)
        if rec is None:
            continue
        gt_rows = gt_by_vid.get(vid, [])
        gt_yes = [g for g in gt_rows if g["label"] == 1]
        gt_no = [g for g in gt_rows if g["label"] == 0]
        total_gt_yes += len(gt_yes)

        cap_full = rec["caption_text"]
        m_poi = re.search(r"\[TikTok POI:\s*([^\]]+)\]", cap_full)
        poi_text = m_poi.group(1).strip() if m_poi else ""
        cap_clean = re.sub(r"\[TikTok POI:[^\]]+\]\s*", "", cap_full).strip()
        comments = rec["comments_text"]

        cands_uncapped = [
            {"place_name": c.place_name, "address": c.address, "source_hint": c.raw_source}
            for c in extract_candidates(
                caption=cap_clean,
                poi_text=poi_text,
                stt=rec["stt_transcript"],
                ocr=rec["ocr_text_all_frames"],
                comments=comments,
                max_candidates=999,
            )
        ]
        if len(cands_uncapped) > max_candidates:
            videos_hitting_cap += 1

        out = predict_from_record(rec, model_path=model_path, comments_text=comments, max_candidates=max_candidates)
        preds_pos = out["primary_targets"]
        preds_all = out["primary_targets"] + out["mentioned_only"]
        total_raw_candidates_capped += len(preds_all)
        total_predicted_targets += len(preds_pos)

        unknown_reason = out.get("unknown_reason")
        if out["status"] == "UNKNOWN" and not unknown_reason:
            unknown_reason = "no_candidates" if not preds_all else "below_threshold"

        # Step-1 strict 1-to-1 recall (capped vs uncapped)
        s1_matches = greedy_bipartite_match(preds_all, gt_yes, match_threshold)
        s1_matches_uncapped = greedy_bipartite_match(cands_uncapped, gt_yes, match_threshold)
        step1_hits += len(s1_matches)
        step1_hits_uncapped += len(s1_matches_uncapped)
        s1_matched_g = {gi: (preds_all[pi], sc) for pi, gi, sc, _ in s1_matches}
        s1_uncapped_g = {gi: (cands_uncapped[pi], sc) for pi, gi, sc, _ in s1_matches_uncapped}

        # Check merge collision: a single Step-1 candidate strongly matching >= 2 distinct GT YES rows
        for cand in preds_all:
            hit_gts = []
            for g in gt_yes:
                sc, via = pair_match_score(cand["place_name"], cand["address"], g["place_name"], g["address"])
                if sc >= match_threshold:
                    hit_gts.append({"gt": f"{g['place_name']} | {g['address']}", "score": sc, "via": via})
            if len(hit_gts) >= 2:
                merge_collisions.append({
                    "video_id": vid,
                    "candidate": f"{cand['place_name']} | {cand['address']}",
                    "source": cand.get("source_hint"),
                    "matched_gts": hit_gts,
                })

        # Step-1+2 End-to-End strict 1-to-1 matching
        e2e_matches = greedy_bipartite_match(preds_pos, gt_yes, match_threshold)
        matched_p = {pi for pi, _, _, _ in e2e_matches}
        matched_g = {gi for _, gi, _, _ in e2e_matches}
        v_tp = len(e2e_matches)
        v_fp = len(preds_pos) - v_tp
        v_fn = len(gt_yes) - v_tp
        tp += v_tp
        fp += v_fp
        fn += v_fn

        if gt_yes:
            target_videos += 1
            if v_tp >= 1:
                target_videos_hit += 1
            if out["status"] == "UNKNOWN":
                max_p = max((c["confidence"] for c in preds_all), default=0.0)
                false_reject_videos.append({
                    "video_id": vid,
                    "reason": unknown_reason,
                    "num_candidates": len(preds_all),
                    "max_prob": max_p,
                    "gt_targets": [f"{g['place_name']} ({g['address']})" for g in gt_yes],
                })
        else:
            unknown_gt_videos += 1
            if out["status"] == "UNKNOWN":
                unknown_gt_correct += 1
                unknown_gt_reasons[str(unknown_reason)] += 1

        # Classify every unmatched FP
        for pi, p in enumerate(preds_pos):
            if pi in matched_p:
                continue
            best_yes = max(
                (pair_match_score(p["place_name"], p["address"], g["place_name"], g["address"]) + (g,) for g in gt_yes),
                key=lambda t: t[0],
                default=(0.0, "", None),
            )
            best_yes_name_branch = [
                (name_similarity(p["place_name"], g["place_name"]), g)
                for g in gt_yes
                if has_branch_address_conflict(p["address"], g["address"])
            ]
            best_no = max(
                (pair_match_score(p["place_name"], p["address"], g["place_name"], g["address"]) + (g,) for g in gt_no),
                key=lambda t: t[0],
                default=(0.0, "", None),
            )
            if best_yes[2] is not None and best_yes[0] >= match_threshold:
                cat = "duplicate_of_gt"
                ref = f"{best_yes[2]['place_name']} ({best_yes[2]['address']}) [score={best_yes[0]:.2f}]"
            elif best_yes_name_branch and max(t[0] for t in best_yes_name_branch) >= 0.50:
                b_sc, b_g = max(best_yes_name_branch, key=lambda t: t[0])
                cat = "wrong_branch_of_gt"
                ref = f"{b_g['place_name']} ({b_g['address']}) [name_sim={b_sc:.2f}]"
            elif best_no[2] is not None and best_no[0] >= match_threshold:
                cat = "known_distractor_no"
                ref = f"[{best_no[2]['role']}] {best_no[2]['place_name']} ({best_no[2]['address']}) [score={best_no[0]:.2f}]"
            else:
                cat = "unlabeled_noise"
                ref = f"best_yes={best_yes[0]:.2f}, best_no={best_no[0]:.2f}"

            fp_details.append({
                "video_id": vid,
                "category": cat,
                "place_name": p["place_name"],
                "address": p["address"],
                "confidence": p["confidence"],
                "source": p["source_hint"],
                "ref": ref,
            })

        # Classify every unmatched FN
        for gi, g in enumerate(gt_yes):
            if gi in matched_g:
                continue
            if gi in s1_matched_g:
                cand, sc = s1_matched_g[gi]
                cat = "rejected_step2_below_th"
                detail = f"cand='{cand['place_name']}' ({cand['address']}) src={cand['source_hint']} prob={cand['confidence']:.4f} match={sc:.2f}"
            elif gi in s1_uncapped_g:
                cand, sc = s1_uncapped_g[gi]
                cat = "missed_step1_capped"
                detail = f"dropped beyond max_candidates={max_candidates} (total={len(cands_uncapped)}): '{cand['place_name']}' ({cand['address']}) src={cand['source_hint']}"
            else:
                cat = "missed_step1_extractor"
                detail = f"not in {len(cands_uncapped)} uncapped candidates"

            fn_details.append({
                "video_id": vid,
                "category": cat,
                "place_name": g["place_name"],
                "address": g["address"],
                "detail": detail,
            })

        video_outputs.append({
            "video_id": vid,
            "num_gt_yes": len(gt_yes),
            "num_gt_no": len(gt_no),
            "status": out["status"],
            "unknown_reason": unknown_reason,
            "tp": v_tp,
            "fp": v_fp,
            "fn": v_fn,
            "num_candidates": len(preds_all),
            "num_candidates_uncapped": len(cands_uncapped),
            "gt_yes": [f"{g['place_name']} — {g['address']}" if g["address"] else g["place_name"] for g in gt_yes],
            "primary_targets": preds_pos,
            "mentioned_only_count": len(out["mentioned_only"]),
        })

    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0

    # Pick concise illustrative examples (successes + failures)
    single_ok = [v for v in video_outputs if v["num_gt_yes"] == 1 and v["tp"] == 1 and v["fp"] == 0][:2]
    multi_ok = [v for v in video_outputs if v["num_gt_yes"] >= 2 and v["fn"] == 0 and v["fp"] == 0][:2]
    if not multi_ok:
        multi_ok = sorted(
            [v for v in video_outputs if v["num_gt_yes"] >= 2 and v["tp"] >= 2],
            key=lambda v: (v["fp"] + v["fn"], -v["tp"]),
        )[:2]
    unk_ok = [v for v in video_outputs if v["num_gt_yes"] == 0 and v["status"] == "UNKNOWN"][:2]
    failures = sorted(
        [v for v in video_outputs if v["fp"] + v["fn"] > 0],
        key=lambda v: (-(v["fn"] + v["fp"]), v["video_id"]),
    )[:4]

    return {
        "split": split_name,
        "num_videos": len(video_outputs),
        "total_gt_yes": total_gt_yes,
        "total_candidates_capped": total_raw_candidates_capped,
        "total_predicted_targets": total_predicted_targets,
        "videos_hitting_cap": videos_hitting_cap,
        "max_candidates": max_candidates,
        "match_threshold": match_threshold,
        "step1_recall_capped": round(step1_hits / total_gt_yes, 4) if total_gt_yes else 0.0,
        "step1_hits_capped": step1_hits,
        "step1_recall_uncapped": round(step1_hits_uncapped / total_gt_yes, 4) if total_gt_yes else 0.0,
        "step1_hits_uncapped": step1_hits_uncapped,
        "strict_1to1": {
            "tp": tp,
            "fp": fp,
            "fn": fn,
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1": round(f1, 4),
        },
        "target_video_hit_any": {
            "hit": target_videos_hit,
            "total": target_videos,
            "rate": round(target_videos_hit / target_videos, 4) if target_videos else 0.0,
        },
        "unknown_analysis": {
            "true_unknown_correct": unknown_gt_correct,
            "true_unknown_total": unknown_gt_videos,
            "true_unknown_reasons": dict(unknown_gt_reasons),
            "target_false_rejected_count": len(false_reject_videos),
            "target_false_rejected": false_reject_videos,
        },
        "fp_category_counts": dict(Counter(d["category"] for d in fp_details)),
        "fn_category_counts": dict(Counter(d["category"] for d in fn_details)),
        "merge_collision_count": len(merge_collisions),
        "merge_collisions": merge_collisions,
        "fp_details": fp_details,
        "fn_details": fn_details,
        "examples": {
            "single_target_success": single_ok,
            "multi_target_success": multi_ok,
            "unknown_success": unk_ok,
            "failures": failures,
        },
    }


def write_markdown(report: dict, md_path: Path, baseline: dict | None = None) -> None:
    lines = [
        "# FoodSpot AI Part 1 — Báo cáo Đánh giá End-to-End (Strict 1-to-1)",
        "",
        f"> **Quy tắc ghép:** Strict 1-to-1 greedy bipartite matching (`score >= {report['match_threshold']:.2f}`), "
        f"chặn ghép sai chi nhánh khi cả hai phía đều có số nhà/tên đường khác nhau (`branch_conflict`). "
        f"Giới hạn ứng viên: `max_candidates={report['max_candidates']}`.",
        "",
    ]

    if baseline:
        lines.extend([
            "## So sánh Trước → Sau (Baseline → Current)",
            "",
            "| Tập | Phiên bản | Step-1 Rec | Preds | TP | FP | FN | Precision | Recall | **Strict F1** | Video Hit≥1 | Dup FP |",
            "| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
        ])
        for sp in ("val", "test"):
            if sp in baseline["splits"] and sp in report["splits"]:
                for tag, src in (("Trước (baseline)", baseline["splits"][sp]), ("Sau (updated)", report["splits"][sp])):
                    m = src["strict_1to1"]
                    vh = src["target_video_hit_any"]
                    dup = src["fp_category_counts"].get("duplicate_of_gt", 0)
                    lines.append(
                        f"| `{sp}` | {tag} | {src['step1_hits_capped']}/{src['total_gt_yes']} ({src['step1_recall_capped']*100:.1f}%) | "
                        f"{src['total_predicted_targets']} | {m['tp']} | {m['fp']} | {m['fn']} | "
                        f"{m['precision']:.3f} | {m['recall']:.3f} | **{m['f1']:.3f}** | "
                        f"{vh['hit']}/{vh['total']} ({vh['rate']*100:.1f}%) | {dup} |"
                    )
        lines.append("")

    for sp, res in report["splits"].items():
        m = res["strict_1to1"]
        vh = res["target_video_hit_any"]
        unk = res["unknown_analysis"]
        lines.extend([
            f"## Tập `{sp.upper()}` ({res['num_videos']} video, {res['total_gt_yes']} GT YES)",
            "",
            f"- **Step-1 Recall (`max_candidates={res['max_candidates']}`):** `{res['step1_hits_capped']}/{res['total_gt_yes']}` (**{res['step1_recall_capped']*100:.1f}%**) "
            f"| **Uncapped (`999`):** `{res['step1_hits_uncapped']}/{res['total_gt_yes']}` ({res['step1_recall_uncapped']*100:.1f}%) "
            f"| Video vượt ngưỡng cắt: `{res['videos_hitting_cap']}`",
            f"- **End-to-End Strict 1-to-1:** `TP={m['tp']}`, `FP={m['fp']}`, `FN={m['fn']}` → "
            f"Precision **`{m['precision']:.4f}`**, Recall **`{m['recall']:.4f}`**, **F1 = `{m['f1']:.4f}`** (tổng dự đoán: `{res['total_predicted_targets']}`)",
            f"- **Video có mục tiêu trúng ≥ 1 quán:** `{vh['hit']}/{vh['total']}` ({vh['rate']*100:.1f}%)",
            f"- **UNKNOWN:** Đúng `{unk['true_unknown_correct']}/{unk['true_unknown_total']}` video không mục tiêu "
            f"(`{unk['true_unknown_reasons']}`, cỡ mẫu nhỏ — chỉ kiểm tra định tính); "
            f"từ chối nhầm `{unk['target_false_rejected_count']}/{vh['total']}` video có mục tiêu.",
            f"- **Merge collision (1 ứng viên khớp ≥ 2 GT YES):** `{res['merge_collision_count']}`",
            "",
            "### Phân loại FP",
            "",
            "| Loại FP | Số lượng |",
            "| :--- | :---: |",
        ])
        for cat in ("duplicate_of_gt", "wrong_branch_of_gt", "known_distractor_no", "unlabeled_noise"):
            lines.append(f"| `{cat}` | {res['fp_category_counts'].get(cat, 0)} |")

        lines.extend([
            "",
            "### Phân loại FN",
            "",
            "| Loại FN | Số lượng |",
            "| :--- | :---: |",
        ])
        for cat in ("missed_step1_capped", "missed_step1_extractor", "rejected_step2_below_th"):
            lines.append(f"| `{cat}` | {res['fn_category_counts'].get(cat, 0)} |")

        if res["fp_details"]:
            lines.extend(["", "<details><summary>Chi tiết toàn bộ FP</summary>", ""])
            for d in res["fp_details"]:
                lines.append(
                    f"- `{d['video_id']}` [`{d['category']}`] **{d['place_name']}** | `{d['address']}` "
                    f"(src=`{d['source']}`, prob=`{d['confidence']:.4f}`) — {d['ref']}"
                )
            lines.extend(["", "</details>"])

        if res["fn_details"]:
            lines.extend(["", "<details><summary>Chi tiết toàn bộ FN</summary>", ""])
            for d in res["fn_details"]:
                lines.append(
                    f"- `{d['video_id']}` [`{d['category']}`] **{d['place_name']}** | `{d['address']}` — {d['detail']}"
                )
            lines.extend(["", "</details>"])

        lines.extend(["", "### Ví dụ minh họa suy luận", ""])
        for label, key in (
            ("Đơn quán (đúng)", "single_target_success"),
            ("Nhiều quán / Foodtour (đúng)", "multi_target_success"),
            ("UNKNOWN (từ chối đúng)", "unknown_success"),
            ("Ca lỗi tiêu biểu", "failures"),
        ):
            items = res["examples"].get(key) or []
            if not items:
                continue
            lines.append(f"**{label}:**")
            for ex in items:
                preds_fmt = ", ".join(
                    f"`{p['place_name']}` ({p['confidence']:.2f})" for p in ex["primary_targets"]
                ) or "_(rỗng)_"
                gt_fmt = "; ".join(ex["gt_yes"]) or "_(không có mục tiêu)_"
                reason_tag = f" / `{ex['unknown_reason']}`" if ex["unknown_reason"] else ""
                lines.append(
                    f"- `{ex['video_id']}` → `{ex['status']}{reason_tag}` (`TP={ex['tp']}, FP={ex['fp']}, FN={ex['fn']}`) | "
                    f"GT: {gt_fmt} | Dự đoán: {preds_fmt}"
                )
        lines.append("")

    md_path.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Strict 1-to-1 End-to-End evaluation for AI Part 1")
    parser.add_argument("--input", type=Path, required=True, help="Path to dataset_part1.xlsx")
    parser.add_argument("--splits", type=Path, default=Path(__file__).resolve().parent / "splits.json")
    parser.add_argument(
        "--model",
        type=Path,
        default=Path(__file__).resolve().parent / "artifacts" / "best_model.joblib",
    )
    parser.add_argument("--split", choices=["val", "test", "both"], default="both")
    parser.add_argument("--match-threshold", type=float, default=0.50)
    parser.add_argument("--max-candidates", type=int, default=20)
    parser.add_argument("--include-draft", action="store_true")
    parser.add_argument("--out-json", type=Path, default=Path(__file__).resolve().parent / "results" / "e2e_report.json")
    parser.add_argument("--out-md", type=Path, default=Path(__file__).resolve().parent / "results" / "e2e_report.md")
    parser.add_argument("--baseline-json", type=Path, default=None, help="Optional previous e2e JSON for before/after table")
    parser.add_argument("--print-errors", choices=["none", "val", "test", "both"], default="val")
    args = parser.parse_args()

    split_data = json.loads(args.splits.read_text(encoding="utf-8"))["splits"]
    records, gt_by_vid = load_excel_by_video(args.input, include_draft=args.include_draft)

    target_splits = ["val", "test"] if args.split == "both" else [args.split]
    results = {}
    for sp in target_splits:
        res = evaluate_split(
            sp,
            split_data[sp],
            records,
            gt_by_vid,
            model_path=args.model,
            match_threshold=args.match_threshold,
            max_candidates=args.max_candidates,
        )
        results[sp] = res
        m = res["strict_1to1"]
        vh = res["target_video_hit_any"]
        unk = res["unknown_analysis"]
        print(
            f"[{sp.upper()}] Step1={res['step1_hits_capped']}/{res['total_gt_yes']} ({res['step1_recall_capped']*100:.1f}%, "
            f"uncapped={res['step1_hits_uncapped']}/{res['total_gt_yes']}, hit_cap={res['videos_hitting_cap']}) | "
            f"E2E TP={m['tp']} FP={m['fp']} FN={m['fn']} P={m['precision']:.4f} R={m['recall']:.4f} F1={m['f1']:.4f} | "
            f"VidHit={vh['hit']}/{vh['total']} | UNK={unk['true_unknown_correct']}/{unk['true_unknown_total']} "
            f"(false_rej={unk['target_false_rejected_count']}) | collisions={res['merge_collision_count']}"
        )
        print(f"       FP cats: {res['fp_category_counts']}")
        print(f"       FN cats: {res['fn_category_counts']}")

        if args.print_errors in {sp, "both"}:
            print(f"\n--- {sp.upper()} FP DETAILS ({len(res['fp_details'])}) ---")
            for d in res["fp_details"]:
                print(f"  {d['video_id']} [{d['category']:<19}] {d['place_name']!r} | {d['address']!r} | src={d['source']} p={d['confidence']:.3f} | {d['ref']}")
            print(f"\n--- {sp.upper()} FN DETAILS ({len(res['fn_details'])}) ---")
            for d in res["fn_details"]:
                print(f"  {d['video_id']} [{d['category']:<23}] {d['place_name']!r} | {d['address']!r} | {d['detail']}")
            if res["merge_collisions"]:
                print(f"\n--- {sp.upper()} MERGE COLLISIONS ---")
                for mc in res["merge_collisions"]:
                    print(" ", mc)
            print()

    report = {
        "match_threshold": args.match_threshold,
        "max_candidates": args.max_candidates,
        "model_path": str(args.model.name),
        "splits": results,
    }
    baseline = json.loads(args.baseline_json.read_text(encoding="utf-8")) if args.baseline_json and args.baseline_json.exists() else None

    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    write_markdown(report, args.out_md, baseline=baseline)
    print(f"Saved E2E report -> {args.out_md} and {args.out_json}")


if __name__ == "__main__":
    main()
