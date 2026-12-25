import logging
import re
from typing import Any
import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)


class ArcGISGeocoder:
    """
    ArcGIS World Geocoding Service integration.
    Only uses ArcGIS World Geocoding Service (VNM countryCode).
    """

    @classmethod
    def generate_sub_queries(cls, raw_address: str) -> list[str]:
        if not raw_address or not raw_address.strip():
            return []

        # 1. Chuyển các dấu gạch ngang " - " thành dấu phẩy ", "
        addr = re.sub(r"\s+-\s+", ", ", raw_address.strip())
        addr = re.sub(r"-\s+", ", ", addr)

        # 2. Áp dụng từ điển Regex mở rộng viết tắt tiếng Việt
        replacements = [
            (r"\btphcm\b", "Hồ Chí Minh"),
            (r"\btp\.?\s*hcm\b", "Hồ Chí Minh"),
            (r"\bhn\b", "Hà Nội"),
            (r"\btp\.\s*", "Thành phố "),
            (r"\bq\.\s*", "Quận "),
            (r"\bp\.\s*", "Phường "),
            (r"\btx\.\s*", "Thị xã "),
            (r"\btt\.\s*", "Thị trấn "),
            (r"\bđ\.\s*", "Đường "),
            (r"\bng\.\s*", "Ngõ "),
            (r"\bh\.\s*", "Huyện "),
            (r"\bquận\s+phú\b", "Quận Phú Nhuận"),
            (r"\bphú\s+nhuận\b", "Phú Nhuận"),
            (r"\bbình\s+thạnh\b", "Bình Thạnh"),
            (r"\bgò\s+vấp\b", "Gò Vấp"),
            (r"\btân\s+bình\b", "Tân Bình"),
            (r"\btân\s+phú\b", "Tân Phú"),
        ]

        normalized = addr
        for pattern, repl in replacements:
            normalized = re.sub(pattern, repl, normalized, flags=re.IGNORECASE)

        # Bóc tách số nhà ở đầu chuỗi (ví dụ: "34 Ngọc Khánh, Ba Đình, Hà Nội" -> house_num="34", rest="Ngọc Khánh, Ba Đình, Hà Nội")
        queries: list[str] = [normalized]

        match_house = re.match(r"^(\d+[a-zA-Z0-9\/\-]*)\s+([^,]+)(?:,\s*(.+))?$", normalized)
        if match_house:
            house_num = match_house.group(1)
            street = match_house.group(2).strip()
            rest = match_house.group(3).strip() if match_house.group(3) else ""

            # Thêm tiền tố "Đường" nếu chưa có
            if not re.match(r"^(đường|phố|ngõ|ngách|hẻm|đại lộ)\b", street, flags=re.IGNORECASE):
                optimized_street = f"Đường {street}"
            else:
                optimized_street = street

            if rest:
                query_with_street = f"{house_num} {optimized_street}, {rest}"
            else:
                query_with_street = f"{house_num} {optimized_street}"

            if query_with_street not in queries:
                queries.insert(0, query_with_street)

        return queries

    @classmethod
    def extract_house_number(cls, address: str) -> str | None:
        match = re.match(r"^(\d+[a-zA-Z0-9\/\-]*)", address.strip())
        return match.group(1) if match else None

    @classmethod
    async def geocode_address(
        cls,
        address: str,
        client: httpx.AsyncClient | None = None,
    ) -> tuple[float | None, float | None, str | None]:
        """
        Gọi ArcGIS findAddressCandidates với countryCode=VNM, maxLocations=5.
        Luật chọn ứng viên:
        - Ưu tiên 1: AddNum hoặc Match_addr/LongLabel chứa chính xác số nhà mục tiêu.
        - Ưu tiên 2: Ứng viên đầu tiên có score >= 80.
        Trả về (latitude, longitude, normalized_address).
        """
        if not address or not address.strip():
            return None, None, None

        sub_queries = cls.generate_sub_queries(address)
        target_house_num = cls.extract_house_number(address)

        should_close = False
        if client is None:
            client = httpx.AsyncClient(timeout=30.0)
            should_close = True

        try:
            for query in sub_queries:
                params = {
                    "f": "json",
                    "singleLine": query,
                    "countryCode": "VNM",
                    "maxLocations": 5,
                    "outFields": "AddNum,Match_addr,LongLabel,Score,Type,Addr_type",
                }

                try:
                    response = await client.get(settings.ARCGIS_GEOCODE_URL, params=params)
                    if response.status_code != 200:
                        logger.warning(f"ArcGIS geocode status {response.status_code} for query: {query}")
                        continue

                    data = response.json()
                    candidates = data.get("candidates", [])
                    if not candidates:
                        continue

                    # Ưu tiên 1: Có số nhà khớp chính xác
                    if target_house_num:
                        for cand in candidates:
                            attrs = cand.get("attributes", {})
                            add_num = str(attrs.get("AddNum") or "")
                            match_addr = str(cand.get("address") or attrs.get("Match_addr") or "")
                            long_label = str(attrs.get("LongLabel") or "")

                            house_pattern = re.compile(rf"\b{re.escape(target_house_num)}\b", re.IGNORECASE)
                            if (
                                add_num.lower() == target_house_num.lower()
                                or house_pattern.search(match_addr)
                                or house_pattern.search(long_label)
                            ):
                                loc = cand.get("location", {})
                                lat = loc.get("y")
                                lon = loc.get("x")
                                norm_addr = attrs.get("LongLabel") or attrs.get("Match_addr") or cand.get("address")
                                if lat is not None and lon is not None:
                                    logger.info(f"ArcGIS house number match for '{address}': lat={lat}, lon={lon}")
                                    return float(lat), float(lon), norm_addr

                    # Ưu tiên 2: Ứng viên đầu tiên có score >= 80
                    for cand in candidates:
                        score = cand.get("score", 0)
                        if score >= 80:
                            loc = cand.get("location", {})
                            lat = loc.get("y")
                            lon = loc.get("x")
                            attrs = cand.get("attributes", {})
                            norm_addr = attrs.get("LongLabel") or attrs.get("Match_addr") or cand.get("address")
                            if lat is not None and lon is not None:
                                logger.info(f"ArcGIS score >= 80 ({score}) match for '{address}': lat={lat}, lon={lon}")
                                return float(lat), float(lon), norm_addr

                except Exception as ex:
                    logger.warning(f"Error querying ArcGIS for query '{query}': {ex}")

            logger.warning(f"Could not geocode address: {address}")
            return None, None, None

        finally:
            if should_close:
                await client.aclose()

    @classmethod
    async def reverse_geocode(
        cls,
        lat: float,
        lon: float,
        client: httpx.AsyncClient | None = None,
    ) -> dict[str, Any]:
        """
        Gọi ArcGIS reverseGeocode với location=lon,lat và langCode="vi"
        để lấy tên đường / địa danh.
        """
        should_close = False
        if client is None:
            client = httpx.AsyncClient(timeout=30.0)
            should_close = True

        try:
            params = {
                "f": "json",
                "location": f"{lon},{lat}",
                "langCode": "vi",
            }
            response = await client.get(settings.ARCGIS_REVERSE_GEOCODE_URL, params=params)
            if response.status_code == 200:
                data = response.json()
                address_info = data.get("address", {})
                match_addr = cls.clean_label(address_info.get("Match_addr", "") or address_info.get("LongLabel", ""))
                street = (address_info.get("Address", "") or address_info.get("Street", "")).strip()
                neighborhood = (address_info.get("Neighborhood", "") or "").strip()
                district = (address_info.get("District", "") or address_info.get("Subregion", "")).strip()
                city = (address_info.get("City", "") or "").strip()
                region = (address_info.get("Region", "") or "").strip()
                poi = (address_info.get("PlaceName", "") or address_info.get("ShortLabel", "")).strip()

                # Ưu tiên tên đường + phường/quận + thành phố (tránh hiển thị tên quán lạ ngẫu nhiên)
                primary_part = street or poi or neighborhood
                parts = [p for p in [primary_part, district, city, region] if p]
                dedup_parts: list[str] = []
                for p in parts:
                    if not any(p.lower() in ex.lower() or ex.lower() in p.lower() for ex in dedup_parts):
                        dedup_parts.append(p)
                clean_label = ", ".join(dedup_parts) if dedup_parts else match_addr

                return {
                    "label": clean_label or match_addr,
                    "match_addr": match_addr,
                    "street": street,
                    "district": district or city,
                    "city": region or city,
                    "poi": poi,
                }
            return {}
        except Exception as e:
            logger.warning(f"Error calling ArcGIS reverseGeocode for ({lat}, {lon}): {e}")
            return {}
        finally:
            if should_close:
                await client.aclose()

    @classmethod
    def clean_label(cls, raw: str | None) -> str:
        text = (raw or "").strip()
        text = re.sub(r",\s*\d{5,6}\s*,\s*(?:VNM|Vietnam|Việt Nam)$", "", text, flags=re.IGNORECASE)
        text = re.sub(r",\s*(?:VNM|Vietnam|Việt Nam)$", "", text, flags=re.IGNORECASE)
        return text.strip(" ,")

    @classmethod
    async def search_address_candidates(
        cls,
        query: str,
        near_lat: float | None = None,
        near_lon: float | None = None,
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        """
        Forward Geocoding cho ô nhập địa chỉ xuất phát:
        Hỗ trợ có dấu & không dấu, ưu tiên gần (near_lat, near_lon), loại bỏ kết quả rác/quốc gia chung.
        """
        if not query or len(query.strip()) < 2:
            return []

        sub_queries = cls.generate_sub_queries(query.strip())
        primary_query = sub_queries[0] if sub_queries else query.strip()

        # Nếu người dùng chỉ nhập tên đường (không có số nhà, chưa có chữ "Đường/Phố"),
        # truy vấn song song thêm "Đường <query>" để trả đầy đủ gợi ý đường gần khu vực (GEO-03)
        search_terms = [primary_query]
        if (
            not re.match(r"^\d+", primary_query)
            and not re.match(r"^(đường|phố|quận|phường|chợ|cầu|sân bay|bến xe)\b", primary_query, flags=re.IGNORECASE)
        ):
            search_terms.append(f"Đường {primary_query}")

        async def _query_one(term: str) -> list[dict[str, Any]]:
            params: dict[str, Any] = {
                "f": "json",
                "singleLine": term,
                "countryCode": "VNM",
                "langCode": "vi",
                "maxLocations": max(1, min(limit, 8)),
                "outFields": "Match_addr,LongLabel,ShortLabel,City,District,Subregion,Addr_type",
            }
            if near_lat is not None and near_lon is not None:
                params["location"] = f"{near_lon},{near_lat}"
            try:
                resp = await client.get(settings.ARCGIS_GEOCODE_URL, params=params)
                if resp.status_code != 200:
                    return []
                return resp.json().get("candidates", []) or []
            except Exception as ex:
                logger.warning(f"ArcGIS search_address_candidates error for '{term}': {ex}")
                return []

        import asyncio
        import math

        raw_candidates: list[dict[str, Any]] = []
        try:
            async with httpx.AsyncClient(timeout=6.0) as client:
                batches = await asyncio.gather(*[_query_one(t) for t in search_terms])
                for batch in batches:
                    raw_candidates.extend(batch)
        except Exception as ex:
            logger.warning(f"ArcGIS search_address_candidates gather error: {ex}")
            return []

        results: list[dict[str, Any]] = []
        seen_keys: set[str] = set()

        for cand in raw_candidates:
            score = float(cand.get("score") or 0)
            attrs = cand.get("attributes") or {}
            addr_type = str(attrs.get("Addr_type") or "")

            # Loại bỏ kết quả quá yếu hoặc chỉ khớp chung tên quốc gia (GEO-04)
            if score < 65:
                continue
            if addr_type.lower() in {"country", "countryname"}:
                continue

            loc = cand.get("location") or {}
            lat = loc.get("y")
            lon = loc.get("x")
            if lat is None or lon is None:
                continue

            full_label = cls.clean_label(
                attrs.get("LongLabel") or attrs.get("Match_addr") or cand.get("address")
            )
            short_name = cls.clean_label(
                attrs.get("ShortLabel") or cand.get("address") or full_label
            )
            if not full_label or full_label.lower() in {"vnm", "vietnam", "việt nam"}:
                continue

            dedup_key = f"{full_label.lower()}|{round(float(lat), 3)}|{round(float(lon), 3)}"
            if dedup_key in seen_keys:
                continue
            seen_keys.add(dedup_key)

            dist_km = 9999.0
            if near_lat is not None and near_lon is not None:
                dlat = math.radians(float(lat) - near_lat)
                dlon = math.radians(float(lon) - near_lon)
                a = (
                    math.sin(dlat / 2) ** 2
                    + math.cos(math.radians(near_lat))
                    * math.cos(math.radians(float(lat)))
                    * math.sin(dlon / 2) ** 2
                )
                dist_km = 6371.0 * 2 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1 - a)))

            results.append({
                "label": full_label,
                "short_name": short_name or full_label,
                "latitude": float(lat),
                "longitude": float(lon),
                "score": round(score, 1),
                "_dist_km": dist_km,
            })

        # Ưu tiên kết quả gần khu vực hiện tại trước (cùng thành phố < 30km) rồi tới điểm số
        if near_lat is not None and near_lon is not None:
            results.sort(key=lambda r: (0 if r["_dist_km"] <= 30 else 1, -r["score"], r["_dist_km"]))
        else:
            results.sort(key=lambda r: -r["score"])

        return [{k: v for k, v in r.items() if k != "_dist_km"} for r in results[:limit]]
