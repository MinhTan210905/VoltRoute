"""Dữ liệu và các bước chung cho cả ứng dụng Streamlit (main.py) lẫn bản web (api/route.py)."""
import os
import time

from openpyxl import load_workbook

from net import get_json, or_none
from routing import (StationGrid, Terrain, find_route, first_working, haversine_km,
                     load_stations, make_osrm_road, make_valhalla_road)

APP_DIR = os.path.dirname(os.path.abspath(__file__))
STATIONS_JSON = os.path.join(APP_DIR, "Trạm sạc.json")
TOLLS_XLSX = os.path.join(APP_DIR, "Tram_Thu_Phi.xlsx")
TERRAIN = Terrain(os.path.join(APP_DIR, "dia_hinh.json"))
VALHALLA_BASE = "https://valhalla1.openstreetmap.de"
OSRM_BASE = "https://router.project-osrm.org"

# mass: khối lượng xe không tải (kg), dùng để tính pin khi leo dốc. VF 8 là số gần đúng.
VEHICLE_DB = {
    "VF e34": {"bat": 42.0, "range": 285, "charge_rate": 60, "consumption": 14.7, "mass": 1490, "toll_class": 1},
    "VF 5":   {"bat": 37.2, "range": 300, "charge_rate": 60, "consumption": 12.4, "mass": 1340, "toll_class": 1},
    "VF 6":   {"bat": 59.6, "range": 399, "charge_rate": 100, "consumption": 14.9, "mass": 1600, "toll_class": 1},
    "VF 8":   {"bat": 87.7, "range": 471, "charge_rate": 150, "consumption": 18.6, "mass": 2500, "toll_class": 2},
    "VF 9 (Eco)": {"bat": 92.0, "range": 438, "charge_rate": 150, "consumption": 21.0, "mass": 2911, "toll_class": 2},
}

LOCATIONS = {
    "TP. Hồ Chí Minh": (10.7769, 106.7009), "Hà Nội": (21.0285, 105.8542),
    "Đà Nẵng": (16.0544, 108.2022), "Hải Phòng": (20.8449, 106.6881),
    "Cần Thơ": (10.0452, 105.7469), "Khánh Hòa (Nha Trang)": (12.2388, 109.1967),
    "Quảng Ninh (Hạ Long)": (20.9092, 107.0945), "Bình Dương": (11.1697, 106.6368),
    "Đồng Nai (Biên Hòa)": (10.9574, 106.8427), "Bắc Ninh": (21.1861, 106.0763),
    "Đà Lạt": (11.9404, 108.4583), "Sapa": (22.3364, 103.8438),
}

MODES = {
    "Thời gian nhanh nhất": "TIME",
    "Chi phí thấp nhất": "COST",
    "Quãng đường ngắn nhất": "DIST",
    "Ít lần sạc nhất": "MIN_CHARGES",
}

SAME_PLACE = "Điểm đi và điểm đến đang trùng hoặc quá sát nhau. Bạn đổi một trong hai rồi tìm lại."
NO_ROUTE = ("Dọc đường không đủ trạm sạc với mức pin này. "
            "Bạn thử tăng pin lúc xuất phát, giảm mức pin an toàn hoặc đổi xe.")


# ==============================================================================
# ĐỌC DỮ LIỆU
# ==============================================================================
def load_grid():
    return StationGrid(load_stations(STATIONS_JSON))


def load_tolls():
    """Trạm thu phí và giá theo hai nhóm xe. Mỗi dòng của file là một ô "tên,vĩ độ,kinh độ,giá 1,giá 2"."""
    sheet = load_workbook(TOLLS_XLSX, read_only=True).active
    tolls = []
    for (line,) in sheet.iter_rows(min_row=2, max_col=1, values_only=True):
        if not line:
            continue
        name, lat, lon, p1, p2 = str(line).rsplit(",", 4)
        tolls.append({"name": name.strip(' "'), "lat": float(lat), "lon": float(lon), "p1": int(p1), "p2": int(p2)})
    return tolls


# ==============================================================================
# TÌM ĐƯỜNG
# ==============================================================================
def charge_target(opt, gentle):
    """Mỗi lần sạc tới bao nhiêu %."""
    return 100 if opt == 'MIN_CHARGES' else (80 if gentle else 90)


def route_notes(route, trip):
    """Những điều người lái cần biết về lộ trình này."""
    notes = []
    if trip['bat'] < trip['safe']:
        notes.append(f"Pin lúc xuất phát ({trip['bat']}%) đã thấp hơn mức an toàn {trip['safe']}%, nên sạc ngay ở trạm đầu tiên.")
    if route['emergency']:
        notes.append("Không giữ được pin trên mức an toàn suốt chuyến. Có đoạn pin xuống thấp hơn, chỉ nên đi khi cần gấp.")
    if not route['real_road']:
        notes.append("Chưa kết nối được máy chủ bản đồ, nên tuyến và số km chỉ là ước tính.")
    elif route['rough_time']:
        notes.append("Máy chủ bản đồ chính đang bận nên dùng máy chủ dự phòng, giờ chạy chỉ là ước tính.")
    if route['abroad']:
        notes.append("Tuyến này có đoạn đi qua nước láng giềng. Bạn thêm một điểm ghé trong nước để đổi tuyến.")
    if "toll" in route['not_avoided']:
        notes.append("Không tránh được hết trạm thu phí, tuyến này vẫn có thể đi qua.")
    if "motorway" in route['not_avoided']:
        notes.append("Không tránh được hết cao tốc, tuyến này vẫn có thể đi qua.")
    return notes


def same_place(trip):
    return float(haversine_km(*trip['start'][1], *trip['end'][1])) < 0.3


def search(grid, tolls, trip, fetch=get_json):
    """Trong trip, điểm đi, điểm đến và mỗi điểm ghé là một cặp (tên, (vĩ độ, kinh độ))."""
    started = time.time()
    ask, avoid = or_none(fetch), (trip['avoid_highway'], trip['avoid_toll'])
    route = find_route(
        grid, tolls, trip['start'][1], trip['end'][1], [point for _, point in trip['waypoints']],
        VEHICLE_DB[trip['car']], trip,
        road=first_working(make_valhalla_road(ask, VALHALLA_BASE, *avoid), make_osrm_road(ask, OSRM_BASE, *avoid)),
        terrain=TERRAIN)
    if route:
        route.update(start_name=trip['start'][0], end_name=trip['end'][0],
                     waypoints=[name for name, _ in trip['waypoints']], car=trip['car'],
                     safe=trip['safe'], search_from=trip['search_from'], elapsed=time.time() - started)
        route['notes'] = route_notes(route, trip)
    return route
