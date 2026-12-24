"""Tìm tọa độ từ địa chỉ người dùng nhập, dựa trên dữ liệu OpenStreetMap."""
import os
import re
import threading
import time
from urllib.parse import unquote_plus

PHOTON_URL = "https://photon.komoot.io/api/"
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
SOUTH, NORTH, WEST, EAST = 8.0, 23.5, 102.0, 110.0     # khung bao quanh Việt Nam
MAX_TEXT = 200

NUMBER = r"(-?\d{1,3}\.\d+)"
COORDINATES = [
    re.compile(rf"!3d{NUMBER}!4d{NUMBER}"),            # liên kết Google Maps: đúng chỗ ghim
    re.compile(rf"[?&](?:q|query|destination|ll)={NUMBER}(?:,|%2C)\s*{NUMBER}", re.I),
    re.compile(rf"@{NUMBER},{NUMBER}"),                # liên kết Google Maps: giữa màn hình
    re.compile(rf"^\(?{NUMBER}\s*[,;\s]\s*{NUMBER}\)?$"),
]


_turn, _last = threading.Lock(), [0.0]


def wait_turn():
    """Nominatim chỉ nhận tối đa 1 yêu cầu mỗi giây."""
    with _turn:
        time.sleep(max(0.0, _last[0] + 1.0 - time.monotonic()))
        _last[0] = time.monotonic()


class PlacesDown(Exception):
    """Không máy chủ địa chỉ nào trả lời."""


def in_vietnam(lat, lon):
    return SOUTH <= lat <= NORTH and WEST <= lon <= EAST


def read_coordinates(text):
    """Tọa độ hoặc liên kết đầy đủ của Google Maps. Không phải thì trả None."""
    for pattern in COORDINATES:
        m = pattern.search(text)
        if m and in_vietnam(float(m[1]), float(m[2])):
            named = re.search(r"/place/([^/@]+)/", text)
            name = unquote_plus(named[1]).strip() if named else ""
            spot = f"{float(m[1]):.5f}, {float(m[2]):.5f}"
            return {"name": name or spot, "detail": spot if name else "Tọa độ bạn nhập", "lat": float(m[1]), "lon": float(m[2])}
    return None


def from_photon(data):
    for f in data["features"]:
        p, (lon, lat) = f["properties"], f["geometry"]["coordinates"]
        if p.get("countrycode", "VN").upper() != "VN":
            continue
        street = " ".join(filter(None, (p.get("housenumber"), p.get("street"))))
        name = p.get("name") or street
        area = [street, *(p.get(k) for k in ("locality", "district", "city", "county", "state"))]
        yield name, area, lat, lon


def from_nominatim(data):
    for r in data:
        parts = [x.strip() for x in r["display_name"].split(",")]
        if parts[0].isdigit() or re.fullmatch(r"\d+[A-Za-z]?(/\d+\w*)*", parts[0]):    # số nhà đứng riêng
            parts[:2] = [" ".join(parts[:2])]
        area = [x for x in parts[1:] if x != "Việt Nam" and not x.isdigit()]
        yield parts[0], area, float(r["lat"]), float(r["lon"])


def tidy(rows):
    """Bỏ chỗ trùng và chỗ ngoài Việt Nam, gọn phần địa chỉ còn tối đa 4 cấp."""
    places, seen = [], set()
    for name, area, lat, lon in rows:
        detail = ", ".join([x for x in dict.fromkeys(filter(None, area)) if x != name][:4])
        if name and in_vietnam(lat, lon) and (name, detail) not in seen:
            seen.add((name, detail))
            places.append({"name": name, "detail": detail, "lat": round(lat, 6), "lon": round(lon, 6)})
    return places


def find_places(text, fetch, final=False):
    """Các địa điểm khớp với text. fetch(url, params) trả JSON, hoặc None khi mất kết nối.

    final: người dùng đã nhập xong. Chỉ khi đó mới hỏi thêm Nominatim, vì máy chủ này không cho
    dùng để gợi ý lúc đang gõ: https://operations.osmfoundation.org/policies/nominatim/
    """
    text = " ".join(text.split())[:MAX_TEXT]
    spot = read_coordinates(text)
    if spot:
        return [spot]
    if len(text) < 3:
        return []

    def ask(url, params, read):
        data = fetch(url, params)
        try:
            return None if data is None else tidy(read(data))
        except (KeyError, TypeError, ValueError, AttributeError):   # máy chủ trả về dạng lạ
            return None

    found = ask(PHOTON_URL, {"q": text, "limit": 8, "bbox": f"{WEST},{SOUTH},{EAST},{NORTH}"}, from_photon)
    # Đặt NOMINATIM=0 trong biến môi trường để tắt nguồn dự phòng mà không phải sửa code
    if final and not found and os.environ.get("NOMINATIM") != "0":
        wait_turn()
        spare = ask(NOMINATIM_URL, {"q": text, "format": "jsonv2", "countrycodes": "vn", "limit": 5, "accept-language": "vi"},
                    from_nominatim)
        found = spare if spare is not None else found
    if found is None:
        raise PlacesDown
    return found[:6]
