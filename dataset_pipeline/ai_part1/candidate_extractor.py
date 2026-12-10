"""Step 1 — Automatic Candidate Extractor from Caption/POI, STT, OCR, and Comments.

Extracts candidate (place_name, address) pairs using general Vietnamese
address/venue patterns, rejects non-address numeric noise (phone numbers,
prices, opening hours, food item quantities), skips generic city-only POIs,
and deduplicates fuzzy spelling variants (e.g. 'Nếp' / 'Nép' / 'Nep').
"""

from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher
import re

from features import strip_accents_lower

# Matches Vietnamese street/building/rural addresses.
_ADDRESS_REGEX = re.compile(
    r"(?:(?:số|địa chỉ|đ/c|đc|cs\s*\d*|cn\s*\d*)\s*:?\s*)?"
    r"("
    r"(?:(?:hẻm|ngõ|kiệt|lô|tầng|ktt|kdc|thôn|ấp|cổng(?:\s*số)?|ngã\s*(?:ba|tư)|đối diện|kế(?:\s*bên)?)\s+)?"
    r"\d+[a-zA-Z]?(?:[/-]\d+[a-zA-Z]?){0,2}\s+"
    r"(?:(?:đường|phố|ngõ|hẻm|kiệt|đ\.|p\.|quốc lộ|ql)\s*)?"
    r"[A-ZÀ-Ỹ][^\n,;|()#🕓⏰☎📞]{2,50}"
    r"(?:,\s*(?:phường|p\.|quận|q\.|tp\.?|thành phố|huyện|xã|thị xã|thị trấn|ktt|kdc|tỉnh)?\s*[A-ZÀ-Ỹ0-9][^\n;|()#🕓⏰☎📞]{1,35}){0,3}"
    r"|\b(?:tầng|thôn|ấp|cổng\s*số|ngã\s*(?:ba|tư)|đối diện|kế\s*cổng\s*chào)\s+[A-ZÀ-Ỹ0-9][^\n;|()#🕓⏰☎📞]{3,65}"
    r")",
    flags=re.IGNORECASE,
)

# Explicit Vietnamese food/venue type prefix.
_VENUE_KEYWORDS = (
    r"quán(?:\s+(?:ăn|ốc|lẩu|nhậu|bún|phở|cơm|chè|nướng|cuốn|bánh))?|"
    r"nhà hàng|tiệm(?:\s+(?:ăn|bánh|cơm|trà|cà phê))?|bếp|hải sản|"
    r"lẩu(?:\s+(?:bò|gà|thái|cua|hấp|nướng|đài loan|mắm))?|"
    r"bún(?:\s+(?:bò|chả|đậu|riêu|cá|mắm|thái|thịt nướng))?|"
    r"phở(?:\s+(?:bò|gà|cuốn|chua|trộn))?|"
    r"hủ tiếu|hủ tíu|mỳ|mì(?:\s+(?:quảng|cay|vịt quay|thái|trộn))?|miến|"
    r"ốc(?:\s+(?:nóng|bụi|ngon))?|xôi|cháo(?:\s+(?:sườn|lòng|gà|vịt|ếch|bột))?|"
    r"cơm(?:\s+(?:tấm|gà|niêu|rang|văn phòng|nhà))?|"
    r"bánh\s+(?:canh|tráng|căn|mì|mỳ|cuốn|xèo|khọt|bèo|đúc|bao|rôt?i|flan|ướt|mướt)|"
    r"gỏi(?:\s+cá)?|nem\s+(?:nướng|chua|lụi)|chả\s+(?:cá|lụi)|vịt\s+(?:quay|giòn)|"
    r"bò\s+(?:né|tơ|nướng|bít tết|nhúng)|sườn|hàu\s+né|đậu\s+hủ|tàu\s+hũ|"
    r"chè|kem(?:\s+(?:trứng|bơ))?|trà\s+(?:sữa|chanh)|sữa\s+đậu|"
    r"buffet|bbq|hotpot|bistro|restaurant|dimsum|yakiniku|sushi|bakery|cafe|cà phê"
)
_VENUE_REGEX = re.compile(
    rf"\b((?:{_VENUE_KEYWORDS})\s+[A-ZÀ-Ỹ0-9a-zà-ỹ][^\n,.!?;:()#🕓⏰☎📞]{{1,42}})",
    flags=re.IGNORECASE,
)
_HAS_VENUE_WORD = re.compile(rf"\b(?:{_VENUE_KEYWORDS})\b", flags=re.IGNORECASE)

