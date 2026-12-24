"""Tìm tọa độ từ địa chỉ người dùng nhập, dựa trên dữ liệu OpenStreetMap."""
import os
import re
import threading
import time
import unicodedata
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

# Cách viết tắt hay gặp khi gõ địa chỉ
SHORT = [(re.compile(rf"(?<!\w)(?:{a})(?!\w)", re.I), b) for a, b in (
    (r"tp\.?\s*hcm|tphcm|hcmc|hcm|sài gòn|sai gon|sg", "Thành phố Hồ Chí Minh"), (r"hn", "Hà Nội"), (r"tp\.?", "thành phố"),
    (r"q\.?\s*(\d{1,2})", r"quận \1"), (r"p\.?\s*(\d{1,2})", r"phường \1"), (r"đ\.", "đường"),
    (r"đhsp|dhsp", "đại học sư phạm"), (r"đh|dh", "đại học"), (r"ktx", "ký túc xá"), (r"bx", "bến xe"),
    (r"bv", "bệnh viện"), (r"kcn", "khu công nghiệp"), (r"kdl", "khu du lịch"), (r"ql\.?\s*(\d+\w?)", r"quốc lộ \1"))]

# Quận đánh số của TP.HCM không còn trong dữ liệu mới, nên đổi thành vùng cần tìm quanh tâm quận cũ
DISTRICTS = {1: (10.7757, 106.7004), 2: (10.7872, 106.7498), 3: (10.7844, 106.6844), 4: (10.7579, 106.7013),
             5: (10.7540, 106.6634), 6: (10.7481, 106.6352), 7: (10.7340, 106.7216), 8: (10.7241, 106.6286),
             9: (10.8428, 106.8287), 10: (10.7746, 106.6679), 11: (10.7630, 106.6501), 12: (10.8672, 106.6413)}
NEAR_DEG = 0.4                                          # khoảng 40 km thì coi là ở gần
DISTRICT_DEG = 0.07                                     # khoảng 7 km mỗi phía

HOUSE = re.compile(r"^(?:số\s+)?(\d+[a-z]?(?:/\d+[a-z]?)*)\s+(?!tháng|thang)(?=\D)", re.I)
CITY = "Thành phố Hồ Chí Minh"
EATERIES = ("restaurant", "cafe", "fast_food", "bar", "pub")
SIGHTS = ("attraction", "water", "lake", "reservoir", "peak", "beach")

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


def plain(text):
    """Chữ thường, bỏ dấu, để so khớp cả khi gõ không dấu."""
    text = unicodedata.normalize("NFD", text.lower().replace("đ", "d"))
    return "".join(c for c in text if not unicodedata.combining(c))


def words(text):
    return re.findall(r"\w+", plain(text))


def read_query(text):
    """Viết đủ các chữ tắt. Trả (câu tìm, tâm quận cũ nếu có, số nhà nếu có)."""
    for short, full in SHORT:
        text = short.sub(full, text)
    center = None
    m = re.search(r"(?:quận|quan)\s*(\d{1,2})(?!\d)", text, re.I)
    if m and int(m[1]) in DISTRICTS:
        rest = re.sub(r"(?:phường|phuong)\s*\d{1,2}(?!\d)", " ", text.replace(m[0], " "), flags=re.I)
        rest = " ".join(re.sub(rf"{CITY}|,", " ", rest, flags=re.I).split())
        if len(rest) >= 3:                              # chỉ gõ "quận 5" thì giữ nguyên câu
            text, center = rest, DISTRICTS[int(m[1])]
    house = HOUSE.match(text)
    return " ".join(text.split()), center, house and house[1].lower()


def from_photon(data):
    for f in data["features"]:
        p, (lon, lat) = f["properties"], f["geometry"]["coordinates"]
        if p.get("countrycode", "VN").upper() != "VN":
            continue
        street = " ".join(filter(None, (p.get("housenumber"), p.get("street"))))
        area = [street, *(p.get(k) for k in ("locality", "district", "city", "county", "state"))]
        yield {"name": p.get("name") or street, "area": area, "lat": lat, "lon": lon, "house": (p.get("housenumber") or "").lower(),
               "street": p.get("street") or "", "key": {**dict.fromkeys(EATERIES, "shop"), **dict.fromkeys(SIGHTS, "natural")}.get(p.get("osm_value"), p.get("osm_key")), "wide": p.get("type") in ("state", "county", "country")}


def from_nominatim(data):
    for r in data:
        parts = [x.strip() for x in r["display_name"].split(",")]
        house = ""
        if parts[0].isdigit() or re.fullmatch(r"\d+[A-Za-z]?(/\d+\w*)*", parts[0]):    # số nhà đứng riêng
            house = parts[0].lower()
            parts[:2] = [" ".join(parts[:2])]
        area = [x for x in parts[1:] if x != "Việt Nam" and not x.isdigit()]
        yield {"name": parts[0], "area": area, "lat": float(r["lat"]), "lon": float(r["lon"]), "house": house,
               "street": parts[0] if house else "", "key": None, "wide": False}


