"""Step 1 — Automatic Candidate Extractor from Caption/POI, STT, OCR, and Comments.

Extracts candidate (place_name, address) pairs using general Vietnamese
address/venue patterns, accented administrative cues (preventing false matches
such as 'quán' -> 'quận' or 'tặng' -> 'tầng'), noise rejection (phone numbers,
prices, promos, opening hours, food item quantities, conversational clauses),
POI validation, branch-safe deduplication, trusted cross-attachment, and
redundant lone-venue pruning.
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
    r"(?:(?:p\d+[a-z]?[/-][a-z0-9]+)|\d+[a-z]?(?:[/-]\d+[a-z]?){0,2})\s+"
    r"(?:(?:đường|phố|ngõ|hẻm|kiệt|đ\.|p\.|quốc lộ|ql)\s*)?"
    r"[A-ZÀ-Ỹ][^\n,;|()#🕓⏰☎📞]{2,50}"
    r"(?:,\s*(?:phường|p\.|quận|q\.|tp\.?|thành phố|huyện|xã|thị xã|thị trấn|ktt|kdc|tỉnh)?\s*[A-ZÀ-Ỹ0-9][^\n;|()#🕓⏰☎📞]{1,35}){0,3}"
    r"|\b(?:tầng\s+(?:\d+[a-z]?|trệt|hầm|lửng|g|b\d)|(?:thôn|ấp|cổng\s*số|ngã\s*(?:ba|tư)|đối diện|kế\s*cổng\s*chào)\s+[A-ZÀ-Ỹ0-9])[^\n;|()#🕓⏰☎📞]{1,65}"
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
_VI_DIACRITICS = re.compile(r"[àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ]", flags=re.IGNORECASE)
_EMOJI_RE = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]")

# Keep accents when checking Vietnamese administrative cues so words like
# "quán" (shop), "quân", "tặng" (gift), "tĩnh" (in Hà Tĩnh), and "cho" (for)
# are never mistaken for "quận", "tầng", "tỉnh", or "chợ".
_EXPLICIT_ADDR_CUE_ACCENTED = re.compile(
    r"(\b(?:đường|phố|ngõ|hẻm|kiệt|quận|q\.\s*\d+|q\d+|phường|p\.\s*\d+|p\d+|"
    r"huyện|xã\s+[a-zà-ỹđ]|thôn\s+[a-zà-ỹđ]|ấp\s+[a-zà-ỹđ]|tỉnh\s+[a-zà-ỹđ]|"
    r"tp\.|thành phố|tầng\s*(?:\d+[a-z]?|trệt|hầm|lửng|g|b\d)|"
    r"quốc lộ|ql\s*\d+|ktt|kdc|cổng\s*số|ngã\s*(?:ba|tư)|đối diện|kế\s*cổng|"
    r"chợ\s+[a-zà-ỹđ]|chung cư|tttm|vincom|mall)\b|cmt8)",
    flags=re.IGNORECASE,
)
_EXPLICIT_ADDR_CUE_UNACCENTED = re.compile(
    r"(\b(?:duong\s+[a-z]|ngo\s+\d|hem\s+\d|kiet\s+\d|"
    r"quan\s+(?:\d+|hoan|ba|dong|hai|cau|thanh|tan|binh|go|phu|thu|son|ninh)|"
    r"phuong\s+(?:\d+|[a-z]{2,})|q\d+|p\d+|tang\s*\d+|ql\s*\d+|tp\.?\s*(?:hcm|hn|dn)|"
    r"ktt|kdc|cong\s*so|nga\s*(?:ba|tu)|doi dien|chung cu|tttm|vincom|mall)\b|cmt8)",
    flags=re.IGNORECASE,
)
_STARTS_WITH_ADDR_PREFIX = re.compile(
    r"^\s*(?:số|địa chỉ|đ/c|đc|đường|phố|ngõ|hẻm|kiệt|lô|ktt|kdc|"
    r"tầng\s+(?:\d+[a-z]?|trệt|hầm|lửng|g|b\d)|"
    r"thôn|ấp|cổng\s*số|ngã\s*(?:ba|tư)|đối diện|kế\s*(?:bên|cổng)|quốc lộ|ql\s*\d+)\b",
    flags=re.IGNORECASE,
)
_PHONE_CUE = re.compile(r"\b(dt|sdt|hotline|zalo|tel|lien he|lh|call)\b")
_PRICE_NOISE = re.compile(
    r"(\bvnd\b|\bdong\b|\bcanh\b|\bngan\b|\bnghin\b|\b\d+\s*xu\b|"
    r"(?<![/-])\b\d{1,4}k\b(?!\s+(?:ngo|hem|duong|pho|phuong|quan|nguyen|tran|le|pham|hoang|vo|bui|ly|phan|dang|huynh))|\b000\b|"
    r"/\s*(phan|suat|nguoi|cai|dia|bat|to|ly|coc|chai|lon|kg|gr|g|khoanh|o|xien|set|con|chen|cuon|cap|hop|banh)\b)"
)
_PROMO_NOISE = re.compile(
    r"(\bcam on\b|\btang\s*\d+|\bmua\s*\d+\s*tang\b|\bmien phi\b|\bfree\s*ship\b|"
    r"\bphi ship\b|\bship hang\b|\bgia app\b|\bgiam\s*\d+\s*%|\bsale\b|\bhoan tien\b|"
    r"\bfollow\b|\binbox\b|\bcomment\b|\btiktok\b|\bnhieu nguoi\b|\brcm\b|\brecommend\b)"
)
_PHONE_NUMBER = re.compile(r"\b(?:0|\+?84)\d(?:[\s.-]?\d){6,9}\b|\b\d{3,4}[\s.-]\d{3,4}[\s.-]\d{3,4}\b")
_TIME_NOISE = re.compile(
    r"(\bthu\s*[2-7]\b|\bchu nhat\b|\bden thu\b|\bmo cua\b|\bnghi\b|"
    r"\b24\s*h\b|\b24/7\b|\btu\s+(?:sang|trua|chieu|toi)\b|\bden\s+(?:sang|trua|chieu|toi)\b|"
    r"\b\d{1,2}\s*h\s*\d{0,2}\b|\b\d{1,2}[:.]\d{2}\s*[-–~]\s*\d{1,2}|\bam\b|\bpm\b|"
    r"\b(gio|phut|giay|ngay|thang|nam|tuan|mung)\b)"
)
_NON_ADDR_AFTER_NUM_ACCENTED = re.compile(
    r"^\s*\d+[a-z]?(?:[.,/-]\d+)*\s+"
    r"(suất|phần|người|bạn|đứa|con|cái|miếng|viên|quả|trứng|ly|cốc|chai|lon|"
    r"bát|tô|đĩa|chén|xiên|ổ|cuốn|mâm|nồi|set|combo|bò|gà|vịt|heo|lợn|tôm|cua|cá|"
    r"chân|cánh|lòng|mực|ốc|gỏi|nộm|nem|bánh|trà|cà phê|soda|bia|rượu|nước|"
    r"lẩu|lâu|bún|phở|cơm|xôi|cháo|mì|mỳ|miến|canh|súp|kem|chè|sữa|rau|sốt|sớt|"
    r"nướng|chiên|xào|hấp|luộc|quay|cay|ngọt|mặn|chua|"
    r"món|loại|vị|điểm|quán|quân|nhà|hàng|lần|chỗ|khu|sao|tiếng|giờ|tuổi|triệu|"
    r"trăm|chục|đôi|chiếc|hộp|túi|bịch|tặng|miễn phí|topping|vị trí|"
    r"bán|mua|ăn|uống|đi|đến|từ|về|và|hay|hoặc|là|có|lại|được|bị|cảm|xin|chào|mời|"
    r"chỉ|hơn|gần|khoảng|tầm|cỡ|đầu|cuối|giữa|sáng|trưa|chiều|tối|đêm|hôm|thêm|"
    r"gia|giá|toàn|thật|rất|siêu|cực|quá|này|kia|đó|vẫn|đang|đã|sẽ|cũng|"
    r"kiểu|cách|bước|lý do|chi nhánh|cơ sở|trạm|ngon|rẻ|mắc|đắt|khum|không|ko)\b"
)
_NEVER_STREET_FIRST_WORD = {
    "quán", "quân", "tặng", "suất", "phần", "combo", "set", "cảm", "phí", "giá",
    "tiếng", "giờ", "phút", "tuổi", "toàn", "lại", "từ", "bán", "mua", "chân",
    "soda", "tháng", "năm", "tuần", "ngày", "món", "vịt",
}
_GENERIC_AREAS = {
    "viet nam", "vietnam", "ha noi", "hanoi", "ha noi city", "hanoi city",
    "ho chi minh", "ho chi minh city", "tp hcm", "tphcm", "thanh pho ho chi minh",
    "sai gon", "saigon", "da nang", "danang", "hue", "tp hue", "nha trang",
    "can tho", "hai phong", "bien hoa", "quy nhon", "hoi an", "da lat", "dalat",
    "vung tau", "quang ngai", "quang tri", "cao bang", "ha tinh", "binh dinh",
    "an giang", "dong nai", "quang nam",
}
_GENERIC_DISTRICT = re.compile(
    r"^(district|quan|q\.?|phuong|p\.?|go vap|binh thanh|tan binh|thu duc|"
    r"hoan kiem|ba dinh|dong da|hai ba trung|cau giay)\s*\d*$"
)
_TRAILING_TIME_STRIP = re.compile(
    r"\s*(?:🕓|⏰|☎|📞|\bmo cua\b|\bmở cửa\b|\bopen\b|\b\d{1,2}[:h]\d{2}\s*[-–]).*$",
    flags=re.IGNORECASE,
)
_TRAILING_STT_CLAUSE = re.compile(
    r"\s+\b(?:với mình|mình thấy|là nhà hàng|là quán|mọi người|các bạn|bạn nào|"
    r"bạn thích|quán thì|quán này mà|ở đây|bán từ|giá chỉ|ngon lắm|siêu ngon|"
    r"nhà đồn|nên là|nhưng mà|mà mình|tui thấy|mỗi tội)\b.*$",
    flags=re.IGNORECASE,
)
_HAS_VOWEL = re.compile(r"[aeiouy]")
_COMMENT_NOISE = re.compile(r"\b(khum|ko a|khong a|vay a|v a|nhi|nha mn|mn oi|review di|xin gia|xin menu)\b")
_CONVERSATIONAL_NAME_RE = re.compile(
    r"(^\s*(?:\d+\s+)?quán\s+(?:này|thì|ngon|bán|núp|từ|ruột|tủ|quen|đó|kia|ở|đông|nổi|xịn|đẹp|nhỏ|to|lớn|mới|cũ|rẻ)\b|"
    r"\b(?:nhưng|cả nhà|mọi người|cực kỳ|thì không|công nhận|vậy luôn|nuôi con|rồi vô|lun nha|bán chung)\b)",
    flags=re.IGNORECASE,
)
_CONVERSATIONAL_TAIL_RE = re.compile(r"\b(nha|nhe|nha mn|lun|luon|ca nha|moi nguoi|oi|vay|ne|roi vo)\s*$")
_MEANINGFUL_STOP = {"quan", "tiem", "nha", "hang", "an", "ngon", "co", "so", "duong", "pho", "phuong"}


@dataclass
class ExtractedCandidate:
    place_name: str
    address: str
    raw_source: str
    priority: int = 5


def _has_explicit_addr_cue(text: str) -> bool:
    if not text:
        return False
    if _VI_DIACRITICS.search(text):
        return bool(_EXPLICIT_ADDR_CUE_ACCENTED.search(text))
    return bool(_EXPLICIT_ADDR_CUE_UNACCENTED.search(text))


def _starts_with_addr_prefix(text: str) -> bool:
    return bool(text and _STARTS_WITH_ADDR_PREFIX.search(text))


def _trim_stt_tail(text: str) -> str:
    """Trim trailing conversational STT clause only if >= 2 words and >= 6 chars remain."""
    trimmed = _TRAILING_STT_CLAUSE.sub("", text).strip(" -–—:;,.|•·")
    if len(trimmed) >= 6 and len(trimmed.split()) >= 2:
        return trimmed
    return text


def _clean_span(text: str) -> str:
    text = re.sub(r"#\S+", " ", text or "")
    text = _EMOJI_RE.sub(" ", text)
    text = _TRAILING_TIME_STRIP.sub("", text)
    text = _trim_stt_tail(text)
    text = re.sub(r"\s+", " ", text).strip(" -–—:;,.|•·%*/")
    return text


def _is_addr_only(cand: ExtractedCandidate) -> bool:
    if not cand.address:
        return False
    pn = strip_accents_lower(cand.place_name)
    pa = strip_accents_lower(cand.address)
    return pn == pa or (len(pn) >= 3 and pn in pa)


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

    has_cue = _has_explicit_addr_cue(cleaned)
    starts_prefix = _starts_with_addr_prefix(cleaned)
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
    if full_line and _PHONE_CUE.search(strip_accents_lower(full_line[: max(0, full_line.find(addr)) + 12])):
        if not has_cue:
            return False

    # Reject prices, promos, thank-you text, schedules, and chat questions
    if _PRICE_NOISE.search(norm) or _PROMO_NOISE.search(norm) or _COMMENT_NOISE.search(norm):
        return False
    if _TIME_NOISE.search(norm) and not starts_prefix:
        return False
    if _CONVERSATIONAL_TAIL_RE.search(norm) and not starts_prefix:
        return False

    # Reject age tokens like "80T bán ...", stray single lowercase letters ("3 r rất..."), or "4 X và Y" combos
    if re.match(r"^\d{1,3}[tT]\s+[a-zà-ỹđ]", cleaned):
        return False
    if re.match(r"^\d+\s+[a-zà-ỹđ]\s+[a-zà-ỹđ]", cleaned):
        return False
    if re.match(r"^\d+\s+\S+\s+và\b", cleaned, flags=re.IGNORECASE) and not starts_prefix:
        return False

    # Reject food counts / verbs / lowercase prose phrases after a leading number while keeping proper street names
    m_after = re.match(r"^\s*\d+[a-zA-Z]?(?:[.,/-]\d+[a-zA-Z]?)*\s+([A-ZÀ-Ỹa-zà-ỹđĐ]+)", cleaned)
    if m_after and not starts_prefix:
        first_word = m_after.group(1)
        first_low = first_word.lower()
        if first_low in _NEVER_STREET_FIRST_WORD:
            return False
        starts_proper = first_word[0].isupper() and not first_word.isupper()
        if not starts_proper and _NON_ADDR_AFTER_NUM_ACCENTED.match(cleaned.lower()):
            return False

    # Reject long conversational prose clauses disguised as street lines before the first comma
    first_seg = cleaned.split(",")[0].strip()
    first_seg_words = [w for w in first_seg.split() if re.search(r"[A-Za-zÀ-Ỹà-ỹđĐ0-9]", w)]
    if len(first_seg_words) > 8 and not starts_prefix:
        return False
    alpha_seg_words = [w for w in first_seg_words if re.match(r"^[A-Za-zÀ-Ỹà-ỹđĐ]", w)]
    if len(first_seg_words) >= 6 and len(alpha_seg_words) >= 4 and not starts_prefix:
        lower_ratio = sum(1 for w in alpha_seg_words if w[0].islower()) / len(alpha_seg_words)
        if lower_ratio >= 0.60:
            return False

    # Reject leading huge non-house numbers >= 5000 without slash or explicit address prefix
    m_num = re.match(r"^(\d+)", norm)
    if m_num and int(m_num.group(1)) >= 5000 and "/" not in cleaned and not starts_prefix:
        return False

    # Require alphabetic words to look pronounceable (filters random OCR junk)
    good_words = [
        w for w in alpha_words
        if _HAS_VOWEL.search(w) or w in {"tp", "ql", "hn", "hp", "sg", "dn", "bt", "gv", "cmt"}
    ]
    if len(good_words) < 2 and not has_cue:
        return False
    return True


def _is_good_name(name: str, *, allow_short_brand: bool = False) -> bool:
    cleaned = _clean_span(name)
    norm = strip_accents_lower(cleaned)
    if len(norm) < 3 or len(norm) > 65:
        return False
    if len(cleaned.split()) > 8:
        return False
    if _is_generic_area(norm):
        return False
    if _PHONE_CUE.search(norm) or _PRICE_NOISE.search(norm) or _PROMO_NOISE.search(norm) or _COMMENT_NOISE.search(norm):
        return False
    if _CONVERSATIONAL_NAME_RE.search(cleaned):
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
    if not allow_short_brand and len(words) == 1 and len(words[0]) <= 5 and not _HAS_VENUE_WORD.search(cleaned):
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
    first_part = re.sub(r"^(?:p\d+[a-z]?[/-][a-z0-9]+|\d+[a-z]?(?:[/-]\d+[a-z]?){0,2})\s+", "", first_part)
    first_part = re.sub(r"^(duong|pho|ngo|hem|kiet|d|p)\s+", "", first_part)
    return first_part.strip()


def _house_token(addr: str) -> str:
    first_part = strip_accents_lower(addr).split(",")[0].strip()
    m = re.search(r"\b(\d+[a-z]?(?:[/-]\d+[a-z]?){0,2})\b", first_part)
    return m.group(1) if m else ""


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
    sa, sb = _street_core(a), _street_core(b)
    ha, hb = _house_token(a), _house_token(b)
    if ha and hb and len(sa) >= 5 and len(sb) >= 5:
        street_ratio = SequenceMatcher(None, sa, sb).ratio()
        if street_ratio >= 0.84:
            # Allow exact match, 1-digit insert/delete ("24" vs "244"), or 1-char OCR substitution ("10/115" vs "19/115")
            if ha == hb:
                return True
            if (ha in hb or hb in ha) and abs(len(ha) - len(hb)) <= 1:
                return True
            if len(ha) == len(hb) and sum(c1 != c2 for c1, c2 in zip(ha, hb)) <= 1 and ("/" in ha or len(ha) >= 3):
                return True
            return False
    return _is_similar(a, b, threshold=0.80)


def _has_distinct_addresses(a: str, b: str) -> bool:
    return bool(a and b and not _same_address(a, b))


def _has_distinct_real_names(c1: ExtractedCandidate, c2: ExtractedCandidate) -> bool:
    """Keep two candidates at the exact same address separate only when both look like independent venues.

    Prevents OCR slogan/subtitle lines sitting above the same street address (e.g. "ĂN LÀ DÍNH" at "109 Trích Sài")
    from splitting into duplicate candidates while preserving co-located named venues.
    """
    if _is_addr_only(c1) or _is_addr_only(c2):
        return False
    n1, n2 = strip_accents_lower(c1.place_name), strip_accents_lower(c2.place_name)
    if len(n1) < 4 or len(n2) < 4:
        return False
    if _is_similar(c1.place_name, c2.place_name, threshold=0.68):
        return False
    both_trusted = c1.raw_source in {"POI", "CAPTION"} and c2.raw_source in {"POI", "CAPTION"}
    both_venue_kw = bool(_HAS_VENUE_WORD.search(c1.place_name) and _HAS_VENUE_WORD.search(c2.place_name))
    return both_trusted or both_venue_kw


def _name_quality(cand: ExtractedCandidate) -> tuple[int, int, int]:
    is_addr_only = 1 if _is_addr_only(cand) else 0
    has_venue = 1 if _HAS_VENUE_WORD.search(cand.place_name) else 0
    from_trusted = 1 if cand.raw_source in {"POI", "CAPTION"} else 0
    return (1 - is_addr_only, from_trusted + has_venue, -abs(len(cand.place_name) - 22))


def _make_candidate(name: str, address: str, raw_source: str, priority: int) -> ExtractedCandidate:
    pn = strip_accents_lower(name)
    pa = strip_accents_lower(address)
    # If the parsed "name" is only a fragment of its own address (e.g. "ĐAI HÀNH" inside "857B LE DAI HANH"),
    # mark it cleanly as address-only so deduplication merges it with the real venue name.
    if address and (not name or pn in pa):
        name = address
    return ExtractedCandidate(place_name=name, address=address, raw_source=raw_source, priority=priority)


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
    if addr and (_is_generic_area(addr) or not _is_valid_address(addr)):
        addr = ""
    if not _is_good_name(text, allow_short_brand=True) and not _is_valid_address(text):
        return None
    return _make_candidate(name=text, address=addr, raw_source="POI", priority=1)


def _is_redundant_lone_venue(lone: ExtractedCandidate, paired: list[ExtractedCandidate]) -> bool:
    lone_tokens = [
        t for t in re.findall(r"[a-z0-9]+", strip_accents_lower(lone.place_name))
        if len(t) >= 2 and t not in _MEANINGFUL_STOP
    ]
    for p in paired:
        if _is_similar(lone.place_name, p.place_name, threshold=0.72):
            return True
        if lone_tokens:
            p_tokens = set(re.findall(r"[a-z0-9]+", strip_accents_lower(f"{p.place_name} {p.address}")))
            overlap = sum(1 for t in lone_tokens if t in p_tokens) / len(lone_tokens)
            if overlap >= 0.80:
                return True
    return False


def extract_candidates(
    *,
    caption: str = "",
    poi_text: str = "",
    poi_address: str = "",
    stt: str = "",
    ocr: str = "",
    comments: str = "",
    max_candidates: int = 20,
) -> list[ExtractedCandidate]:
    """Extract and branch-safely deduplicate place/address candidates across all modalities."""
    raw: list[ExtractedCandidate] = []

    # 1. Explicit TikTok POI (validated, skipping broad city/country-only pins)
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
            name = prefix if _is_good_name(prefix, allow_short_brand=True) else addr
            raw.append(_make_candidate(name=name, address=addr, raw_source="CAPTION", priority=2))
        else:
            parts = [p.strip() for p in re.split(r"\s*[-–:]\s*", chunk, maxsplit=1)]
            name = _clean_span(parts[0])
            addr = _clean_span(parts[1]) if len(parts) > 1 and _is_valid_address(parts[1], chunk) else ""
            if _is_good_name(name, allow_short_brand=True) or addr:
                raw.append(_make_candidate(name=name or addr, address=addr, raw_source="CAPTION", priority=2))

    # 3. OCR line pairs (inline "Name - Address" or adjacent non-noise venue line + address line)
    ocr_lines = [ln.strip() for ln in (ocr or "").splitlines() if len(ln.strip()) >= 3]
    for idx, line in enumerate(ocr_lines):
        m_addr = _ADDRESS_REGEX.search(line)
        if m_addr and _is_valid_address(m_addr.group(1), line):
            addr = _clean_span(m_addr.group(1))
            inline_prefix = _clean_span(line[: m_addr.start()])
            inline_prefix = re.sub(
                r"^(?:số|địa chỉ|đ/c|đc|cs\s*\d*|cn\s*\d*)\s*:?\s*",
                "",
                inline_prefix,
                flags=re.IGNORECASE,
            ).strip()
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
                _make_candidate(
                    name=name if name else addr,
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
                raw.append(_make_candidate(name=name, address=addr, raw_source=src_name, priority=addr_pri))
        for m in _VENUE_REGEX.finditer(txt):
            name = _clean_span(m.group(1))
            if _is_good_name(name):
                raw.append(ExtractedCandidate(place_name=name, address="", raw_source=src_name, priority=ven_pri))

    # Sort trusted & paired candidates first so menu/comment noise cannot crowd out real targets
    raw.sort(key=lambda c: (c.priority, 0 if c.address else 1, -int(bool(_HAS_VENUE_WORD.search(c.place_name)))))

    # Branch-safe fuzzy merge: never merge two candidates that both carry distinct valid addresses,
    # and never merge two distinct named venues sharing only an address string.
    merged: list[ExtractedCandidate] = []
    for cand in raw:
        if len(cand.place_name) < 3:
            continue
        matched = False
        for existing in merged:
            same_name = _is_similar(cand.place_name, existing.place_name)
            same_addr = _same_address(cand.address, existing.address)
            can_merge_by_name = same_name and not _has_distinct_addresses(cand.address, existing.address)
            can_merge_by_addr = same_addr and not _has_distinct_real_names(cand, existing)
            if can_merge_by_name or can_merge_by_addr:
                if cand.address and (
                    not existing.address
                    or (cand.priority <= existing.priority and len(cand.address) > len(existing.address) + 4)
                ):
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

    # Cross-attach: only pair a lone trusted POI/Caption name (without address) with a lone address-only
    # candidate extracted from CAPTION or OCR (never from stray COMMENT/STT text).
    named_no_addr = [c for c in merged if c.raw_source in {"POI", "CAPTION"} and not c.address]
    addr_only = [c for c in merged if _is_addr_only(c) and c.raw_source in {"CAPTION", "OCR"}]
    if len(named_no_addr) == 1 and len(addr_only) == 1:
        named_no_addr[0].address = addr_only[0].address
        merged.remove(addr_only[0])

    # Drop redundant lone venue mentions (no address) and duplicate address-only spans covered by a paired candidate
    paired = [c for c in merged if c.address and not _is_addr_only(c)]
    pruned: list[ExtractedCandidate] = []
    for cand in merged:
        if not cand.address and paired and _is_redundant_lone_venue(cand, paired):
            continue
        if _is_addr_only(cand) and any(_same_address(cand.address, p.address) for p in paired):
            continue
        pruned.append(cand)

    return pruned[:max_candidates]