_PIN_REGEX = re.compile(r"📍\s*([^\n#]{3,95})")
_POI_REGEX = re.compile(r"\[TikTok POI:\s*([^\]]+)\]")

_EXPLICIT_ADDR_CUE = re.compile(
    r"(\b(?:duong|pho|ngo|hem|kiet|quan|phuong|huyen|xa|thon|ap|tinh|tp|tang|"
    r"quoc lo|ql\d*|ktt|kdc|cong so|nga ba|nga tu|doi dien|ke cong|cho |chung cu|tttm|vincom|mall)\b|cmt8)"
)
_PHONE_CUE = re.compile(r"\b(dt|sdt|hotline|zalo|tel|lien he|lh|call)\b")
_PRICE_NOISE = re.compile(
    r"(\bvnd\b|\bdong\b|\bcanh\b|\bngan\b|\bnghin\b|(?<![/-])\b\d{1,4}k\b(?!\s+(?:ngo|hem|duong|pho|phuong|quan|nguyen|tran|le|pham|hoang|vo|bui|ly|phan|dang|huynh))|\b000\b|"
    r"/\s*(phan|suat|nguoi|cai|dia|bat|to|ly|coc|chai|lon|kg|gr|g|khoanh|o|xien|set|con|chen|cuon|cap|hop|banh)\b)"
)
_PHONE_NUMBER = re.compile(r"\b(?:0|\+?84)\d(?:[\s.-]?\d){6,9}\b|\b\d{3,4}[\s.-]\d{3,4}[\s.-]\d{3,4}\b")
_TIME_NOISE = re.compile(
    r"(\bthu\s*[2-7]\b|\bchu nhat\b|\bden thu\b|\bmo cua\b|\bnghi\b|"
    r"\b\d{1,2}\s*h\s*\d{0,2}\b|\b\d{1,2}[:.]\d{2}\s*[-–~]\s*\d{1,2}|\bam\b|\bpm\b|"
    r"\b(gio|phut|giay|ngay|thang|nam|tuan|mung)\b)"
)
_NON_ADDR_AFTER_NUM_ACCENTED = re.compile(
    r"^\s*\d+[a-z]?(?:[.,/-]\d+)*\s+"
    r"(suất|phần|người|bạn|đứa|con|cái|miếng|viên|quả|trứng|ly|cốc|chai|lon|"
    r"bát|tô|đĩa|chén|xiên|ổ|cuốn|mâm|nồi|set|combo|bò|gà|heo|lợn|tôm|cua|cá|"
    r"mực|ốc|gỏi|nộm|nem|bánh|trà|cà phê|nước|lẩu|bún|phở|cơm|xôi|cháo|mì|mỳ|"
    r"miến|món|loại|vị|điểm|quán|nhà|hàng|lần|chỗ|khu|sao|tiếng|tuổi|triệu|"
    r"trăm|chục|đôi|chiếc|hộp|túi|bịch|tặng thêm|miễn phí|topping|vị trí|"
    r"kiểu|cách|bước|lý do|chi nhánh|cơ sở|trạm|ngon|rẻ|mắc|đắt|khum|không|ko)\b"
)
_GENERIC_AREAS = {
    "viet nam", "vietnam", "ha noi", "hanoi", "ha noi city", "hanoi city",
    "ho chi minh", "ho chi minh city", "tp hcm", "tphcm", "thanh pho ho chi minh",
    "sai gon", "saigon", "da nang", "danang", "hue", "tp hue", "nha trang",
    "can tho", "hai phong", "bien hoa", "quy nhon", "hoi an", "da lat", "dalat",
    "vung tau", "quang ngai", "quang tri", "cao bang", "ha tinh", "binh dinh",
    "an giang", "dong nai", "quang nam",
}
_GENERIC_DISTRICT = re.compile(r"^(district|quan|q\.?|phuong|p\.?|go vap|binh thanh|tan binh|thu duc|hoan kiem|ba dinh|dong da|hai ba trung|cau giay)\s*\d*$")
_TRAILING_TIME_STRIP = re.compile(r"\s*(?:🕓|⏰|☎|📞|\bmo cua\b|\bmở cửa\b|\bopen\b|\b\d{1,2}[:h]\d{2}\s*[-–]).*$", flags=re.IGNORECASE)
_TRAILING_STT_CLAUSE = re.compile(
    r"\s+\b(?:với mình|mình thấy|là nhà hàng|là quán|mọi người|các bạn|bạn nào|"
    r"bạn thích|quán thì|quán này mà|ở đây|bán từ|giá chỉ|ngon lắm|siêu ngon|"
    r"nhà đồn|nên là|nhưng mà|mà mình|tui thấy|mỗi tội)\b.*$",
    flags=re.IGNORECASE,
)
_HAS_VOWEL = re.compile(r"[aeiouy]")
_COMMENT_NOISE = re.compile(r"\b(khum|ko a|khong a|vay a|v a|nhi|nha mn|mn oi|review di|xin gia|xin menu)\b")