def rank(rows, text, near=None):
    """Xếp chỗ khớp nhiều chữ nhất lên đầu, rồi tới chỗ ở gần. Ngang nhau thì giữ thứ tự của máy chủ, vốn ưu tiên nơi nổi tiếng."""
    asked = words(text)

    def points(row):
        name, area = words(row["name"]), words(" ".join(filter(None, row["area"])))
        # Hồ, núi, bãi biển thiếu chữ thường là do khớp qua tên gọi khác, ví dụ Hồ Gươm là Hồ Hoàn Kiếm
        nature = row["key"] == "natural"
        miss = 1.0 if nature else 0.0
        hit = sum(1.0 if w in name else 0.8 if w in area else miss for w in asked[:-1])
        if asked:      # chữ cuối có thể còn đang gõ dở
            last = asked[-1]
            hit += 1.0 if any(w.startswith(last) for w in name) else 0.8 if any(w.startswith(last) for w in area) else miss
        good = hit / max(len(asked), 1) - min(0.25, 0.02 * max(0, len(name) - len(asked)))
        if name == asked:
            good += 0.2
        if row["key"] == "place" or nature:            # thành phố, thị trấn, làng, thắng cảnh
            good += 0.1
        if near and abs(row["lat"] - near[0]) < NEAR_DEG and abs(row["lon"] - near[1]) < NEAR_DEG:
            good += 0.12
        return good - (0.15 if row["key"] == "shop" else 0) - (0.2 if row["wide"] else 0)
    return sorted(rows, key=lambda row: -round(points(row), 2))


def on_street(row, text):
    """Địa chỉ này có nằm đúng con đường người dùng gõ không, vì máy chủ hay trả về đường có tên gần giống."""
    street = set(words(row["street"])) - {"duong", "pho"}
    return bool(street) and street <= set(words(text))


def tidy(rows, note=""):
    """Bỏ chỗ trùng và chỗ ngoài Việt Nam, gọn phần địa chỉ còn tối đa 4 cấp."""
    places = []
    for row in rows:
        name, lat, lon = row["name"], row["lat"], row["lon"]
        if not name or not in_vietnam(lat, lon):
            continue
        # Một nơi thường có nhiều điểm trong dữ liệu (cổng, tòa nhà, cả khu), chỉ giữ điểm khớp nhất
        if any(plain(p["name"]) == plain(name) and abs(p["lat"] - lat) < 0.01 and abs(p["lon"] - lon) < 0.01 for p in places):
            continue
        area = {plain(x): x for x in reversed(list(filter(None, row["area"])))}     # "Bắc Ninh, Bac Ninh" chỉ giữ một
        area = [x for x in reversed(area.values()) if x != name and not re.match(r"Khu phố \d", x)]
        detail = ", ".join(area[:4]).replace(CITY, "TP.HCM")
        places.append({"name": name, "detail": ". ".join(filter(None, (note, detail))), "lat": round(lat, 6), "lon": round(lon, 6)})
    return places


def find_places(text, fetch, final=False, near=None):
    """Các địa điểm khớp với text. fetch(url, params) trả JSON, hoặc None khi mất kết nối.

    final: người dùng đã nhập xong. Chỉ khi đó mới hỏi thêm Nominatim, vì máy chủ này không cho
    dùng để gợi ý lúc đang gõ: https://operations.osmfoundation.org/policies/nominatim/
    near: (vĩ độ, kinh độ) để ưu tiên nơi ở gần, giống như Google Maps.
    """
    text = " ".join(text.split())[:MAX_TEXT]
    spot = read_coordinates(text)
    if spot:
        return [spot]
    if len(text) < 2:
        return []
    query, center, house = read_query(text)
    down = []

    def ask(url, params, read):
        data = fetch(url, params)
        try:
            rows = None if data is None else list(read(data))
        except (KeyError, TypeError, ValueError, AttributeError):   # máy chủ trả về dạng lạ
            rows = None
        down.append(rows is None)
        return rows or []

    def photon(q, center=None):
        south, north, west, east = SOUTH, NORTH, WEST, EAST
        if center:
            south, north = center[0] - DISTRICT_DEG, center[0] + DISTRICT_DEG
            west, east = center[1] - DISTRICT_DEG, center[1] + DISTRICT_DEG
        params = {"q": q, "limit": 15, "bbox": f"{west:.4f},{south:.4f},{east:.4f},{north:.4f}"}
        around = center or near
        if around:
            params.update(lat=around[0], lon=around[1], zoom=12, location_bias_scale=0.4)
        return ask(PHOTON_URL, params, from_photon)

    rows = photon(query, center) or (photon(query) if center and not down[0] else [])
    if house:
        rows = [r for r in rows if r["house"] != house or on_street(r, query)]
    exact = [r for r in rows if house and r["house"] == house]
    found = tidy(rank(exact, query, near))
    # Đặt NOMINATIM=0 trong biến môi trường để tắt nguồn dự phòng mà không phải sửa code
    if final and not found and (house or not rows) and os.environ.get("NOMINATIM") != "0":
        wait_turn()
        spare = ask(NOMINATIM_URL, {"q": text, "format": "jsonv2", "countrycodes": "vn", "limit": 5, "accept-language": "vi"},
                    from_nominatim)
        found = tidy(rank([r for r in spare if not house or r["house"] == house and on_street(r, query)], query, near))
    if house and not found:
        # Dữ liệu chưa có số nhà này thì chỉ tới đúng con đường, và nói rõ như vậy
        street = HOUSE.sub("", query)
        roads = [r for r in photon(street, center) if r["key"] == "highway"
                 and set(words(r["name"])) <= {*words(street), "duong", "pho", "hem"}]
        found = tidy(rank(roads, street, near), f"Chưa có số {house}, chỉ tới đường")
    if not found or house and not exact:
        found += [p for p in tidy(rank(rows, query, near)) if p not in found]
    if not found and all(down):
        raise PlacesDown
    return found[:7]
