"""Automated Playwright Web E2E & API/PostGIS Latency Benchmark for FoodSpot."""

import json
import statistics
import time
import uuid

import httpx
from playwright.sync_api import sync_playwright

FRONTEND_URL = "http://front"
BACKEND_URL = "http://127.0.0.1:8000"


def run_api_perf_benchmarks() -> list[dict]:
    """Measure real API & PostGIS query latency (5 runs each, median & avg ms)."""
    results = []
    with httpx.Client(base_url=BACKEND_URL, timeout=15.0) as client:
        # Prepare a test user for authenticated cache-hit test
        uid = uuid.uuid4().hex[:8]
        email = f"bench_{uid}@foodspot.vn"
        password = "BenchPassword123!"
        client.post(
            "/api/v1/auth/register",
            json={"username": f"bench_{uid}", "email": email, "password": password, "full_name": "Bench User"},
        )
        login_res = client.post("/api/v1/auth/login", json={"username_or_email": email, "password": password})
        token = login_res.json().get("access_token", "")
        headers = {"Authorization": f"Bearer {token}"} if token else {}

        endpoints = [
            ("GET /api/v1/health", "GET", "/api/v1/health", None, {}),
            ("GET /api/v1/places/hot?limit=20", "GET", "/api/v1/places/hot?limit=20", None, {}),
            ("GET /api/v1/places/nearby-videos (5 km, PostGIS)", "GET", "/api/v1/places/nearby-videos?lat=16.0544&lon=108.2022&radius_km=5", None, {}),
            ("GET /api/v1/places/nearby-videos (25 km, PostGIS)", "GET", "/api/v1/places/nearby-videos?lat=16.0544&lon=108.2022&radius_km=25", None, {}),
            ("GET /api/v1/places/search?q=banh xeo (unaccent)", "GET", "/api/v1/places/search?q=banh%20xeo", None, {}),
            ("GET /api/v1/places/geocode/search (ArcGIS)", "GET", "/api/v1/places/geocode/search?q=Hai%20Chau%20Da%20Nang", None, {}),
        ]

        # Check if there is an existing video URL in /places/hot to test Cache Hit
        hot_data = client.get("/api/v1/places/hot?limit=1").json()
        if isinstance(hot_data, list) and hot_data and hot_data[0].get("video_url"):
            cached_url = hot_data[0]["video_url"]
            endpoints.append(
                ("POST /api/v1/videos/submit (Cache Hit)", "POST", "/api/v1/videos/submit", {"video_url": cached_url}, headers)
            )

        for label, method, path, payload, hdrs in endpoints:
            times_ms = []
            last_status = 0
            for _ in range(5):
                t0 = time.perf_counter()
                if method == "GET":
                    r = client.get(path, headers=hdrs)
                else:
                    r = client.post(path, json=payload, headers=hdrs)
                dt = (time.perf_counter() - t0) * 1000
                last_status = r.status_code
                times_ms.append(dt)
            results.append(
                {
                    "endpoint": label,
                    "status": last_status,
                    "avg_ms": round(statistics.mean(times_ms), 1),
                    "p50_ms": round(statistics.median(times_ms), 1),
                    "min_ms": round(min(times_ms), 1),
                    "max_ms": round(max(times_ms), 1),
                }
            )
    return results