@dataclass
class ExtractedCandidate:
    place_name: str
    address: str
    raw_source: str
    priority: int = 5


def _trim_stt_tail(text: str) -> str:
    """Trim trailing conversational STT clause only if >= 2 words and >= 6 chars remain."""
    trimmed = _TRAILING_STT_CLAUSE.sub("", text).strip(" -–—:;,.|•·")
    if len(trimmed) >= 6 and len(trimmed.split()) >= 2:
        return trimmed
    return text


def _clean_span(text: str) -> str:
    text = re.sub(r"#\S+", " ", text or "")
    text = _TRAILING_TIME_STRIP.sub("", text)
    text = _trim_stt_tail(text)
    text = re.sub(r"\s+", " ", text).strip(" -–—:;,.|•·")
    return text


def _is_generic_area(text: str) -> bool:
    norm = strip_accents_lower(text).strip(" ,.-")
    if not norm:
        return True
    if norm in _GENERIC_AREAS or _GENERIC_DISTRICT.match(norm):
        return True
    parts = [p.strip() for p in norm.split(",") if p.strip()]
    return bool(parts) and all(p in _GENERIC_AREAS or _GENERIC_DISTRICT.match(p) for p in parts)


def _is_valid_address(addr: str, full_line: str = "") -> bool:
    cleaned = _clean_span(addr)
    norm = strip_accents_lower(cleaned)
    if len(norm) < 5 or len(norm) > 95:
        return False
    if _is_generic_area(norm):
        return False

    # Reject phone numbers: contiguous 8+ digits or leading 0xx phone pattern (allow alley slashes like 134/5/28 ... P3 Q10)
    has_cue = bool(_EXPLICIT_ADDR_CUE.search(norm))
    digits_only = re.sub(r"\D", "", norm)
    alnum_only = re.sub(r"[^a-z0-9]", "", norm)
    alpha_words = [w for w in re.findall(r"[a-z]+", norm) if len(w) >= 2]
    street_tokens = [w for w in re.findall(r"[a-z0-9]+", norm) if len(w) >= 2 and re.search(r"[a-z]", w)]
    if len(alpha_words) < 2 and not (has_cue and len(street_tokens) >= 1):
        return False
    if _PHONE_NUMBER.search(norm) or (re.match(r"^0\d{2,}", norm) and len(alpha_words) < 2):
        return False
    if alnum_only and (len(digits_only) / len(alnum_only)) > 0.62 and not has_cue and "/" not in cleaned:
        return False
    if full_line and _PHONE_CUE.search(strip_accents_lower(full_line[:max(0, full_line.find(addr)) + 12])):
        if not has_cue:
            return False

    # Reject prices, menu lines, schedules, and chat questions
    if _PRICE_NOISE.search(norm):
        return False
    if _TIME_NOISE.search(norm) and not has_cue:
        return False
    if _COMMENT_NOISE.search(norm):
        return False

    # Reject food counts / lowercase non-address phrases while preserving proper Vietnamese street names (Phan, Lý, Tô...)
    m_after = re.match(r"^\s*\d+[a-zA-Z]?(?:[.,/-]\d+[a-zA-Z]?)*\s+([A-ZÀ-Ỹa-zà-ỹ]+)", cleaned)
    starts_proper = bool(m_after and m_after.group(1)[0].isupper() and not m_after.group(1).isupper())
    if not starts_proper and _NON_ADDR_AFTER_NUM_ACCENTED.match(cleaned.lower()) and not has_cue:
        return False

    # Reject leading huge non-house numbers >= 5000 without slash or explicit address cue
    m_num = re.match(r"^(\d+)", norm)
    if m_num and int(m_num.group(1)) >= 5000 and "/" not in cleaned and not has_cue:
        return False

    # Require alphabetic words to look pronounceable (filters random OCR junk)
    good_words = [w for w in alpha_words if _HAS_VOWEL.search(w) or w in {"tp", "ql", "hn", "hp", "sg", "dn", "bt", "gv", "cmt"}]
    if len(good_words) < 2 and not has_cue:
        return False
    return True


