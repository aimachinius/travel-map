"""Unit Test — Nhận diện thành phố chủ đạo & lọc địa chỉ rác (2-Pass City Context)."""

from app.services.analysis_service import (
    _detect_city_in_text,
    _infer_dominant_city,
    _is_garbage_address,
)


def test_detect_city_standard_names():
    assert _detect_city_in_text("280 Hoàng Diệu, Hải Châu, Đà Nẵng") == "Đà Nẵng"
    assert _detect_city_in_text("118 Phố Trấn Vũ, Ba Đình, Hà Nội") == "Hà Nội"
    assert _detect_city_in_text("7 Phan Văn Trị, Bình Thạnh, TP. Hồ Chí Minh") == "Hồ Chí Minh"


def test_detect_city_short_suffixes():
    assert _detect_city_in_text("77/6 Trần Khánh Dư, ĐN") == "Đà Nẵng"
    assert _detect_city_in_text("34 Ngọc Khánh, HN") == "Hà Nội"
    assert _detect_city_in_text("12 Nguyễn Huệ, HCM") == "Hồ Chí Minh"


def test_detect_city_hue_word_boundary():
    """Đảm bảo chữ 'thuế' KHÔNG bị nhận nhầm là thành phố 'Huế'."""
    assert _detect_city_in_text("Cục thuế quận Hải Châu, 123 Nguyễn Văn Linh") is None
    assert _detect_city_in_text("15 Lê Lợi, TP Huế") == "Huế"


def test_is_garbage_address_filters_timestamps():
    assert _is_garbage_address("16:00 - Bánh bèo nậm lọc") is True
    assert _is_garbage_address("08:30: mở cửa bán sáng") is True
    assert _is_garbage_address("120 Lê Lợi, Hải Châu, Đà Nẵng") is False
    assert _is_garbage_address("") is False


def test_infer_dominant_city_clear_majority():
    restaurants = [
        ({"name": "Quán A", "address": "280 Hoàng Diệu, Đà Nẵng"}, True),
        ({"name": "Quán B", "address": "115 Lý Tử Tấn"}, True),
        ({"name": "Quán C", "address": "16:00 - Quán ăn vặt"}, True),
    ]
    geos = [
        (16.059, 108.217, "280 Đường Hoàng Diệu, Hải Châu, Đà Nẵng, VNM"),
        (16.071, 108.234, "115 Đường Lý Tử Tấn, Sơn Trà, Đà Nẵng, VNM"),
        (10.776, 106.700, "Hồ Chí Minh, VNM"),  # địa chỉ rác bị bỏ qua khi vote
    ]
    assert _infer_dominant_city(restaurants, geos) == "Đà Nẵng"


def test_infer_dominant_city_returns_none_on_tie():
    restaurants = [
        ({"name": "Quán A", "address": "10 Lê Lợi, Đà Nẵng"}, True),
        ({"name": "Quán B", "address": "20 Phố Huế, Hà Nội"}, True),
    ]
    geos = [
        (16.068, 108.221, "10 Đường Lê Lợi, Đà Nẵng, VNM"),
        (21.015, 105.852, "20 Phố Huế, Hà Nội, VNM"),
    ]
    assert _infer_dominant_city(restaurants, geos) is None
