"""Text normalization and noise/fluff filtering for FoodSpot Part 1.

Always preserves both raw and cleaned text so no original evidence is lost.
"""

from __future__ import annotations

import re
import unicodedata

# Common social/CTA phrases in Vietnamese food review TikTok videos ("râu ria").
_CTA_PATTERNS = [
    r"\b(?:đừng quên|nhớ|hãy)?\s*(?:bấm|ấn|nhấn)?\s*(?:follow|theo dõi|đăng ký|subscribe)\s*(?:kênh|mình|tui|em|nha|nhé|nhá)?\b",
    r"\b(?:thả|cho)\s*(?:1|một)?\s*(?:tim|like|share|chia sẻ)\b",
    r"\blink\s*(?:ở|trong|dưới)?\s*(?:bio|tiểu sử)\b",
    r"\b(?:xin chào|hello|hi)\s*(?:mọi người|cả nhà|tất cả mọi người|các bạn)\b",
    r"\bcảm ơn\s*(?:mọi người|cả nhà|các bạn)\s*(?:đã xem|đã theo dõi).*?(?=[.!?\n]|$)",
]
_CTA_REGEX = re.compile("|".join(_CTA_PATTERNS), flags=re.IGNORECASE)

# Generic TikTok hashtags that add noise without place information.
_GENERIC_HASHTAG_REGEX = re.compile(
    r"#(?:fyp|foryou|foryoupage|xuhuong|trending|viral|tiktok|tiktokfood|reviewanngon|anngon|foodreview|ancungtiktok|learnontiktok)\b",
    flags=re.IGNORECASE,
)

_ZERO_WIDTH_REGEX = re.compile(r"[\u200b-\u200f\u202a-\u202e\ufeff]")
_MULTI_SPACE_REGEX = re.compile(r"[ \t]+")
_MULTI_NEWLINE_REGEX = re.compile(r"\n{3,}")

# Gentle address abbreviation normalization (case-insensitive, word boundaries).
_ADDRESS_ABBREVS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bđ/c\s*:?", re.IGNORECASE), "địa chỉ:"),
    (re.compile(r"\bđc\s*:?", re.IGNORECASE), "địa chỉ:"),
    (re.compile(r"\bq\.\s*(\d+|[a-zA-ZÀ-ỹ]+)", re.IGNORECASE), r"Quận \1"),
    (re.compile(r"\bp\.\s*(\d+|[a-zA-ZÀ-ỹ]+)", re.IGNORECASE), r"Phường \1"),
    (re.compile(r"\btp\.?\s*đn\b", re.IGNORECASE), "Đà Nẵng"),
    (re.compile(r"\bđn\b", re.IGNORECASE), "Đà Nẵng"),
]


def normalize_unicode_and_whitespace(text: str) -> str:
    """Normalize Unicode to NFC and clean control/whitespace noise."""
    if not text:
        return ""
    cleaned = unicodedata.normalize("NFC", text)
    cleaned = _ZERO_WIDTH_REGEX.sub("", cleaned)
    cleaned = cleaned.replace("\r\n", "\n").replace("\r", "\n")
    lines = [_MULTI_SPACE_REGEX.sub(" ", line).strip() for line in cleaned.split("\n")]
    cleaned = "\n".join(line for line in lines if line)
    return _MULTI_NEWLINE_REGEX.sub("\n\n", cleaned).strip()


def normalize_address_tokens(text: str) -> str:
    """Expand common Vietnamese address abbreviations without altering place names."""
    result = text
    for pattern, replacement in _ADDRESS_ABBREVS:
        result = pattern.sub(replacement, result)
    return _MULTI_SPACE_REGEX.sub(" ", result).strip()