def _is_good_name(name: str) -> bool:
    cleaned = _clean_span(name)
    norm = strip_accents_lower(cleaned)
    if len(norm) < 3 or len(norm) > 65:
        return False
    if _is_generic_area(norm):
        return False
    if _PHONE_CUE.search(norm) or _PRICE_NOISE.search(norm) or _COMMENT_NOISE.search(norm):
        return False
    if re.match(r"^0\d{2,}", norm):
        return False
    digits_only = re.sub(r"\D", "", norm)
    alnum_only = re.sub(r"[^a-z0-9]", "", norm)
    if alnum_only and (len(digits_only) / len(alnum_only)) > 0.50:
        return False
    if _TIME_NOISE.search(norm) and not _HAS_VENUE_WORD.search(cleaned):
        return False
    words = [w for w in re.findall(r"[a-z]+", norm) if len(w) >= 2]
    if not words:
        return False
    # Reject single short/generic OCR tokens unless accented or known venue word
    if len(words) == 1 and len(words[0]) <= 5 and not _HAS_VENUE_WORD.search(cleaned):
        return False
    vowel_words = [w for w in words if _HAS_VOWEL.search(w)]
    if len(vowel_words) == 0 or (len(words) == 1 and cleaned.isupper() and len(cleaned) >= 9 and " " not in cleaned):
        return False
    return True


def _street_core(addr: str) -> str:
    """Normalize street core (dropping house-number OCR drift & city suffixes)."""
    norm = strip_accents_lower(addr)
    first_part = norm.split(",")[0].strip()
    first_part = re.sub(r"^(so|dia chi|dc|hem|ngo|kiet|lo|tang|doi dien|ke ben)\s+", "", first_part)
    first_part = re.sub(r"^\d+[a-z]?(?:[/-]\d+[a-z]?){0,2}\s+", "", first_part)
    first_part = re.sub(r"^(duong|pho|ngo|hem|kiet|d|p)\s+", "", first_part)
    return first_part.strip()


def _is_similar(a: str, b: str, threshold: float = 0.78) -> bool:
    na = strip_accents_lower(a)
    nb = strip_accents_lower(b)
    if not na or not nb:
        return False
    if ((len(na) >= 4 and na in nb) or (len(nb) >= 4 and nb in na)) and (
        min(len(na), len(nb)) / max(len(na), len(nb)) >= 0.45
    ):
        return True
    return SequenceMatcher(None, na, nb).ratio() >= threshold