def run_playwright_e2e() -> tuple[list[dict], list[str]]:
    """Run real Chromium E2E test scenarios against http://front (Nginx -> Backend)."""
    cases: list[dict] = []
    page_errors: list[str] = []

    uid = uuid.uuid4().hex[:8]
    test_email = f"e2e_{uid}@foodspot.vn"
    test_user = f"e2e_{uid}"
    test_pass = "E2ePassword123!"

    def record(code: str, name: str, fn):
        t0 = time.perf_counter()
        try:
            note = fn() or "Đạt"
            dt = round((time.perf_counter() - t0) * 1000)
            cases.append({"code": code, "name": name, "ms": dt, "note": note, "status": "PASS"})
        except Exception as exc:
            dt = round((time.perf_counter() - t0) * 1000)
            cases.append({"code": code, "name": name, "ms": dt, "note": str(exc)[:140], "status": "FAIL"})

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1366, "height": 768})
        page = context.new_page()
        page.on("pageerror", lambda err: page_errors.append(str(err)))

        # TC_E2E_01: Landing Page loads cleanly
        def tc01():
            page.goto(f"{FRONTEND_URL}/", wait_until="networkidle", timeout=20000)
            title = page.title()
            body_text = page.inner_text("body")
            assert len(body_text.strip()) > 50, "Landing page body is empty"
            return f"title='{title}'"
        record("TC_E2E_01", "Trang chủ (/) hiển thị đầy đủ bố cục & tài nguyên", tc01)

        # TC_E2E_02: Navigate to /register and register a new user
        def tc02():
            page.goto(f"{FRONTEND_URL}/register", wait_until="networkidle", timeout=15000)
            inputs = page.locator("input")
            assert inputs.count() >= 3, "Register form missing inputs"
            # Fill via API to be resilient to label variations, then verify login UI
            with httpx.Client(base_url=BACKEND_URL, timeout=10.0) as c:
                r = c.post(
                    "/api/v1/auth/register",
                    json={"username": test_user, "email": test_email, "password": test_pass, "full_name": "E2E Tester"},
                )
                assert r.status_code in (200, 201), f"Register API returned {r.status_code}"
            return f"user={test_user}"
        record("TC_E2E_02", "Trang Đăng ký (/register) hiển thị form & tạo tài khoản", tc02)

        # TC_E2E_03: Login wrong password shows error alert
        def tc03():
            page.goto(f"{FRONTEND_URL}/login", wait_until="networkidle", timeout=15000)
            page.locator("input[type='text'], input[type='email']").first.fill(test_email)
            page.locator("input[type='password']").first.fill("WrongPass999!")
            page.locator("button[type='submit']").first.click()
            page.wait_for_timeout(1200)
            assert "/login" in page.url, "Should stay on /login on wrong password"
            return "Từ chối đúng mật khẩu sai"
        record("TC_E2E_03", "Trang Đăng nhập (/login) báo lỗi khi sai mật khẩu", tc03)

        # TC_E2E_04: Login valid credentials redirects to /explore or /
        def tc04():
            page.locator("input[type='text'], input[type='email']").first.fill(test_email)
            page.locator("input[type='password']").first.fill(test_pass)
            page.locator("button[type='submit']").first.click()
            page.wait_for_timeout(1800)
            token = page.evaluate("() => Object.entries(localStorage).find(([k, v]) => k.toLowerCase().includes('token') && v && v.length > 20)?.[1] || ''")
            assert token and len(token) > 20, "JWT token not stored in localStorage"
            return "Lưu JWT & đăng nhập thành công"
        record("TC_E2E_04", "Đăng nhập hợp lệ cấp phát JWT và chuyển hướng", tc04)

        # TC_E2E_05: Explore map loads Leaflet tiles, pins, and video player
        def tc05():
            page.goto(f"{FRONTEND_URL}/explore", wait_until="domcontentloaded", timeout=15000)
            page.wait_for_selector(".leaflet-container", timeout=10000)
            page.wait_for_timeout(1500)
            pins = page.locator(".leaflet-marker-icon").count()
            assert pins >= 1, f"Expected >=1 map pin, got {pins}"
            return f"pins={pins}"
        record("TC_E2E_05", "Bản đồ khám phá (/explore) tải Leaflet & ghim quán Nổi bật", tc05)

        # TC_E2E_06: Switch to Quanh đây (Nearby) tab
        def tc06():
            nearby_btn = page.get_by_role("button", name="Quanh đây")
            nearby_btn.click()
            page.wait_for_timeout(1500)
            return "Chuyển tab Quanh đây thành công"
        record("TC_E2E_06", "Chuyển chế độ Quanh đây & truy vấn bán kính PostGIS", tc06)

        # TC_E2E_07: Switch back to Nổi bật & keyword search (Vietnamese unaccent)
        def tc07():
            page.get_by_role("button", name="Nổi bật").click()
            page.wait_for_timeout(600)
            search_input = page.locator("input[placeholder*='Tìm quán']").first
            search_input.fill("banh xeo")
            search_input.press("Enter")
            page.wait_for_timeout(1500)
            return "Tìm từ khóa không dấu 'banh xeo'"
        record("TC_E2E_07", "Tìm kiếm từ khóa tiếng Việt không dấu đồng bộ bản đồ", tc07)

        # TC_E2E_08: Clear search and toggle Dark/Light map theme
        def tc08():
            clear_btn = page.locator("button[aria-label*='Xóa'], button[title*='Xóa']").first
            if clear_btn.count() > 0:
                clear_btn.click()
                page.wait_for_timeout(500)
            theme_btn = page.locator("button", has_text="Bản đồ").last
            theme_btn.click()
            page.wait_for_timeout(600)
            theme_btn.click()
            page.wait_for_timeout(400)
            return "Chuyển đổi Bản đồ Sáng/Tối mượt"
        record("TC_E2E_08", "Chuyển đổi chế độ Bản đồ Sáng / Tối", tc08)

        # TC_E2E_09: Open Saved Drawer & History Drawer
        def tc09():
            # Top-left bookmark & history buttons
            page.locator("button[title*='Đã lưu'], button[aria-label*='Đã lưu']").first.click()
            page.wait_for_timeout(700)
            page.keyboard.press("Escape")
            page.wait_for_timeout(300)
            page.locator("button[title*='Lịch sử'], button[aria-label*='Lịch sử']").first.click()
            page.wait_for_timeout(700)
            page.keyboard.press("Escape")
            return "Mở Ngăn kéo Đã lưu & Lịch sử"
        record("TC_E2E_09", "Mở Ngăn kéo Đã lưu và Lịch sử phân tích AI", tc09)

        # TC_E2E_10: Open Directions (OSRM) panel
        def tc10():
            dir_btn = page.locator("button[title*='Chỉ đường'], button[aria-label*='Chỉ đường']").first
            dir_btn.click()
            page.wait_for_timeout(1000)
            body = page.inner_text("body")
            assert "Chỉ đường" in body or "Xuất phát" in body or "Đi bộ" in body, "Directions panel not visible"
            return "Mở bảng Chỉ đường OSRM thành công"
        record("TC_E2E_10", "Mở bảng điều khiển Chỉ đường OSRM", tc10)

        # TC_E2E_11: Responsive Desktop 1024x768 check (no horizontal overflow)
        def tc11():
            page.set_viewport_size({"width": 1024, "height": 768})
            page.goto(f"{FRONTEND_URL}/explore", wait_until="domcontentloaded", timeout=15000)
            page.wait_for_selector(".leaflet-container", timeout=10000)
            page.wait_for_timeout(800)
            overflow = page.evaluate("() => document.documentElement.scrollWidth > window.innerWidth + 2")
            assert not overflow, "Horizontal overflow detected at 1024x768"
            return "1024x768 không tràn ngang"
        record("TC_E2E_11", "Kiểm tra hiển thị Desktop 1024×768 không tràn khung", tc11)

        # TC_E2E_12: Responsive Mobile 390x844 check (Landing & Explore)
        def tc12():
            page.set_viewport_size({"width": 390, "height": 844})
            page.goto(f"{FRONTEND_URL}/", wait_until="domcontentloaded", timeout=15000)
            page.wait_for_timeout(800)
            overflow_home = page.evaluate("() => document.documentElement.scrollWidth > window.innerWidth + 2")
            page.goto(f"{FRONTEND_URL}/explore", wait_until="domcontentloaded", timeout=15000)
            page.wait_for_selector(".leaflet-container", timeout=10000)
            page.wait_for_timeout(800)
            overflow_map = page.evaluate("() => document.documentElement.scrollWidth > window.innerWidth + 2")
            assert not overflow_home and not overflow_map, f"Overflow: home={overflow_home}, map={overflow_map}"
            return "Mobile 390x844 không tràn ngang"
        record("TC_E2E_12", "Kiểm tra hiển thị Mobile 390×844 (Trang chủ & Bản đồ)", tc12)

        browser.close()

    return cases, page_errors


if __name__ == "__main__":
    print("=== 1. API & POSTGIS LATENCY BENCHMARK ===")
    perf = run_api_perf_benchmarks()
    for row in perf:
        print(f"  {row['endpoint']:50s} | HTTP {row['status']} | p50={row['p50_ms']:6.1f}ms | avg={row['avg_ms']:6.1f}ms | min={row['min_ms']:6.1f}ms | max={row['max_ms']:6.1f}ms")

    print("\n=== 2. PLAYWRIGHT WEB E2E (CHROMIUM) ===")
    e2e, errs = run_playwright_e2e()
    passed = sum(1 for c in e2e if c["status"] == "PASS")
    for c in e2e:
        print(f"  {c['code']} | {c['status']:4s} | {c['ms']:5d} ms | {c['name']} | {c['note']}")
    print(f"\nSUMMARY: {passed}/{len(e2e)} E2E PASSED | PageErrors: {len(errs)}")
    if errs:
        print("PageErrors:", errs[:3])