def strip_social_fluff(text: str) -> str:
    """Remove generic TikTok CTA/hashtags while keeping location & food context."""
    cleaned = _GENERIC_HASHTAG_REGEX.sub("", text)
    cleaned = _CTA_REGEX.sub("", cleaned)
    # Clean leftover empty punctuation after removals.
    cleaned = re.sub(r"\s+([,.!?])", r"\1", cleaned)
    cleaned = re.sub(r"([,.!?]){2,}", r"\1", cleaned)
    # Drop dangling particles left after removing CTA (e.g. "... nha") and leading punctuation.
    cleaned = re.sub(r"(?:^|(?<=[.!?]))\s*(?:nha|nhé|nhá|nè|luôn)\s*[.!?]?\s*$", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"^\s*[,.!?;:]+\s*", "", cleaned)
    return normalize_unicode_and_whitespace(cleaned)


def clean_modality_text(text: str, modality: str = "generic") -> dict[str, str]:
    """Return both raw and cleaned text for a given modality."""
    raw = text or ""
    cleaned = normalize_unicode_and_whitespace(raw)
    if modality in {"caption", "stt", "comment"}:
        cleaned = strip_social_fluff(cleaned)
    cleaned = normalize_address_tokens(cleaned)
    return {"raw": raw, "clean": cleaned}


def _is_ocr_noise_line(line: str) -> bool:
    """Drop obvious short/gibberish OCR artifacts (e.g. '1', 'e', 'III', '0300000009')."""
    alnum = re.findall(r"[0-9a-zA-ZÀ-ỹ]", line)
    if len(alnum) < 3:
        return True
    # Pure digits without letters (usually stray numbers/timestamps/watermarks).
    if re.fullmatch(r"[\d\s.,:/%-]+", line):
        return True
    # Single repeated character (e.g. 'III', '---').
    if len(set(ch.lower() for ch in alnum)) <= 1:
        return True
    return False


def aggregate_ocr_text(ocr_results: list[dict]) -> dict[str, str]:
    """Deduplicate consecutive/identical OCR frame texts and drop noise in clean output."""
    raw_lines: list[str] = []
    clean_lines: list[str] = []
    seen_clean: set[str] = set()

    for item in ocr_results:
        text = (item.get("ocr_text") or "").strip()
        if not text:
            continue
        raw_lines.append(text)
        for subline in text.splitlines():
            normalized = normalize_address_tokens(normalize_unicode_and_whitespace(subline))
            if not normalized or _is_ocr_noise_line(normalized):
                continue
            dedup_key = normalized.lower()
            if dedup_key not in seen_clean:
                seen_clean.add(dedup_key)
                clean_lines.append(normalized)

    return {
        "raw": "\n".join(raw_lines),
        "clean": "\n".join(clean_lines),
    }


def build_extracted_record(
    video_id: str,
    video_url: str,
    get_text_data: dict | None,
    stt_result: dict | None,
    ocr_results: list[dict] | None,
    errors: dict[str, str] | None = None,
) -> dict:
    """Build a unified Extracted_Data-compatible record for Part 1 annotation & training."""
    errors = errors or {}
    caption_raw = (get_text_data or {}).get("description") or ""
    stt_raw = (stt_result or {}).get("text_train") or (stt_result or {}).get("text") or ""

    caption = clean_modality_text(caption_raw, modality="caption")
    stt = clean_modality_text(stt_raw, modality="stt")
    ocr = aggregate_ocr_text(ocr_results or [])

    return {
        "video_id": video_id,
        "video_url": video_url,
        "caption_text": caption["clean"],
        "caption_text_raw": caption["raw"],
        "stt_transcript": stt["clean"],
        "stt_transcript_raw": stt["raw"],
        "ocr_text_all_frames": ocr["clean"],
        "ocr_text_all_frames_raw": ocr["raw"],
        "caption_status": "FAILED" if "get_text" in errors else ("DONE" if caption["raw"] else "EMPTY"),
        "stt_status": (stt_result or {}).get("status") or ("FAILED" if "stt" in errors else "EMPTY"),
        "ocr_status": "FAILED" if "ocr" in errors else ("DONE" if ocr["raw"] else "EMPTY"),
        "places_from_get_text": (get_text_data or {}).get("places", []),
        "filtered_comments": (get_text_data or {}).get("filtered_comments", []),
        "errors": errors,
    }