def _same_address(a: str, b: str) -> bool:
    if not a or not b:
        return False
    if _is_similar(a, b, threshold=0.76):
        return True
    # Merge variants with 1-digit OCR drift on the same street (e.g. "244 Phan Boi Chau" vs "24 Phan Boi Chau")
    sa, sb = _street_core(a), _street_core(b)
    if len(sa) >= 6 and len(sb) >= 6 and SequenceMatcher(None, sa, sb).ratio() >= 0.85:
        na = re.search(r"\d+", a)
        nb = re.search(r"\d+", b)
        if na and nb and (na.group(0) in nb.group(0) or nb.group(0) in na.group(0)):
            return True
    return False


def _name_quality(cand: ExtractedCandidate) -> tuple[int, int, int]:
    is_addr_only = 1 if strip_accents_lower(cand.place_name) == strip_accents_lower(cand.address) else 0
    has_venue = 1 if _HAS_VENUE_WORD.search(cand.place_name) else 0
    from_trusted = 1 if cand.raw_source in {"POI", "CAPTION"} else 0
    return (1 - is_addr_only, from_trusted + has_venue, -abs(len(cand.place_name) - 22))


def _parse_poi_entry(poi_text: str, poi_address: str = "") -> ExtractedCandidate | None:
    text = _clean_span(poi_text)
    addr = _clean_span(poi_address)
    if not addr:
        m_paren = re.match(r"^(.+?)\s*\(([^)]{5,100})\)$", text)
        if m_paren:
            text = _clean_span(m_paren.group(1))
            addr = _clean_span(m_paren.group(2))
        else:
            parts = [p.strip() for p in re.split(r"\s+[-–]\s+", text, maxsplit=1)]
            text = _clean_span(parts[0])
            addr = _clean_span(parts[1]) if len(parts) > 1 else ""
    if _is_generic_area(text):
        return None
    if _is_generic_area(addr):
        addr = ""
    return ExtractedCandidate(place_name=text, address=addr, raw_source="POI", priority=1)


