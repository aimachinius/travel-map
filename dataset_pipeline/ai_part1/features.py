"""Multimodal feature extractor for FoodSpot AI Part 1 (20 structured + 5 E5 semantic)."""

from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
import re
import unicodedata

import numpy as np


def strip_accents_lower(text: str) -> str:
    if not text:
        return ""
    text = unicodedata.normalize("NFD", text.lower())
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Mn")
    text = text.replace("đ", "d")
    return re.sub(r"\s+", " ", text).strip()


def fuzzy_substring_score(needle: str, haystack: str) -> float:
    """Return [0, 1] best accent-insensitive match of needle inside haystack."""
    n = strip_accents_lower(needle)
    h = strip_accents_lower(haystack)
    if not n or not h:
        return 0.0
    if n in h:
        return 1.0

    n_tokens = [t for t in re.findall(r"[a-z0-9]+", n) if len(t) >= 2]
    if not n_tokens:
        return 0.0
    h_tokens = set(re.findall(r"[a-z0-9]+", h))
    overlap = sum(1 for t in n_tokens if t in h_tokens) / len(n_tokens)

    best_line = 0.0
    for line in h.splitlines():
        line = line.strip()
        if not line:
            continue
        if n in line:
            return 1.0
        if abs(len(line) - len(n)) <= max(20, len(n) * 2):
            ratio = SequenceMatcher(None, n, line).ratio()
            if ratio > best_line:
                best_line = ratio

    return float(max(overlap, best_line))


def count_occurrences(needle: str, haystack: str) -> int:
    n = strip_accents_lower(needle)
    h = strip_accents_lower(haystack)
    if not n or not h or len(n) < 3:
        return 0
    return h.count(n)


def _window_around(needle: str, haystack: str, radius: int = 90) -> str:
    n = strip_accents_lower(needle)
    h = strip_accents_lower(haystack)
    if not n or not h:
        return ""
    idx = h.find(n)
    if idx == -1:
        tokens = sorted(
            [t for t in re.findall(r"[a-z0-9]+", n) if len(t) >= 3],
            key=len,
            reverse=True,
        )
        for tok in tokens[:2]:
            idx = h.find(tok)
            if idx != -1:
                break
    if idx == -1:
        return ""
    start = max(0, idx - radius)
    end = min(len(h), idx + len(n) + radius)
    return h[start:end]


_PAST_CUES = re.compile(
    r"\b(cho cu|truoc day|hoi truoc|tung ban|tung an|doi sang|chuyen sang|chuyen tu|dong cua|dep lun|co so cu|thoi quan con)\b"
)
_COMP_CUES = re.compile(
    r"\b(ngon hon|re hon|mac hon|dat hon|so voi|bang \d+ ve|khong bang|hon han|giong nhu|khong phai|dinh hon|chap het|goi bang cu|qua duoc)\b"
)
_LANDMARK_CUES = re.compile(
    r"\b(ngay gan|gan |doi dien|canh |chua den|di qua|vong xuyen|re vao|nhin sang|cong chao|view|tu cau|cach )\b"
)
_TARGET_CUES = re.compile(
    r"\b(dia chi|day la|co so|nam o|review|quan ruot|quan tu|recommend|ghe qua|toi day|khai truong|chinh la)\b"
)


@dataclass
class CandidateSample:
    video_id: str
    place_name: str
    address: str
    role: str
    label: int  # 1 = PRIMARY_TARGET (YES), 0 = NON_TARGET (NO)
    review_status: str
    caption: str
    poi_text: str
    stt: str
    ocr: str
    comments: str


