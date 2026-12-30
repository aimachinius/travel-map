"""Automated Backend Unit, Integration, Security & API Boundary Test Suite for FoodSpot."""

import uuid
import httpx
import pytest

from app.services.geocoding_service import ArcGISGeocoder
from app.services.vpr_service import VprService, VprServiceError

BASE_URL = "http://127.0.0.1:8000"


@pytest.fixture(scope="module")
def client():
    with httpx.Client(base_url=BASE_URL, timeout=20.0) as c:
        yield c


@pytest.fixture(scope="module")
def auth_headers(client: httpx.Client):
    """Register a fresh test user and return Bearer auth headers."""
    uid = uuid.uuid4().hex[:8]
    email = f"pytest_{uid}@foodspot.vn"
    username = f"pytest_{uid}"
    password = "TestPassword123!"

    reg = client.post(
        "/api/v1/auth/register",
        json={"username": username, "email": email, "password": password, "full_name": "Pytest User"},
    )
    assert reg.status_code in (200, 201), f"Register failed: {reg.status_code} {reg.text}"

    login = client.post(
        "/api/v1/auth/login",
        json={"username_or_email": email, "password": password},
    )
    assert login.status_code == 200, f"Login failed: {login.status_code} {login.text}"
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}", "X-Test-Email": email, "X-Test-Username": username}


# =============================================================================
# 1. KIỂM THỬ ĐƠN VỊ & TÍCH HỢP BACKEND (UNIT & INTEGRATION)
# =============================================================================

def test_01_health_check(client: httpx.Client):
    res = client.get("/api/v1/health")
    assert res.status_code == 200
    data = res.json()
    assert data.get("status") in ("ok", "healthy")


def test_02_unit_geocoder_sub_queries():
    queries = ArcGISGeocoder.generate_sub_queries("K280/23 Hoàng Diệu, Hải Châu, Đà Nẵng")
    assert isinstance(queries, list)
    assert len(queries) >= 1
    assert any("Hoàng Diệu" in q for q in queries)


def test_03_unit_vpr_extension_and_uuid():
    assert VprService.validate_extension("quan_cafe.jpg", "image") == ".jpg"
    assert VprService.validate_extension("review_quan.mp4", "video") == ".mp4"
    with pytest.raises(VprServiceError):
        VprService.validate_extension("malware.exe", "image")
    valid_uuid = str(uuid.uuid4())
    assert VprService.try_parse_uuid(valid_uuid) is not None
    assert VprService.try_parse_uuid("venue_001") is None


def test_04_auth_me_with_valid_jwt(client: httpx.Client, auth_headers: dict):
    res = client.get("/api/v1/auth/me", headers={"Authorization": auth_headers["Authorization"]})
    assert res.status_code == 200
    body = res.json()
    assert body["email"] == auth_headers["X-Test-Email"]


def test_05_places_hot_returns_valid_list(client: httpx.Client):
    res = client.get("/api/v1/places/hot?limit=10")
    assert res.status_code == 200
    data = res.json()
    assert isinstance(data, list)


def test_06_places_nearby_postgis_query(client: httpx.Client):
    res = client.get("/api/v1/places/nearby-videos?lat=16.0544&lon=108.2022&radius_km=5")
    assert res.status_code == 200
    data = res.json()
    assert isinstance(data, (list, dict))


def test_07_places_search_vietnamese_unaccent(client: httpx.Client):
    res = client.get("/api/v1/places/search?q=banh%20xeo")
    assert res.status_code == 200
    data = res.json()
    assert isinstance(data, list)


def test_08_saved_places_toggle_no_duplicate(client: httpx.Client, auth_headers: dict):
    headers = {"Authorization": auth_headers["Authorization"]}
    hot = client.get("/api/v1/places/hot?limit=1").json()
    if not hot:
        pytest.skip("No places in DB to test saved toggle")
    place_id = hot[0]["id"]

    r1 = client.post(f"/api/v1/saved/places/{place_id}", headers=headers)
    assert r1.status_code in (200, 201)
    # Saving twice must not duplicate
    r2 = client.post(f"/api/v1/saved/places/{place_id}", headers=headers)
    assert r2.status_code in (200, 201)

    listed = client.get("/api/v1/saved/places", headers=headers)
    assert listed.status_code == 200
    items = listed.json()
    ids = [p.get("place_id") or p.get("id") or (p.get("place") or {}).get("id") for p in items]
    assert ids.count(place_id) == 1

    r_del = client.delete(f"/api/v1/saved/places/{place_id}", headers=headers)
    assert r_del.status_code in (200, 204)