def extract_candidates(
    *,
    caption: str = "",
    poi_text: str = "",
    poi_address: str = "",
    stt: str = "",
    ocr: str = "",
    comments: str = "",
    max_candidates: int = 12,
) -> list[ExtractedCandidate]:
    """Extract and fuzzy-deduplicate place/address candidates across all modalities."""
    raw: list[ExtractedCandidate] = []

    # 1. Explicit TikTok POI (skip broad city/country-only pins)
    if not poi_text and caption:
        m_poi = _POI_REGEX.search(caption)
        if m_poi:
            poi_text = m_poi.group(1).strip()
    if poi_text:
        for chunk in re.split(r"\s*\|\s*", poi_text):
            poi_cand = _parse_poi_entry(chunk, poi_address=poi_address)
            if poi_cand:
                raw.append(poi_cand)

    # 2. Pin emoji lines in caption (e.g. "📍Nếp - 11A Lê Đại Hành")
    for m in _PIN_REGEX.finditer(caption or ""):
        chunk = _clean_span(m.group(1))
        m_addr = _ADDRESS_REGEX.search(chunk)
        if m_addr and _is_valid_address(m_addr.group(1), chunk):
            addr = _clean_span(m_addr.group(1))
            prefix = _clean_span(chunk[: m_addr.start()])
            name = prefix if _is_good_name(prefix) else addr
            raw.append(ExtractedCandidate(place_name=name, address=addr, raw_source="CAPTION", priority=2))
        else:
            parts = [p.strip() for p in re.split(r"\s*[-–:]\s*", chunk, maxsplit=1)]
            name = _clean_span(parts[0])
            addr = _clean_span(parts[1]) if len(parts) > 1 and _is_valid_address(parts[1], chunk) else ""
            if _is_good_name(name) or addr:
                raw.append(ExtractedCandidate(place_name=name or addr, address=addr, raw_source="CAPTION", priority=2))

    # 3. OCR line pairs (inline "Name - Address" or adjacent non-noise venue line + address line)
    ocr_lines = [ln.strip() for ln in (ocr or "").splitlines() if len(ln.strip()) >= 3]
    for idx, line in enumerate(ocr_lines):
        m_addr = _ADDRESS_REGEX.search(line)
        if m_addr and _is_valid_address(m_addr.group(1), line):
            addr = _clean_span(m_addr.group(1))
            inline_prefix = _clean_span(line[: m_addr.start()])
            inline_prefix = re.sub(r"^(?:số|địa chỉ|đ/c|đc|cs\s*\d*|cn\s*\d*)\s*:?\s*", "", inline_prefix, flags=re.IGNORECASE).strip()
            name = ""
            if _is_good_name(inline_prefix):
                name = inline_prefix
            else:
                for back in (1, 2):
                    if idx - back >= 0:
                        prev_ln = ocr_lines[idx - back]
                        prev_m = _ADDRESS_REGEX.search(prev_ln)
                        if prev_m and _is_valid_address(prev_m.group(1), prev_ln):
                            break
                        if _is_good_name(prev_ln):
                            name = _clean_span(prev_ln)
                            break
            raw.append(
                ExtractedCandidate(
                    place_name=name if name else addr,
                    address=addr,
                    raw_source="OCR",
                    priority=3 if name else 4,
                )
            )
        else:
            m_ven = _VENUE_REGEX.search(line)
            if m_ven:
                vname = _clean_span(m_ven.group(1))
                if _is_good_name(vname):
                    raw.append(ExtractedCandidate(place_name=vname, address="", raw_source="OCR", priority=6))

    # 4. Caption, STT, Comments venue & address mentions
    for src_name, txt, addr_pri, ven_pri in [
        ("CAPTION", caption, 3, 5),
        ("STT", stt, 5, 7),
        ("COMMENT", comments, 6, 8),
    ]:
        if not txt:
            continue
        for m in _ADDRESS_REGEX.finditer(txt):
            addr = _clean_span(m.group(1))
            ctx = txt[max(0, m.start() - 40) : m.end()]
            if _is_valid_address(addr, ctx):
                prefix_slice = re.split(r"[\n.!?;]", txt[max(0, m.start() - 45) : m.start()])[-1]
                m_pv = _VENUE_REGEX.search(prefix_slice)
                name = _clean_span(m_pv.group(1)) if m_pv and _is_good_name(m_pv.group(1)) else addr
                raw.append(ExtractedCandidate(place_name=name, address=addr, raw_source=src_name, priority=addr_pri))
        for m in _VENUE_REGEX.finditer(txt):
            name = _clean_span(m.group(1))
            if _is_good_name(name):
                raw.append(ExtractedCandidate(place_name=name, address="", raw_source=src_name, priority=ven_pri))

    # Sort trusted & paired candidates first so menu/comment noise cannot crowd out real targets
    raw.sort(key=lambda c: (c.priority, 0 if c.address else 1, -int(bool(_HAS_VENUE_WORD.search(c.place_name)))))

    # Fuzzy merge duplicates, keeping richest (best name + longest valid address)
    merged: list[ExtractedCandidate] = []
    for cand in raw:
        if len(cand.place_name) < 3:
            continue
        matched = False
        for existing in merged:
            same_name = _is_similar(cand.place_name, existing.place_name)
            same_addr = _same_address(cand.address, existing.address)
            if same_name or same_addr:
                if cand.address and (not existing.address or len(cand.address) > len(existing.address) + 4):
                    existing.address = cand.address
                if _name_quality(cand) > _name_quality(existing):
                    existing.place_name = cand.place_name
                if cand.priority < existing.priority:
                    existing.priority = cand.priority
                    existing.raw_source = cand.raw_source
                matched = True
                break
        if not matched:
            merged.append(cand)

    # Cross-attach: if there is a trusted POI/Caption name without an address and a lone address-only candidate, pair them
    named_no_addr = [c for c in merged if c.raw_source in {"POI", "CAPTION"} and not c.address]
    addr_only = [c for c in merged if strip_accents_lower(c.place_name) == strip_accents_lower(c.address) and c.address]
    if len(named_no_addr) == 1 and len(addr_only) == 1:
        named_no_addr[0].address = addr_only[0].address
        merged.remove(addr_only[0])

    # Drop duplicate lone venues once we already have rich paired candidates
    return merged[:max_candidates]
