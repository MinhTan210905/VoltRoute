"""Dựng phần bản đồ và lịch trình (HTML) từ kết quả tìm đường."""
import json
import os

from routing import classify_charger

TEMPLATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "view.html")
NEAR_KM = 5          # chỉ đưa lên bản đồ các trạm cách tuyến chừng này
FAST_KW = 20


def station_rows(stations):
    return [[round(s["lon"], 5), round(s["lat"], 5), s.get("power_kw") or 0, s["name"]] for s in stations]


def overview_data(grid):
    """Màn hình lúc chưa tìm đường: toàn bộ trạm đang hoạt động."""
    counts = {"AC": 0, "DC": 0, "DC_SUPER": 0, "UNKNOWN": 0}
    for s in grid.stations:
        counts[classify_charger(s.get("power_kw"))[0]] += 1
    return {"mode": "overview", "stations": station_rows(grid.stations), "counts": counts, "total": len(grid.stations)}


def route_data(grid, route):
    """Màn hình sau khi tìm đường. Mỗi điểm trên tuyến kèm số km tính từ điểm đi."""
    names = {"start": route["start_name"], "end": route["end_name"]}
    steps, km = [], 0.0
    for s in route["steps"]:
        km += s["drive_km"]
        row = {"kind": s["kind"], "lat": s["lat"], "lon": s["lon"], "km": km, "leg_km": s["drive_km"],
               "leg_min": s["drive_min"], "arrive": s["arrive"]}
        if s["kind"] == "charge":
            st = s["station"]
            row.update(name=st["name"], address=st.get("address", ""), power=st.get("power_kw"),
                       charge_to=s["charge_to"], charge_min=s["charge_min"], kwh=s["kwh"], cost=s["cost"])
        elif s["kind"] == "waypoint":
            row["name"] = route["waypoints"][s["n"] - 1]
        else:
            row["name"] = names[s["kind"]]
        steps.append(row)

    points = [p for line in route["lines"] for p in line]
    step = max(1, len(points) // 2000)
    near = [grid.stations[i] for i in grid.near(*zip(*points[::step]), NEAR_KM)]
    return {
        "mode": "route",
        "lines": [[[round(lon, 5), round(lat, 5)] for lat, lon in line] for line in route["lines"]],
        "real_road": route["real_road"],
        "steps": steps,
        "tolls": route["tolls"],
        "stations": station_rows([s for s in near if (s.get("power_kw") or 0) >= FAST_KW]),
        "safe": route["safe"], "search_from": route["search_from"], "car": route["car"],
        "km": route["km"], "drive_min": route["drive_min"], "charge_min": route["charge_min"],
        "charges": route["charges"], "charge_cost": route["charge_cost"], "toll_cost": route["toll_cost"],
        "elapsed": route["elapsed"], "notes": route["notes"],
    }


def render(data):
    with open(TEMPLATE, encoding="utf-8") as f:
        page = f.read()
    # "<" trong dữ liệu được mã hóa để tên trạm không thể chèn thẻ HTML
    return page.replace("__DATA__", json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c"))