# =============================================================================
# 2. KIỂM THỬ BẢO MẬT & BIÊN API (SECURITY & BOUNDARY)
# =============================================================================

def test_09_register_duplicate_email_rejected(client: httpx.Client, auth_headers: dict):
    res = client.post(
        "/api/v1/auth/register",
        json={
            "username": f"other_{uuid.uuid4().hex[:6]}",
            "email": auth_headers["X-Test-Email"],
            "password": "TestPassword123!",
        },
    )
    assert res.status_code in (400, 409)


def test_10_login_wrong_password_rejected(client: httpx.Client, auth_headers: dict):
    res = client.post(
        "/api/v1/auth/login",
        json={"username_or_email": auth_headers["X-Test-Email"], "password": "WrongPassword!"},
    )
    assert res.status_code == 401


def test_11_submit_video_requires_auth(client: httpx.Client):
    res = client.post(
        "/api/v1/videos/submit",
        json={"video_url": "https://www.tiktok.com/@foodspot/video/7123456789012345678"},
    )
    assert res.status_code == 401


def test_12_submit_video_blocks_ssrf_localhost(client: httpx.Client, auth_headers: dict):
    res = client.post(
        "/api/v1/videos/submit",
        headers={"Authorization": auth_headers["Authorization"]},
        json={"video_url": "http://127.0.0.1:8000/tiktok.com/video/1234567890"},
    )
    assert res.status_code == 422


def test_13_submit_video_blocks_ssrf_substring_bypass(client: httpx.Client, auth_headers: dict):
    res = client.post(
        "/api/v1/videos/submit",
        headers={"Authorization": auth_headers["Authorization"]},
        json={"video_url": "https://evil.example.com/redirect?url=tiktok.com/video/123456"},
    )
    assert res.status_code == 422


def test_14_submit_video_blocks_userinfo_url(client: httpx.Client, auth_headers: dict):
    res = client.post(
        "/api/v1/videos/submit",
        headers={"Authorization": auth_headers["Authorization"]},
        json={"video_url": "https://attacker:pass@www.tiktok.com/@user/video/123456789"},
    )
    assert res.status_code == 422


def test_15_analysis_status_idor_blocked(client: httpx.Client, auth_headers: dict):
    fake_run_id = str(uuid.uuid4())
    res = client.get(
        f"/api/v1/videos/analysis/{fake_run_id}",
        headers={"Authorization": auth_headers["Authorization"]},
    )
    assert res.status_code == 404


def test_16_place_detail_not_found_and_invalid_uuid(client: httpx.Client):
    res_404 = client.get(f"/api/v1/places/{uuid.uuid4()}")
    assert res_404.status_code == 404
    res_422 = client.get("/api/v1/places/not-a-valid-uuid")
    assert res_422.status_code == 422


def test_17_visual_search_requires_auth(client: httpx.Client):
    res = client.post(
        "/api/v1/places/visual-search",
        files={"images": ("test.jpg", b"\xff\xd8\xff\xe0test", "image/jpeg")},
    )
    assert res.status_code == 401


def test_18_visual_search_rejects_invalid_and_mixed_media(client: httpx.Client, auth_headers: dict):
    headers = {"Authorization": auth_headers["Authorization"]}
    # Invalid extension (.exe)
    res_bad = client.post(
        "/api/v1/places/visual-search",
        headers=headers,
        files={"images": ("script.exe", b"MZtest", "application/octet-stream")},
    )
    assert res_bad.status_code == 400

    # Empty payload (neither image nor video)
    res_empty = client.post(
        "/api/v1/places/visual-search",
        headers=headers,
    )
    assert res_empty.status_code in (400, 422)