def load_dataset_from_excel(
    xlsx_path: str | Path,
    include_draft: bool = False,
) -> list[CandidateSample]:
    """Load joined Extracted_Data + Place_Candidates rows from dataset_part1.xlsx."""
    import openpyxl

    wb = openpyxl.load_workbook(xlsx_path, read_only=True, data_only=True)
    ws_e = wb["Extracted_Data"]
    ws_p = wb["Place_Candidates"]

    extracted_by_vid: dict[str, dict[str, str]] = {}
    for i, row in enumerate(ws_e.iter_rows(values_only=True)):
        if i == 0 or not row or not row[0]:
            continue
        vid = str(row[0]).strip()
        cap_full = str(row[1] or "")
        poi_match = re.search(r"\[TikTok POI:\s*([^\]]+)\]", cap_full)
        poi_text = poi_match.group(1).strip() if poi_match else ""
        cap_clean = re.sub(r"\[TikTok POI:[^\]]+\]\s*", "", cap_full).strip()
        extracted_by_vid[vid] = {
            "caption": cap_clean,
            "poi": poi_text,
            "stt": str(row[2] or ""),
            "ocr": str(row[3] or ""),
            "comments": str(row[4] or ""),
        }

    samples: list[CandidateSample] = []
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
        if vid not in extracted_by_vid:
            continue

        ext = extracted_by_vid[vid]
        samples.append(
            CandidateSample(
                video_id=vid,
                place_name=place_name,
                address=address,
                role=role,
                label=1 if is_primary == "YES" else 0,
                review_status=review_status,
                caption=ext["caption"],
                poi_text=ext["poi"],
                stt=ext["stt"],
                ocr=ext["ocr"],
                comments=ext["comments"],
            )
        )
    return samples


STRUCTURED_FEATURE_NAMES = [
    "name_in_poi",
    "name_in_caption",
    "addr_in_caption",
    "name_in_stt",
    "addr_in_stt",
    "stt_mention_count",
    "name_in_ocr",
    "addr_in_ocr",
    "name_in_ocr_tail",
    "addr_in_ocr_tail",
    "ocr_mention_count",
    "name_in_comments",
    "num_sources_present",
    "only_in_comments",
    "only_in_ocr",
    "has_address",
    "cue_past",
    "cue_comparison",
    "cue_landmark",
    "cue_target",
]

SEMANTIC_FEATURE_NAMES = [
    "e5_sim_caption",
    "e5_sim_stt",
    "e5_sim_ocr",
    "e5_sim_comments",
    "e5_sim_max_core",
]

ALL_FEATURE_NAMES = STRUCTURED_FEATURE_NAMES + SEMANTIC_FEATURE_NAMES


def extract_structured_features(
    samples: list[CandidateSample],
    *,
    use_caption: bool = True,
    use_stt: bool = True,
    use_ocr: bool = True,
    use_comments: bool = True,
) -> np.ndarray:
    """Build (N, 20) structured multimodal feature matrix with modality ablation flags."""
    feats: list[list[float]] = []

    for s in samples:
        cap = s.caption if use_caption else ""
        poi = s.poi_text if use_caption else ""
        stt = s.stt if use_stt else ""
        ocr = s.ocr if use_ocr else ""
        cmt = s.comments if use_comments else ""

        ocr_lines = [ln for ln in ocr.splitlines() if ln.strip()]
        tail_start = max(0, int(len(ocr_lines) * 0.70))
        ocr_tail = "\n".join(ocr_lines[tail_start:])

        name_in_poi = fuzzy_substring_score(s.place_name, poi)
        name_in_cap = fuzzy_substring_score(s.place_name, cap)
        addr_in_cap = fuzzy_substring_score(s.address, cap)
        name_in_stt = fuzzy_substring_score(s.place_name, stt)
        addr_in_stt = fuzzy_substring_score(s.address, stt)
        stt_cnt = float(min(5, count_occurrences(s.place_name, stt)))
        name_in_ocr = fuzzy_substring_score(s.place_name, ocr)
        addr_in_ocr = fuzzy_substring_score(s.address, ocr)
        name_in_ocr_tail = fuzzy_substring_score(s.place_name, ocr_tail)
        addr_in_ocr_tail = fuzzy_substring_score(s.address, ocr_tail)
        ocr_cnt = float(min(5, count_occurrences(s.place_name, ocr)))
        name_in_cmt = fuzzy_substring_score(s.place_name, cmt)

        in_cap_any = max(name_in_poi, name_in_cap, addr_in_cap) >= 0.55
        in_stt_any = max(name_in_stt, addr_in_stt) >= 0.55
        in_ocr_any = max(name_in_ocr, addr_in_ocr) >= 0.55
        in_cmt_any = name_in_cmt >= 0.55

        num_sources = float(sum([in_cap_any, in_stt_any, in_ocr_any, in_cmt_any]))
        only_in_cmt = 1.0 if (in_cmt_any and not (in_cap_any or in_stt_any or in_ocr_any)) else 0.0
        only_in_ocr = 1.0 if (in_ocr_any and not (in_cap_any or in_stt_any or in_cmt_any)) else 0.0
        has_addr = 1.0 if len(s.address.strip()) >= 5 else 0.0

        windows = " ".join(
            [
                _window_around(s.place_name, cap),
                _window_around(s.place_name, stt),
                _window_around(s.address, stt),
                _window_around(s.place_name, ocr),
                _window_around(s.place_name, cmt),
            ]
        )
        cue_past = 1.0 if _PAST_CUES.search(windows) else 0.0
        cue_comp = 1.0 if _COMP_CUES.search(windows) else 0.0
        cue_landmark = 1.0 if _LANDMARK_CUES.search(windows) else 0.0
        cue_target = 1.0 if _TARGET_CUES.search(windows) else 0.0

        feats.append(
            [
                name_in_poi,
                name_in_cap,
                addr_in_cap,
                name_in_stt,
                addr_in_stt,
                stt_cnt,
                name_in_ocr,
                addr_in_ocr,
                name_in_ocr_tail,
                addr_in_ocr_tail,
                ocr_cnt,
                name_in_cmt,
                num_sources,
                only_in_cmt,
                only_in_ocr,
                has_addr,
                cue_past,
                cue_comp,
                cue_landmark,
                cue_target,
            ]
        )

    return np.asarray(feats, dtype=np.float32)


