"""Unit Test — Chống trùng quán (3 tầng) & bóc tách nhiều quán Foodtour từ AI Module 1."""

from app.services.analysis_service import (
    _extract_m1_restaurants,
    _extract_primary_house_number,
    _extract_street_names,
    _haversine_meters,
    _normalize_match_text,
)


def test_normalize_match_text():
    assert _normalize_match_text("  Bánh Xèo,  Bà Dưỡng. ") == "bánh xèo bà dưỡng"
    assert _normalize_match_text(None) == ""


def test_haversine_meters_accuracy():
    # Cùng tọa độ -> 0 m
    assert _haversine_meters(16.0591, 108.2170, 16.0591, 108.2170) == 0.0
    # 2 điểm sát nhau quanh Bánh Xèo Bà Dưỡng (~113 m)
    dist_near = _haversine_meters(16.059133, 108.216992, 16.058110, 108.217044)
    assert 100.0 <= dist_near <= 130.0
    # Đà Nẵng <-> Hà Nội (> 600 km)
    dist_far = _haversine_meters(16.0544, 108.2022, 21.0285, 105.8542)
    assert dist_far > 600_000.0


def test_extract_primary_house_number():
    assert _extract_primary_house_number("K280/23 Hoàng Diệu, Hải Châu") == "280"
    assert _extract_primary_house_number("Kiệt 280 Đường Hoàng Diệu, Đà Nẵng") == "280"
    assert _extract_primary_house_number("42 Phan Châu Trinh, Đà Nẵng") == "42"
    assert _extract_primary_house_number("K77/6 Trần Khánh Dư, Đà Nẵng") == "77"
    assert _extract_primary_house_number("Đường Hoàng Diệu, Hải Châu, Đà Nẵng") is None
    assert _extract_primary_house_number("16:00 - mở cửa chiều") is None


def test_extract_street_names_intersection():
    s1 = _extract_street_names("K280/23 Hoàng Diệu, Bình Hiên, Hải Châu, Đà Nẵng")
    s2 = _extract_street_names("Đường Hoàng Diệu, Bình Hiên, Hải Châu, Đà Nẵng")
    s3 = _extract_street_names("Đường Lê Duẩn, Hải Châu, Đà Nẵng")
    assert "hoàng diệu" in (s1 & s2)
    assert not (s1 & s3)


def test_extract_m1_restaurants_foodtour_dedupe_and_filter_unknown():
    payload = {
        "primary_targets": [
            {"name": "UNKNOWN", "address": "Đà Nẵng"},
            {"name": "Bánh Xèo Bà Dưỡng", "address": "K280/23 Hoàng Diệu", "role_prediction": "SUPPORTING"},
            {"name": "Mì Quảng Bà Dinh", "address": "123 Hoàng Diệu", "role_prediction": "PRIMARY_REVIEW_TARGET"},
            {"name": "bánh xèo bà dưỡng", "address": "K280/23 Hoàng Diệu"},  # bản trùng
        ]
    }
    res = _extract_m1_restaurants(payload)
    assert len(res) == 2
    # PRIMARY_REVIEW_TARGET luôn đứng đầu danh sách
    assert res[0][0]["name"] == "Mì Quảng Bà Dinh"
    assert res[0][1] is True
    assert res[1][0]["name"] == "Bánh Xèo Bà Dưỡng"
    assert res[1][1] is True


def test_extract_m1_restaurants_uncertain_target_flag():
    payload = {
        "uncertain_targets": [
            {"name": "Quán Ăn Vặt", "address": "Chợ Cồn, Đà Nẵng"}
        ]
    }
    res = _extract_m1_restaurants(payload)
    assert len(res) == 1
    assert res[0][0]["name"] == "Quán Ăn Vặt"
    assert res[0][1] is False


def test_extract_m1_restaurants_empty_or_invalid():
    assert _extract_m1_restaurants({}) == []
    assert _extract_m1_restaurants({"primary_targets": [{"name": "N/A"}]}) == []
