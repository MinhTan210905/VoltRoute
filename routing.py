"""Tìm lộ trình xe điện theo khối trạm sạc.

Ý tưởng:
1. Lấy một tuyến đường chính đi qua điểm đi, các điểm dừng và điểm đến.
2. Cho xe chạy dọc tuyến. Khi pin còn trong khoảng "bắt đầu tìm trạm" (mặc định 40%) đến
   ngưỡng an toàn (mặc định 20%), đoạn đường đó là một khối. Chỉ xét trạm nằm trong khối này.
3. A* chọn trạm qua các khối, nên số nút phải mở rất ít so với việc dò từng trạm trên cả nước.

File này không phụ thuộc Streamlit để chạy kiểm thử được.
"""
import functools
import heapq
import json
import math
from collections import defaultdict

import numpy as np

# ==============================================================================
# HẰNG SỐ
# ==============================================================================
CHARGING_PRICE = 3858
SPEED_HIGHWAY = 80.0
SPEED_CITY = 35.0
SPEED_RURAL = 60.0
COST_PER_MINUTE = 150
COST_PER_KM = 800

BLOCK_DEG = 0.2            # cạnh một ô lưới, khoảng 22 km
STEP_KM = 1.0              # khoảng cách giữa hai điểm mẫu trên tuyến
# Vùng tìm quanh tuyến (bề rộng km, công suất tối thiểu kW). Ưu tiên trạm sạc nhanh, chỉ khi
# không đủ trạm mới nới rộng hành lang rồi xét tới trạm sạc chậm hoặc chưa rõ công suất.
SEARCH_AREAS = ((5, 20), (15, 20), (15, 0), (40, 0))
KM_PER_CHARGE_MINUTE = 0.02  # chế độ quãng đường: chịu vòng 2 km để đỡ 100 phút sạc
DETOUR_FACTOR = 1.4        # đường thật so với đường chim bay khi rẽ vào trạm
MAX_PER_BLOCK = 12         # số trạm tốt nhất giữ lại trong mỗi khối
DEFAULT_SEARCH_FROM = 40   # pin còn bao nhiêu % thì bắt đầu tìm trạm
UNKNOWN_POWER = 11.0       # trạm chưa rõ công suất thì coi như sạc chậm
EMERGENCY_SAFE = 5.0
HOP_PENALTY_KM = 30.0      # càng nhỏ thì tuyến ước tính càng bám sát chuỗi khối liền nhau
ROAD_FACTOR = 1.3          # km đường thật so với tổng km giữa các khối trên tuyến ước tính
TOLL_NEAR_KM = 6.0         # tọa độ trạm thu phí trong file chỉ chính xác cỡ vài km

# Trục đồng bằng ven biển Bắc - Nam (quốc lộ 1 và cao tốc), xếp từ nam ra bắc. Đi xa thì ưu tiên trục này
# thay vì đường lên Tây Nguyên, miễn là không lâu hơn đường nhanh nhất quá COAST_SLOWER lần.
COAST = [(10.98, 108.05), (12.26, 109.08), (13.08, 109.27), (13.89, 109.10), (15.13, 108.78),   # Phan Thiết - Quảng Ngãi
         (16.44, 107.57), (17.46, 106.60), (18.68, 105.66), (19.80, 105.77)]                     # Huế - Thanh Hóa
COAST_SLOWER = 1.3

MAJOR_CITIES = [(10.7769, 106.7009), (21.0285, 105.8542), (16.0544, 108.2022)]