_ENCODER_CACHE: dict[str, object] = {}


def _get_encoder(model_name: str):
    if model_name not in _ENCODER_CACHE:
        from sentence_transformers import SentenceTransformer

        _ENCODER_CACHE[model_name] = SentenceTransformer(model_name)
    return _ENCODER_CACHE[model_name]


def extract_semantic_features(
    samples: list[CandidateSample],
    model_name: str = "intfloat/multilingual-e5-small",
    *,
    use_caption: bool = True,
    use_stt: bool = True,
    use_ocr: bool = True,
    use_comments: bool = True,
) -> np.ndarray:
    """Compute (N, 5) cosine similarities between candidate text and each modality."""
    encoder = _get_encoder(model_name)

    queries = [f"query: {s.place_name} {s.address}".strip() for s in samples]
    cap_docs = [
        f"passage: {s.poi_text} {s.caption}".strip() if use_caption else "passage: "
        for s in samples
    ]
    stt_docs = [
        f"passage: {s.stt[:1000]}".strip() if use_stt else "passage: "
        for s in samples
    ]
    ocr_docs = [
        f"passage: {s.ocr[-1000:]}".strip() if use_ocr else "passage: "
        for s in samples
    ]
    cmt_docs = [
        f"passage: {s.comments[:600]}".strip() if use_comments else "passage: "
        for s in samples
    ]

    q_emb = encoder.encode(queries, normalize_embeddings=True, show_progress_bar=False)
    cap_emb = encoder.encode(cap_docs, normalize_embeddings=True, show_progress_bar=False)
    stt_emb = encoder.encode(stt_docs, normalize_embeddings=True, show_progress_bar=False)
    ocr_emb = encoder.encode(ocr_docs, normalize_embeddings=True, show_progress_bar=False)
    cmt_emb = encoder.encode(cmt_docs, normalize_embeddings=True, show_progress_bar=False)

    sim_cap = np.sum(q_emb * cap_emb, axis=1) * (1.0 if use_caption else 0.0)
    sim_stt = np.sum(q_emb * stt_emb, axis=1) * (1.0 if use_stt else 0.0)
    sim_ocr = np.sum(q_emb * ocr_emb, axis=1) * (1.0 if use_ocr else 0.0)
    sim_cmt = np.sum(q_emb * cmt_emb, axis=1) * (1.0 if use_comments else 0.0)
    sim_max = np.maximum.reduce([sim_cap, sim_stt, sim_ocr])

    return np.stack([sim_cap, sim_stt, sim_ocr, sim_cmt, sim_max], axis=1).astype(np.float32)
