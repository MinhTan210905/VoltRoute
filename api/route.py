"""Bản web (Vercel): GET /api/route trả về trang bản đồ, thêm điểm đi và điểm đến thì tìm đường."""
import os
import sys
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from places import MAX_TEXT, in_vietnam
from planner import (LOCATIONS, MODES, NO_ROUTE, SAME_PLACE, VEHICLE_DB, charge_target, load_grid, load_tolls, same_place,
                     search)
from view import overview_data, render, route_data

GRID = load_grid()
TOLLS = load_tolls()
DAY = "public, s-maxage=86400"
MAX_WAYPOINTS = 5


def read_place(value):
    """Tên có sẵn, hoặc "tên@vĩ độ,kinh độ" với địa chỉ người dùng nhập. Trả (tên, (vĩ độ, kinh độ))."""
    if value in LOCATIONS:
        return value, LOCATIONS[value]
    name, _, spot = (value or "").rpartition("@")
    lat, lon = map(float, spot.split(","))
    if not name.strip() or len(name) > MAX_TEXT or not in_vietnam(lat, lon):
        raise ValueError
    return name.strip(), (lat, lon)


def read_trip(query):
    """Đổi tham số trên địa chỉ thành lựa chọn của chuyến đi. Giá trị lạ thì ném ValueError."""
    def one(name, default=None):
        return query.get(name, [default])[0]

    def pick(value, allowed):
        if value not in allowed:
            raise ValueError
        return value

    def percent(name, default, low, high):
        value = int(one(name, default))
        if not low <= value <= high:
            raise ValueError
        return value

    waypoints = [read_place(x) for x in query.get("via", [])]
    if len(waypoints) > MAX_WAYPOINTS:
        raise ValueError
    opt = pick(one("opt", "TIME"), MODES.values())
    gentle = one("gentle") == "1"
    return {
        "start": read_place(one("start")), "end": read_place(one("end")), "waypoints": waypoints,
        "car": pick(one("car"), VEHICLE_DB), "bat": percent("bat", 80, 10, 100), "opt": opt,
        "avoid_toll": one("avoid_toll") == "1", "avoid_highway": one("avoid_highway") == "1",
        "search_from": percent("search_from", 40, 20, 70), "safe": percent("safe", 20, 5, 50),
        "health": gentle and opt != "MIN_CHARGES", "target": charge_target(opt, gentle),
    }


def answer(query):
    """Trả (mã HTTP, nội dung, cache)."""
    if not query:
        return 200, render(overview_data(GRID)), DAY
    try:
        trip = read_trip(query)
    except (ValueError, TypeError):
        return 400, "Lựa chọn không hợp lệ. Bạn tải lại trang rồi thử lại.", "no-store"
    if same_place(trip):
        return 422, SAME_PLACE, "no-store"
    route = search(GRID, TOLLS, trip)
    if not route:
        return 422, NO_ROUTE, "no-store"
    # Kết quả ước tính lúc máy chủ bản đồ chính không trả lời thì không lưu, để lần sau hỏi lại đường thật
    return 200, render(route_data(GRID, route)), DAY if route["real_road"] and not route["rough_time"] else "no-store"


class handler(BaseHTTPRequestHandler):
    def do_GET(self):
        code, text, cache = answer(parse_qs(urlparse(self.path).query))
        body = text.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ("text/html" if code == 200 else "text/plain") + "; charset=utf-8")
        self.send_header("Cache-Control", cache)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