# ==============================================================================
# HÀM CƠ BẢN
# ==============================================================================
def haversine_km(lat1, lon1, lat2, lon2):
    """Khoảng cách đường chim bay (km), nhận số hoặc mảng numpy."""
    lat1, lon1, lat2, lon2 = (np.radians(x) for x in (lat1, lon1, lat2, lon2))
    a = np.sin((lat2 - lat1) / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    return 6371.0 * 2.0 * np.arcsin(np.sqrt(a))


def classify_charger(power):
    if power is None:
        return "UNKNOWN", "Chưa rõ công suất"
    if power < 22:
        return "AC", "Sạc chậm"
    if power >= 150:
        return "DC_SUPER", "Siêu nhanh"
    return "DC", "Sạc nhanh"


def terrain_factors(lat, lon, elevation=None):
    """Hệ số tiêu hao theo địa hình cho từng điểm trên tuyến."""
    f = np.ones(len(lat))
    if elevation is not None:
        f[elevation > 500] = 1.5
        f[elevation > 1000] = 2.0
    f[(lat > 11.8) & (lat < 12.1) & (lon > 108.3) & (lon < 108.6)] = 2.0   # Đà Lạt
    f[(lat > 22.2) & (lat < 22.5) & (lon > 103.7) & (lon < 103.9)] = 2.0   # Sa Pa
    return f


def speeds(lat, lon, avoid_highway=False):
    """Tốc độ ước tính (km/h) cho từng điểm trên tuyến."""
    v = np.full(len(lat), SPEED_RURAL if avoid_highway else SPEED_HIGHWAY)
    for clat, clon in MAJOR_CITIES:
        v[np.hypot(lat - clat, lon - clon) < 0.3] = SPEED_CITY
    return v


def charge_minutes(from_pct, to_pct, station, veh, health_mode):
    """Số phút sạc từ from_pct lên to_pct."""
    if to_pct <= from_pct:
        return 0.0
    power = min(station.get("power_kw") or UNKNOWN_POWER, veh["charge_rate"])
    if health_mode and classify_charger(station.get("power_kw"))[0] in ("DC", "DC_SUPER"):
        power *= 0.85
    return (to_pct - from_pct) / 100.0 * veh["bat"] / power * 60.0


def energy_kwh(from_pct, to_pct, veh):
    return max(0.0, (to_pct - from_pct) / 100.0 * veh["bat"])


# ==============================================================================
# TRẠM SẠC VÀ LƯỚI KHỐI
# ==============================================================================
def load_stations(path):
    """Đọc "Trạm sạc.json", chỉ lấy trạm công cộng đang hoạt động và không nghi sai vị trí."""
    with open(path, encoding="utf-8") as f:
        rows = json.load(f)
    return [s for s in rows
            if s.get("status") == "hoat_dong" and s.get("public", True)
            and (s.get("uptime") is None or s["uptime"] >= 50)]


class StationGrid:
    """Chia trạm vào các ô lưới để chỉ phải xét những ô mà tuyến đường đi qua."""

    def __init__(self, stations, block_deg=BLOCK_DEG):
        self.stations = stations
        self.block_deg = block_deg
        self.lat = np.array([s["lat"] for s in stations], float)
        self.lon = np.array([s["lon"] for s in stations], float)
        self.power = np.array([s.get("power_kw") or UNKNOWN_POWER for s in stations], float)
        blocks = defaultdict(list)
        for i, s in enumerate(stations):
            blocks[self.key(s["lat"], s["lon"])].append(i)
        self.blocks = {k: np.array(v) for k, v in blocks.items()}
        # Điểm đại diện của khối là trạm gần tâm khối nhất, để luôn nằm trên đất liền
        self.center = {}
        for k, idx in self.blocks.items():
            la, lo = self.lat[idx], self.lon[idx]
            j = idx[np.argmin((la - la.mean()) ** 2 + (lo - lo.mean()) ** 2)]
            self.center[k] = (self.lat[j], self.lon[j])

    def key(self, lat, lon):
        return int(math.floor(lat / self.block_deg)), int(math.floor(lon / self.block_deg))

    def near(self, lat, lon, km):
        """Chỉ số các trạm trong những khối nằm cách tuyến (mảng lat, lon) không quá km."""
        reach = int(math.ceil(km / (self.block_deg * 105.0)))
        keys = {self.key(a, b) for a, b in zip(lat, lon)}
        keys = {(i + di, j + dj) for i, j in keys
                for di in range(-reach, reach + 1) for dj in range(-reach, reach + 1)}
        found = [self.blocks[k] for k in keys if k in self.blocks]
        return np.sort(np.concatenate(found)) if found else np.array([], int)


def block_corridor(grid, a, b, max_hop=3):
    """Tuyến ước tính khi không có máy chủ bản đồ: A* trên lưới khối.

    Khối có trạm sạc thường nằm dọc đường lớn, nên đi từ khối này sang khối kề bám theo
    đất liền tốt hơn nối thẳng hai điểm. Bước nhảy dài bị phạt để không cắt qua biển.
    """
    goal_key = grid.key(*b)
    pos = dict(grid.center)
    pos["A"], pos["B"] = a, b
    best, parent, done = {"A": 0.0}, {}, set()
    count = 0
    heap = [(float(haversine_km(*a, *b)), count, "A")]
    while heap:
        _, _, u = heapq.heappop(heap)
        if u in done:
            continue
        done.add(u)
        if u == "B":
            path = ["B"]
            while path[-1] != "A":
                path.append(parent[path[-1]])
            return [tuple(map(float, pos[n])) for n in reversed(path)]
        ku = grid.key(*a) if u == "A" else u
        near = [(ku[0] + di, ku[1] + dj)
                for di in range(-max_hop, max_hop + 1) for dj in range(-max_hop, max_hop + 1)]
        nexts = [k for k in near if k in grid.center and k not in done]
        if goal_key in near:
            nexts.append("B")
        if not nexts:
            continue
        la, lo = np.array([pos[v] for v in nexts]).T
        d = haversine_km(*pos[u], la, lo)
        g = best[u] + d * (1.0 + d / HOP_PENALTY_KM)
        f = g + haversine_km(la, lo, *b)
        for v, gv, fv in zip(nexts, g, f):
            if gv < best.get(v, math.inf):
                best[v], parent[v] = gv, u
                count += 1
                heapq.heappush(heap, (fv, count, v))
    return None


# ==============================================================================
# TUYẾN ĐƯỜNG CHÍNH
# ==============================================================================
class Track:
    """Một tuyến đường đã chia mẫu, kèm số km, % pin và số phút cộng dồn từ điểm đi."""

    def __init__(self, polylines, leg_km, veh, avoid_highway=False, elevation=None):
        """polylines: mỗi chặng (giữa hai điểm người dùng chọn) một danh sách (lat, lon).
        leg_km: số km đường thật của từng chặng."""
        lat, lon, km, leg = [], [], [], []
        base = 0.0
        for n, (line, total) in enumerate(zip(polylines, leg_km)):
            p = np.array(line, float)
            d = np.concatenate([[0.0], np.cumsum(haversine_km(p[:-1, 0], p[:-1, 1], p[1:, 0], p[1:, 1]))])
            count = max(2, int(math.ceil(total / STEP_KM)) + 1)
            at = np.linspace(0, d[-1], count)
            lat.append(np.interp(at, d, p[:, 0]))
            lon.append(np.interp(at, d, p[:, 1]))
            km.append(base + np.linspace(0, total, count))
            leg.append(np.full(count, n))
            base += total
        self.lat, self.lon, self.km, self.leg = map(np.concatenate, (lat, lon, km, leg))
        height = elevation(self.lat, self.lon) if elevation else None
        self.speed = speeds(self.lat, self.lon, avoid_highway)
        # % pin cho mỗi km tại từng điểm mẫu
        self.pct_per_km = terrain_factors(self.lat, self.lon, height) * veh["consumption"] / veh["bat"]
        dkm = np.diff(self.km, prepend=0.0)
        self.pct = np.cumsum(dkm * self.pct_per_km)
        self.minutes = np.cumsum(dkm / self.speed * 60.0)
        self.waypoint_km = np.cumsum(leg_km)[:-1]


# ==============================================================================
# A* TRÊN CÁC KHỐI TRẠM SẠC DỌC TUYẾN
# ==============================================================================
class Candidates:
    """Các trạm nằm trong hành lang quanh tuyến, xếp theo thứ tự xe sẽ gặp."""

    def __init__(self, grid, track, width_km, min_power=0):
        near = grid.near(track.lat, track.lon, width_km)
        near = near[grid.power[near] >= min_power]
        sid, at, off = [], [], []
        # Mỗi chặng xét riêng, vì đường đi và đường về có thể qua cùng một trạm
        for n in np.unique(track.leg) if len(near) else []:
            t = np.nonzero(track.leg == n)[0]
            for part in np.array_split(near, max(1, len(near) // 2000)):
                d = haversine_km(grid.lat[part][:, None], grid.lon[part][:, None], track.lat[t], track.lon[t])
                j = d.argmin(1)
                dist = d[np.arange(len(part)), j]
                ok = dist <= width_km
                sid.append(part[ok])
                at.append(t[j[ok]])
                off.append(dist[ok])
        at = np.concatenate(at) if at else np.array([], int)
        order = np.argsort(at, kind="stable")
        self.at = at[order]
        self.sid = (np.concatenate(sid) if sid else np.array([], int))[order]
        self.detour_km = (np.concatenate(off) if off else np.array([]))[order] * DETOUR_FACTOR
        self.km = track.km[self.at]
        self.pct = track.pct[self.at]
        self.minutes = track.minutes[self.at]
        self.detour_pct = self.detour_km * track.pct_per_km[self.at]
        self.detour_min = self.detour_km / np.minimum(track.speed[self.at], SPEED_RURAL) * 60.0


def plan_charges(grid, track, veh, prefs, area, safe, extra=0.0, stats=None):
    """A* chọn các lần sạc. Trả danh sách (chỉ số ứng viên, pin lúc tới, sạc tới) hoặc None.

    Trạng thái là (trạm vừa sạc, pin khi rời trạm). Từ một trạng thái chỉ xét các trạm trong
    khối mà tại đó pin còn từ ngưỡng an toàn tới ngưỡng bắt đầu tìm trạm.
    """
    c = Candidates(grid, track, *area)
    mode, target, health = prefs["opt"], float(prefs["target"]), prefs.get("health", False)
    floor = safe + extra
    search_from = max(prefs.get("search_from", DEFAULT_SEARCH_FROM), floor + 5)
    end_km, end_pct, end_min = track.km[-1], track.pct[-1], track.minutes[-1]

    power = np.minimum(grid.power[c.sid], veh["charge_rate"])
    if health:
        fast = np.array([classify_charger(grid.stations[i].get("power_kw"))[0] in ("DC", "DC_SUPER") for i in c.sid], bool)
        power[fast] *= 0.85
    min_per_pct = veh["bat"] / 100.0 / np.maximum(power, 0.1) * 60.0
    # Điểm xếp hạng trong khối: thấp là tốt
    if mode == "TIME":
        rank = 2 * c.detour_min + 50 * min_per_pct
    elif mode == "MIN_CHARGES":
        rank = 2 * c.detour_min + 50 * min_per_pct - 2 * c.pct
    else:
        rank = 2 * c.detour_km + 50 * min_per_pct * KM_PER_CHARGE_MINUTE

    def drive_cost(km, minutes):
        if mode == "TIME":
            return minutes
        if mode == "DIST":
            return km
        if mode == "COST":
            return minutes * COST_PER_MINUTE + km * COST_PER_KM
        return minutes * 1e-3

    def charge_cost(i, pct):
        if mode == "TIME":
            return pct * min_per_pct[i]
        if mode == "COST":
            return pct / 100.0 * veh["bat"] * CHARGING_PRICE + pct * min_per_pct[i] * COST_PER_MINUTE
        if mode == "DIST":
            return pct * min_per_pct[i] * KM_PER_CHARGE_MINUTE
        return 1000.0 + pct * min_per_pct[i] * 1e-3

    def h(km, pct, minutes, bat):
        """Cận dưới của phần còn lại: quãng đường còn phải chạy và lượng điện còn phải nạp."""
        value = drive_cost(end_km - km, end_min - minutes)
        lack = end_pct - pct + floor - bat
        if lack > 0:
            if mode == "TIME":
                value += lack / 100.0 * veh["bat"] / veh["charge_rate"] * 60.0
            elif mode == "COST":
                value += lack / 100.0 * veh["bat"] * CHARGING_PRICE
            elif mode == "MIN_CHARGES":
                value += 1000.0 * math.ceil(lack / max(1.0, target - floor))
        return value

    START, END = -1, -2
    bat0 = float(prefs["bat"])
    count = 0
    heap = [(h(0, 0, 0, bat0), count, 0.0, START, bat0, None)]
    seen = {}
    expanded = 0
    while heap:
        _, _, g, u, bat, trail = heapq.heappop(heap)
        if u == END:
            if stats is not None:
                stats["expanded"] = stats.get("expanded", 0) + expanded
            out = []
            while trail:
                out.append(trail[0])
                trail = trail[1]
            return c, out[::-1], bat
        state = (u, round(bat))
        if seen.get(state, math.inf) <= g:
            continue
        seen[state] = g
        expanded += 1

        low_start = u == START and starts_low(bat, floor)
        if u == START:
            km_u = pct_u = min_u = back_km = back_pct = back_min = 0.0
        else:
            km_u, pct_u, min_u = c.km[u], c.pct[u], c.minutes[u]
            back_km, back_pct, back_min = c.detour_km[u], c.detour_pct[u], c.detour_min[u]
        ready = bat - back_pct   # pin khi đã quay lại tuyến chính

        arrive = ready - (end_pct - pct_u)
        if arrive >= floor:
            cost = g + drive_cost(end_km - km_u + back_km, end_min - min_u + back_min)
            count += 1
            heapq.heappush(heap, (cost, count, cost, END, arrive, trail))
            continue

        # Xe xuất phát đã sát hoặc dưới ngưỡng an toàn thì phải sạc ngay ở gần, tốn tối đa 10% pin
        low = max(EMERGENCY_SAFE, bat - 10) if low_start else floor
        # Khối cần xét: đoạn tuyến mà pin tụt từ search_from xuống low
        first = np.searchsorted(c.km, km_u + 1.0) if u != START else 0
        last = np.searchsorted(c.pct, pct_u + ready - low, side="right")
        idx = np.arange(first, last)
        arr = ready - (c.pct[idx] - pct_u) - c.detour_pct[idx]
        ok = (arr >= low) & (arr < target - 5)
        idx, arr = idx[ok], arr[ok]
        top = search_from
        while len(idx) and not (arr <= top).any():
            top += 10            # khối trống thì tìm lùi về phía xe
        keep = arr <= top
        idx, arr = idx[keep], arr[keep]
        if len(idx) > MAX_PER_BLOCK:
            pick = np.union1d(np.argsort(rank[idx])[:MAX_PER_BLOCK], np.argsort(arr)[:2])
            idx, arr = idx[pick], arr[pick]

        for i, a in zip(idx.tolist(), arr.tolist()):
            leg = drive_cost(c.km[i] - km_u + back_km + c.detour_km[i],
                             c.minutes[i] - min_u + back_min + c.detour_min[i])
            levels = [target]
            # Lần sạc cuối chỉ cần đủ để tới đích, khỏi ngồi chờ thêm
            enough = end_pct - c.pct[i] + c.detour_pct[i] + floor + 1.0
            if mode != "MIN_CHARGES" and a < enough < target:
                levels.append(enough)
            for level in levels:
                new_g = g + leg + charge_cost(i, level - a)
                count += 1
                heapq.heappush(heap, (new_g + h(c.km[i], c.pct[i], c.minutes[i], level), count, new_g, i, level,
                                      ((i, a, level), trail)))
    if stats is not None:
        stats["expanded"] = stats.get("expanded", 0) + expanded
    return None


# ==============================================================================
# GHÉP KẾT QUẢ
# ==============================================================================
def tolls_on(track, tolls):
    """Các trạm thu phí nằm sát tuyến, mỗi trạm tính một lần: [(km, trạm)]."""
    found = []
    for t in tolls:
        d = haversine_km(t["lat"], t["lon"], track.lat, track.lon)
        j = int(d.argmin())
        if d[j] <= TOLL_NEAR_KM:
            found.append((float(track.km[j]), float(d[j]), t))
    found.sort(key=lambda x: x[0])
    out = []
    for km, d, t in found:
        # Tọa độ trong file lệch vài km, nên hai trạm sát nhau trên tuyến chỉ giữ trạm gần hơn
        if out and km - out[-1][0] < TOLL_NEAR_KM:
            if d < out[-1][1]:
                out[-1] = (km, d, t)
        else:
            out.append((km, d, t))
    return [(km, t) for km, _, t in out]


def starts_low(bat, safe):
    """Pin lúc xuất phát đã sát hoặc dưới ngưỡng an toàn."""
    return bat <= safe + 5


def missing_pct(steps, safe):
    """Pin thiếu nhiều nhất so với mức cho phép trên cả lộ trình (<= 0 là đạt)."""
    level = min(safe, EMERGENCY_SAFE) if starts_low(steps[0]["arrive"], safe) else safe
    worst = -math.inf
    for s in steps[1:]:
        worst = max(worst, level - s["arrive"])
        if s["kind"] == "charge":
            level = safe     # sau lần sạc đầu thì luôn giữ trên ngưỡng an toàn
    return worst


def build_steps(grid, track, plan, points, veh, prefs, real_legs=None):
    """Đổi kết quả A* thành danh sách chặng, tính lại pin theo km đường thật nếu có."""
    c, charges, _ = plan
    stops = [{"kind": "waypoint", "km": float(km), "lat": p[0], "lon": p[1], "n": n + 1}
             for n, (km, p) in enumerate(zip(track.waypoint_km, points[1:-1]))]
    for i, _, level in charges:
        s = grid.stations[c.sid[i]]
        stops.append({"kind": "charge", "km": float(c.km[i]), "lat": s["lat"], "lon": s["lon"],
                      "station": s, "charge_to": level, "i": i})
    stops.sort(key=lambda x: x["km"])
    stops.append({"kind": "end", "km": float(track.km[-1]), "lat": points[-1][0], "lon": points[-1][1]})

    bat = float(prefs["bat"])
    steps = [{"kind": "start", "km": 0.0, "lat": points[0][0], "lon": points[0][1], "arrive": bat,
              "drive_km": 0.0, "drive_min": 0.0}]
    back = (0.0, 0.0, 0.0)
    at = lambda arr, km: float(np.interp(km, track.km, arr))
    for n, s in enumerate(stops):
        prev = steps[-1]["km"]
        km, pct = s["km"] - prev, at(track.pct, s["km"]) - at(track.pct, prev)
        minutes = at(track.minutes, s["km"]) - at(track.minutes, prev)
        out = (0.0, 0.0, 0.0)
        if s["kind"] == "charge":
            i = s.pop("i")
            out = (float(c.detour_km[i]), float(c.detour_pct[i]), float(c.detour_min[i]))
        km, pct, minutes = km + back[0] + out[0], pct + back[1] + out[1], minutes + back[2] + out[2]
        back = out
        if real_legs:
            real_km, real_min = real_legs[n]
            pct = pct * real_km / km if km > 0.05 else real_km * veh["consumption"] / veh["bat"]
            km, minutes = real_km, real_min
        bat -= pct
        s.update(arrive=bat, drive_km=km, drive_min=minutes)
        if s["kind"] == "charge":
            s["charge_to"] = max(s["charge_to"], bat)
            s["charge_min"] = charge_minutes(bat, s["charge_to"], s["station"], veh, prefs.get("health", False))
            s["kwh"] = energy_kwh(bat, s["charge_to"], veh)
            s["cost"] = s["kwh"] * CHARGING_PRICE
            bat = s["charge_to"]
        steps.append(s)
    return steps


def along_coast(a, b):
    """Các điểm trên trục ven biển nằm giữa hai nơi, theo chiều đi. Chuyến ngắn thì trả về rỗng."""
    between = [c for c in COAST if min(a[0], b[0]) + 0.1 < c[0] < max(a[0], b[0]) - 0.1]
    if len(between) < 2:
        return []
    chain = [a, *(between if a[0] < b[0] else between[::-1]), b]
    # Vòng quá xa, như TP.HCM đi Pleiku, thì cứ đi thẳng
    if sum(float(haversine_km(*p, *q)) for p, q in zip(chain[:-1], chain[1:])) > 1.4 * float(haversine_km(*a, *b)):
        return []
    return chain[1:-1]


def merge_legs(lines, legs, counts):
    """Gộp các đoạn nhỏ thành từng chặng. counts là số đoạn nhỏ của mỗi chặng."""
    out_lines, out_legs, i = [], [], 0
    for n in counts:
        out_lines.append([p for line in lines[i:i + n] for p in line])
        out_legs.append(tuple(map(sum, zip(*legs[i:i + n]))))
        i += n
    return out_lines, out_legs


def find_route(grid, tolls, start, end, waypoints, veh, prefs, road=None, elevation=None):
    """Tìm lộ trình. Trả dict kết quả hoặc None nếu không đi được.

    road(points): hàm hỏi máy chủ bản đồ, trả {"lines", "legs", "not_avoided"} hoặc None khi
    không kết nối được. Khi đó tuyến được ước tính bằng A* trên lưới khối.
    """
    points = [tuple(start)] + [tuple(w) for w in waypoints] + [tuple(end)]
    avoid_highway = prefs.get("avoid_highway", False)
    lowland = prefs["opt"] != "DIST"      # muốn ngắn nhất thì chấp nhận đường núi
    pairs = list(zip(points[:-1], points[1:]))
    coast = [along_coast(a, b) for a, b in pairs]
    counts = [len(c) + 1 for c in coast]
    by_coast = [p for (a, _), c in zip(pairs, coast) for p in [a, *c]] + [points[-1]]

    base = road(points) if road else None
    mains = [base] if base else []        # các tuyến chính theo máy chủ bản đồ, thử lần lượt
    if base and any(coast):
        other = road(by_coast)
        if other:
            lines, legs = merge_legs(other["lines"], other["legs"], counts)
            other = dict(other, lines=lines, legs=legs)
            minutes, fastest = (sum(m for _, m in x["legs"]) for x in (other, base))
            mains.insert(0 if lowland and minutes <= COAST_SLOWER * fastest else 1, other)

    stats = {}

    def drive(track, lines, plan, main=None):
        """Hỏi lại đường thật đi qua đúng các trạm đã chọn, rồi tính lại pin từng chặng."""
        steps = build_steps(grid, track, plan, points, veh, prefs)
        through = road([(s["lat"], s["lon"]) for s in steps]) if base and plan[1] else main
        if through:
            steps = build_steps(grid, track, plan, points, veh, prefs, through["legs"])
        return {"steps": steps, "real_road": bool(through), "not_avoided": (through or main or {}).get("not_avoided", []),
                # Có đường thật thì mỗi phần tử ứng với một chặng trong steps
                "lines": through["lines"] if through else lines}

    def solve(track, lines, safe, main=None):
        extra = 0.0
        for _ in range(4):
            plan = next(filter(None, (plan_charges(grid, track, veh, prefs, w, safe, extra, stats)
                                      for w in SEARCH_AREAS)), None)
            if plan is None:
                return None
            result = drive(track, lines, plan, main)
            missing = missing_pct(result["steps"], safe)
            if missing <= 0.5:
                # Đường thật ngắn hơn dự tính thì có trạm không cần sạc nữa, bỏ trạm đó ra
                charges = [s for s in result["steps"] if s["kind"] == "charge"]
                needed = [c for c, s in zip(plan[1], charges) if s["charge_to"] - s["arrive"] >= 1.0]
                if len(needed) < len(charges):
                    shorter = drive(track, lines, (plan[0], needed, plan[2]), main)
                    if missing_pct(shorter["steps"], safe) <= 0.5:
                        return shorter
                return result
            extra += missing + 1.0   # đường thật dài hơn dự tính: chừa thêm pin rồi tìm lại
        return None

    @functools.lru_cache(None)
    def main_track(n):
        return Track(mains[n]["lines"], [km for km, _ in mains[n]["legs"]], veh, avoid_highway, elevation)

    def by_main_road(safe):
        return next(filter(None, (solve(main_track(n), main["lines"], safe, main) for n, main in enumerate(mains))), None)

    def by_blocks(safe):
        """Tuyến ước tính đi theo chuỗi khối có trạm."""
        via = by_coast if lowland else points
        lines = [block_corridor(grid, a, b) for a, b in zip(via[:-1], via[1:])]
        if any(line is None for line in lines):
            return None
        legs = [(ROAD_FACTOR * sum(float(haversine_km(*p, *q)) for p, q in zip(line[:-1], line[1:])),) for line in lines]
        lines, legs = merge_legs(lines, legs, counts if lowland else [1] * len(pairs))
        legs = [km for km, in legs]
        result = solve(Track(lines, legs, veh, avoid_highway, elevation), lines, safe)
        if not result or not base or not result["real_road"]:
            return result
        # Đã biết đường thật qua các trạm đó, chọn lại trạm một lần trên đúng đường này
        lines, legs, new_leg = [], [], True
        for s, line in zip(result["steps"][1:], result["lines"]):
            if new_leg:
                lines.append(list(line))
                legs.append(0.0)
            else:
                lines[-1] += line
            legs[-1] += s["drive_km"]
            new_leg = s["kind"] == "waypoint"
        return solve(Track(lines, legs, veh, avoid_highway, elevation), lines, safe) or result

    # Đường ngắn nhất có khi vắng trạm sạc, như TP.HCM đi Hà Nội bị dẫn qua Lào.
    # Khi đó chọn trạm dọc chuỗi khối có trạm rồi hỏi đường thật đi qua các trạm đó.
    result = None
    for safe in dict.fromkeys((float(prefs["safe"]), min(float(prefs["safe"]), EMERGENCY_SAFE))):
        result = by_main_road(safe) or by_blocks(safe)
        if result:
            result["emergency"] = safe < prefs["safe"]
            break
    if result is None:
        return None

    line = [p for part in result["lines"] for p in part]
    total_km = sum(s["drive_km"] for s in result["steps"])
    result["tolls"] = [{"km": km, "name": t["name"], "price": t["p1"] if veh.get("toll_class", 1) == 1 else t["p2"]}
                       for km, t in tolls_on(Track([line], [max(total_km, 0.1)], veh), tolls)]
    charges = [s for s in result["steps"] if s["kind"] == "charge"]
    result.update(
        km=total_km,
        drive_min=sum(s["drive_min"] for s in result["steps"]),
        charge_min=sum(s["charge_min"] for s in charges),
        charge_cost=sum(s["cost"] for s in charges),
        toll_cost=sum(t["price"] for t in result["tolls"]),
        charges=len(charges),
        expanded=stats.get("expanded", 0),
    )
    return result


# ==============================================================================
# MÁY CHỦ BẢN ĐỒ (OSRM) VÀ ĐỘ CAO
# ==============================================================================
def make_osrm_road(fetch, base_url, avoid_highway=False, avoid_toll=False):
    """Tạo hàm road(points) dùng cho find_route.

    fetch(url, params) trả dict JSON, kể cả khi máy chủ báo lỗi tham số, và trả None khi mất mạng.
    Cả lộ trình chỉ gửi một yêu cầu, thay vì mỗi chặng một yêu cầu như trước.
    """
    wanted = [n for n, on in (("motorway", avoid_highway), ("toll", avoid_toll)) if on]
    # Máy chủ có thể không nhận một số kiểu tránh đường, khi đó bớt dần yêu cầu và báo lại
    tries = ([wanted] if len(wanted) > 1 else []) + [[n] for n in wanted] + [[]]
    usable = []

    def road(points):
        coords = ";".join(f"{lon:.6f},{lat:.6f}" for lat, lon in points)
        for exclude in (usable or tries):
            params = {"overview": "full", "geometries": "geojson", "steps": "false"}
            if exclude:
                params["exclude"] = ",".join(exclude)
            data = fetch(f"{base_url}/route/v1/driving/{coords}", params)
            if data is None:
                return None
            if data.get("code") == "Ok" and data.get("routes"):
                usable[:] = [exclude]
                route = data["routes"][0]
                line = [(lat, lon) for lon, lat in route["geometry"]["coordinates"]]
                legs = [(leg["distance"] / 1000.0, leg["duration"] / 60.0) for leg in route["legs"]]
                return {"lines": split_line(line, [km for km, _ in legs]), "legs": legs,
                        "not_avoided": [n for n in wanted if n not in exclude]}
        return None

    return road


def split_line(line, leg_km):
    """Cắt đường vẽ của cả tuyến thành từng chặng theo tỉ lệ km."""
    if len(leg_km) == 1:
        return [line]
    p = np.array(line, float)
    d = np.concatenate([[0.0], np.cumsum(haversine_km(p[:-1, 0], p[:-1, 1], p[1:, 0], p[1:, 1]))])
    cut = np.cumsum(leg_km) / max(sum(leg_km), 1e-9) * d[-1]
    idx = [0] + [int(np.abs(d - c).argmin()) for c in cut[:-1]] + [len(line) - 1]
    return [line[a:b + 1] if b > a else [line[a], line[min(a + 1, len(line) - 1)]] for a, b in zip(idx[:-1], idx[1:])]


def make_elevation(fetch, max_points=100):
    """Tạo hàm lấy độ cao dọc tuyến bằng một yêu cầu, thay cho việc hỏi độ cao từng trạm."""
    def elevation(lat, lon):
        pick = np.unique(np.linspace(0, len(lat) - 1, min(max_points, len(lat))).astype(int))
        data = fetch([{"latitude": round(float(lat[i]), 5), "longitude": round(float(lon[i]), 5)} for i in pick])
        if not data or len(data.get("results", [])) != len(pick):
            return None
        return np.interp(np.arange(len(lat)), pick, [float(x["elevation"]) for x in data["results"]])
    return elevation
