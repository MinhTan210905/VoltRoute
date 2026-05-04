import os, glob, math, time, re, heapq, json, requests
import numpy as np
import pandas as pd
import folium
from folium import plugins
from folium.plugins import FastMarkerCluster  
import streamlit as st
import streamlit.components.v1 as components
from datetime import datetime

# Cố gắng import KDTree để tìm trạm nhanh hơn
try:
    from scipy.spatial import cKDTree as KDTree
except Exception:
    KDTree = None

# ==============================================================================
# 🚀 CONSTANTS & CONFIG - OPTIMIZED
# ==============================================================================
CACHE_DIR = "cache_ev"
os.makedirs(CACHE_DIR, exist_ok=True)
STATIONS_PQ = os.path.join(CACHE_DIR, "stations.parquet")
COORDS_NPY = os.path.join(CACHE_DIR, "stations_coords.npy")
ELEVATION_NPY = os.path.join(CACHE_DIR, "elevations.npy")
ROUTES_CACHE = os.path.join(CACHE_DIR, "routes_cache.json")
OSRM_BASE = "https://router.project-osrm.org"

# Hằng số thực tế
CHARGING_PRICE = 3858
SPEED_HIGHWAY = 80.0
SPEED_CITY = 35.0
SPEED_RURAL = 60.0
COST_PER_MINUTE = 150
COST_PER_KM = 800
TOLL_WEIGHT = 500.0

VEHICLE_DB = {
    "VF e34": {"bat": 42.0, "range": 285, "charge_rate": 60, "consumption": 14.7, "toll_class": 1},
    "VF 5":   {"bat": 37.2, "range": 300, "charge_rate": 60, "consumption": 12.4, "toll_class": 1},
    "VF 6":   {"bat": 59.6, "range": 399, "charge_rate": 100, "consumption": 14.9, "toll_class": 1},
    "VF 8":   {"bat": 87.7, "range": 471, "charge_rate": 150, "consumption": 18.6, "toll_class": 2},
    "VF 9 (Eco)": {"bat": 92.0, "range": 438, "charge_rate": 150, "consumption": 21.0, "toll_class": 2},
}

LOCATIONS = {
    "TP. Hồ Chí Minh": (10.7769, 106.7009), "Hà Nội": (21.0285, 105.8542),
    "Đà Nẵng": (16.0544, 108.2022), "Hải Phòng": (20.8449, 106.6881),
    "Cần Thơ": (10.0452, 105.7469), "Khánh Hòa (Nha Trang)": (12.2388, 109.1967),
    "Quảng Ninh (Hạ Long)": (20.9092, 107.0945), "Bình Dương": (11.1697, 106.6368),
    "Đồng Nai (Biên Hòa)": (10.9574, 106.8427), "Bắc Ninh": (21.1861, 106.0763),
    "Đà Lạt": (11.9404, 108.4583), "Sapa": (22.3364, 103.8438),
}

# ==============================================================================
# 🎯 RULE-BASED TERRAIN & SPEED
# ==============================================================================
def get_terrain_factor(lat, lon, elevation=None):
    """Hệ số địa hình dựa trên vị trí & độ cao"""
    if (11.8 < lat < 12.1 and 108.3 < lon < 108.6):
        return 2.0
    if (22.2 < lat < 22.5 and 103.7 < lon < 103.9):
        return 2.0
    
    if elevation:
        if elevation > 1000:
            return 2.0
        elif elevation > 500:
            return 1.5
    
    return 1.0

def get_speed_for_location(lat, lon, avoid_highway=False):
    """Tốc độ dựa trên vùng"""
    major_cities = [
        (10.7769, 106.7009),
        (21.0285, 105.8542),
        (16.0544, 108.2022),
    ]
    
    for city_lat, city_lon in major_cities:
        dist_deg = math.sqrt((lat - city_lat)**2 + (lon - city_lon)**2)
        if dist_deg < 0.3:
            return SPEED_CITY
    
    return SPEED_RURAL if avoid_highway else SPEED_HIGHWAY

def calculate_consumption(speed, terrain_factor, base_consumption):
    """Tính tiêu hao pin"""
    speed_factor = 1.0
    if speed > 80:
        speed_factor = 1.0 + (speed - 80) * 0.01
    
    return base_consumption * speed_factor * terrain_factor

# ==============================================================================
# 📊 ELEVATION - CACHE
# ==============================================================================
@st.cache_data(ttl=86400)
def load_elevations_cached(stations):
    """Load elevation từ cache hoặc API"""
    if os.path.exists(ELEVATION_NPY):
        try:
            elevations = np.load(ELEVATION_NPY)
            if len(elevations) == len(stations):
                return elevations
        except:
            pass
    
    elevations = []
    coords = [[s['lat'], s['lon']] for s in stations]
    
    for i in range(0, len(coords), 50):
        chunk = coords[i:i+50]
        try:
            r = requests.post(
                "https://api.open-elevation.com/api/v1/lookup",
                json={"locations": [{"latitude": c[0], "longitude": c[1]} for c in chunk]},
                timeout=10
            )
            if r.status_code == 200:
                elevations.extend([item['elevation'] for item in r.json()['results']])
            else:
                elevations.extend([10] * len(chunk))
        except:
            elevations.extend([10] * len(chunk))
    
    try:
        np.save(ELEVATION_NPY, np.array(elevations))
    except:
        pass
    
    return np.array(elevations)

# ==============================================================================
# 🔧 UTILITY FUNCTIONS
# ==============================================================================
def _deg2rad(x): 
    return x * (math.pi / 180.0)

def haversine_rad(lat1_rad, lon1_rad, lat2_rad, lon2_rad):
    R = 6371.0
    dlat = lat2_rad - lat1_rad
    dlon = lon2_rad - lon1_rad
    a = math.sin(dlat * 0.5)**2 + math.cos(lat1_rad)*math.cos(lat2_rad)*math.sin(dlon * 0.5)**2
    return R * 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))

def heuristic(u_lat_rad, u_lon_rad, v_lat_rad, v_lon_rad, opt_mode, speed_base):
    """Heuristic đơn giản dựa trên khoảng cách haversine"""
    dist_km = haversine_rad(u_lat_rad, u_lon_rad, v_lat_rad, v_lon_rad)
    
    if opt_mode == 'TIME':
        return (dist_km / max(1e-6, speed_base)) * 60.0
    elif opt_mode == 'DIST':
        return dist_km
    elif opt_mode == 'COST':
        time_minutes = (dist_km / max(1e-6, speed_base)) * 60.0
        return (dist_km * COST_PER_KM) + (time_minutes * COST_PER_MINUTE)
    elif opt_mode == 'MIN_CHARGES':
        return dist_km * 0.001
    else:
        return dist_km

def extract_power(text):
    default_p = 11.0
    if text is None: return default_p
    if isinstance(text, (int, float)):
        try: return float(text)
        except: return default_p
    try: s = str(text)
    except: return default_p
    if not s or s.strip().lower() in ('nan', 'none', 'n/a'): return default_p
    s = s.replace('\u00d7', 'x').replace('\u00d8', '0')
    matches = re.findall(r"(\d{1,4}(?:[\.,]\d+)?)\s*kW", s, flags=re.IGNORECASE)
    nums = []
    for m in matches:
        try: nums.append(float(m.replace(',', '.')))
        except: continue
    if nums: return max(nums)
    all_nums = re.findall(r"(\d{1,4}(?:[\.,]\d+)?)", s)
    for tok in reversed(all_nums):
        try:
            val = float(tok.replace(',', '.'))
            if 1.0 <= val <= 350.0: return val
        except: continue
    return default_p

def classify_charger(power):
    if power < 22: return "AC", "Sạc chậm"
    if power >= 150: return "DC_SUPER", "Siêu nhanh"
    return "DC", "Sạc nhanh"

# ==============================================================================
# 📁 LOAD DATA
# ==============================================================================
def save_stations_cache(stations):
    try:
        pd.DataFrame(stations).to_parquet(STATIONS_PQ, index=False)
        coords = np.array([[s['lat'], s['lon']] for s in stations], dtype=float)
        np.save(COORDS_NPY, coords)
    except: 
        pass

def load_stations_cache():
    if os.path.exists(STATIONS_PQ) and os.path.exists(COORDS_NPY):
        try:
            stations = pd.read_parquet(STATIONS_PQ).to_dict(orient='records')
            coords = np.load(COORDS_NPY)
            kd = {'coords': coords, 'tree': KDTree(coords)} if KDTree and len(coords)>0 else {'coords': coords, 'tree': None}
            return stations, kd
        except: 
            pass
    return None, None

@st.cache_data
def load_tolls_smart(folder=".", enabled=False):
    tolls = []
    if folder == ".": folder = os.getcwd()
    
    all_files = glob.glob(os.path.join(folder, "*.xlsx")) + glob.glob(os.path.join(folder, "*.csv"))
    
    # Lọc file ưu tiên
    toll_files = [f for f in all_files if any(k in os.path.basename(f).lower() for k in ('thu_phi', 'thu-phi', 'fee', 'toll', 'bot'))]
    if not toll_files: 
        toll_files = all_files
    
    for f in toll_files:
        try:
            if f.lower().endswith(('.xlsx', '.xls')): 
                df = pd.read_excel(f, dtype=str)
            else: 
                df = pd.read_csv(f, dtype=str, on_bad_lines='skip')
            # Xử lý trường hợp header dính liền dữ liệu ---------------------------
            if len(df.columns) == 1 and ',' in str(df.columns[0]):
                header_str = str(df.columns[0])
                new_cols = [c.strip() for c in header_str.split(',')]
                
                # Tách dữ liệu
                df_split = df.iloc[:, 0].astype(str).str.split(',', expand=True)
                
                # Gán lại cột (nếu số lượng khớp)
                if df_split.shape[1] == len(new_cols):
                    df_split.columns = new_cols
                    df = df_split
            # ---------------------------------------------------------------------

            # Chuẩn hóa tên cột
            df.columns = [str(c).lower().strip().replace('"', '') for c in df.columns]
            
            col_lat = next((c for c in df.columns if any(x in c for x in ['lat', 'vĩ độ'])), None)
            col_lon = next((c for c in df.columns if any(x in c for x in ['lon', 'kinh độ'])), None)
            col_p   = next((c for c in df.columns if any(k in c for k in ['price', 'giá', 'p1', 'mức thu', 'fee', 'class_1'])), None)
            col_n   = next((c for c in df.columns if any(k in c for k in ['name', 'tên', 'station'])), None)
            
            if col_lat and col_lon:
                for idx, row in df.iterrows():
                    try:
                        if pd.isna(row[col_lat]) or pd.isna(row[col_lon]): continue
                        
                        raw_lat = str(row[col_lat]).replace(',', '.')
                        raw_lon = str(row[col_lon]).replace(',', '.')
                        
                        lat_matches = re.findall(r"[-+]?\d*\.\d+|\d+", raw_lat)
                        lon_matches = re.findall(r"[-+]?\d*\.\d+|\d+", raw_lon)

                        if not lat_matches or not lon_matches: continue

                        lat = float(lat_matches[0])
                        lon = float(lon_matches[0])
                        
                        # Kiểm tra tọa độ VN sơ bộ
                        if not (8 < lat < 24 and 102 < lon < 110): continue

                        name = str(row[col_n]).strip().replace('"', '') if col_n else f"Trạm thu phí {len(tolls)+1}"
                        
                        price = 35000
                        if col_p and pd.notna(row[col_p]):
                            nums = re.findall(r'\d+', str(row[col_p]).replace('.', '').replace(',', ''))
                            if nums: price = int(nums[0])
                        
                        tolls.append({
                            'name': name, 'lat': lat, 'lon': lon, 
                            'p1': price, 'p2': int(price * 1.5), 'type': 'toll',
                            'lat_rad': _deg2rad(lat), 'lon_rad': _deg2rad(lon)
                        })
                    except: continue
        except: 
            pass
            
    return tolls

@st.cache_data
def load_stations_smart(path_to_tram_sac_ev=r"D:\\Student_HCMUE\\TTNT\\DeTaiXeDien\\Tram_Sac_EV.xlsx"):
    specific_file = None
    if os.path.isfile(path_to_tram_sac_ev):
        folder = os.path.dirname(path_to_tram_sac_ev)
        specific_file = os.path.basename(path_to_tram_sac_ev)
    else:
        folder = path_to_tram_sac_ev
    
    folder = folder.replace("\\","/")
    if not os.path.isdir(folder): 
        return [], {}
    
    all_files = glob.glob(os.path.join(folder, "*.xlsx")) + glob.glob(os.path.join(folder, "*.xls")) + glob.glob(os.path.join(folder, "*.csv"))
    if specific_file: 
        all_files = [f for f in all_files if os.path.basename(f) == specific_file]
    
    station_files = [f for f in all_files if "Thu_Phi" not in os.path.basename(f) and "fee" not in os.path.basename(f).lower()]
    stations = []
    
    for f in station_files:
        try:
            if f.lower().endswith(('.xlsx','.xls')):
                xls = pd.ExcelFile(f)
                sheets_dict = {sh: pd.read_excel(f, sheet_name=sh, dtype=str) for sh in xls.sheet_names}
            else:
                sheets_dict = {'Sheet1': pd.read_csv(f, dtype=str, on_bad_lines='skip')}
            
            for sh_name, df in sheets_dict.items():
                df.columns = [str(c).strip().replace(':','').lower() for c in df.columns]
                col_wkt  = next((c for c in df.columns if 'wkt' in c), None)
                col_name = next((c for c in df.columns if 'tên trạm sạc' in c or 'tên trạm' in c or 'name' in c), None)
                col_addr = next((c for c in df.columns if 'địa chỉ' in c or 'address' in c), None)
                col_tru  = next((c for c in df.columns if 'trụ sạc' in c), None)
                col_nhan = next((c for c in df.columns if 'nhãn' in c), None)
                
                current_station = None
                for idx, row in df.iterrows():
                    try:
                        has_point = False
                        lat, lon = 0.0, 0.0
                        wkt_value = ""
                        
                        if col_wkt and pd.notna(row[col_wkt]):
                            wkt_str = str(row[col_wkt])
                            m = re.search(r'POINT\s*\(?\s*([-+]?\d+\.?\d*)\s+([-+]?\d+\.?\d*)\s*\)?', wkt_str, re.IGNORECASE)
                            if m:
                                lon = float(m.group(1))
                                lat = float(m.group(2))
                                has_point = True
                            else: 
                                wkt_value = wkt_str.strip()
                        
                        if has_point and lat != 0 and lon != 0:
                            if current_station: 
                                stations.append(current_station)
                            
                            name = str(row[col_name]).strip() if col_name and pd.notna(row[col_name]) else "Trạm sạc"
                            addr = str(row[col_addr]).strip() if col_addr and pd.notna(row[col_addr]) else "Chưa cập nhật"
                            desc_text = ""
                            if col_tru and pd.notna(row[col_tru]): 
                                desc_text = str(row[col_tru]).strip()
                            if col_nhan and pd.notna(row[col_nhan]): 
                                desc_text += " " + str(row[col_nhan]).strip()
                            
                            p = extract_power(desc_text)
                            current_station = {
                                'id': str(len(stations)), 
                                'name': name, 
                                'address': addr, 
                                'lat': lat, 
                                'lon': lon, 
                                'desc': desc_text, 
                                'power': p, 
                                'charger_code': '', 
                                'charger_name': '', 
                                'type':'station'
                            }
                        elif current_station and not has_point and (wkt_value or (col_tru and pd.notna(row[col_tru])) or (col_nhan and pd.notna(row[col_nhan]))):
                            desc_text = wkt_value
                            if col_tru and pd.notna(row[col_tru]): 
                                desc_text += " " + str(row[col_tru]).strip()
                            if col_nhan and pd.notna(row[col_nhan]): 
                                desc_text += " " + str(row[col_nhan]).strip()
                            p = extract_power(desc_text)
                            if p > current_station['power']:
                                current_station['power'] = p
                                current_station['desc'] = desc_text
                    except: 
                        continue
                
                if current_station: 
                    stations.append(current_station)
        except: 
            pass
    
    for s in stations:
        code, cname = classify_charger(s['power'])
        s['charger_code'] = code
        s['charger_name'] = cname
        s['lat_rad'] = _deg2rad(s['lat'])
        s['lon_rad'] = _deg2rad(s['lon'])
    
    save_stations_cache(stations)
    
    grid = {}
    grid_size = 0.5
    for s in stations:
        g = (int(s['lat']/grid_size), int(s['lon']/grid_size))
        grid.setdefault(g, []).append(s)
    
    if len(stations) > 0:
        elevations = load_elevations_cached(stations)
        for i, s in enumerate(stations):
            s['elevation'] = float(elevations[i])
            s['terrain_factor'] = get_terrain_factor(s['lat'], s['lon'], s['elevation'])
    
    return stations, grid

# ==============================================================================
# 💾 ROUTE CACHE FUNCTIONS
# ==============================================================================
def create_route_cache_key(start, end, waypoints, veh_model, opt_mode, bat, safe, target, avoid_toll, avoid_highway):
    """Tạo key duy nhất cho mỗi tuyến đường"""
    wp_str = "|".join([f"{w[0]:.4f},{w[1]:.4f}" for w in waypoints]) if waypoints else ""
    key = f"{start[0]:.4f},{start[1]:.4f}|{end[0]:.4f},{end[1]:.4f}|{wp_str}|{veh_model}|{opt_mode}|{bat}|{safe}|{target}|{avoid_toll}|{avoid_highway}"
    return key

def load_routes_cache():
    """Load cache tuyến đường từ file"""
    if os.path.exists(ROUTES_CACHE):
        try:
            with open(ROUTES_CACHE, 'r', encoding='utf-8') as f:
                return json.load(f)
        except:
            return {}
    return {}

def save_routes_cache(cache_dict):
    """Lưu cache tuyến đường vào file"""
    try:
        with open(ROUTES_CACHE, 'w', encoding='utf-8') as f:
            json.dump(cache_dict, f, ensure_ascii=False, indent=2)
    except:
        pass

def get_cached_path(cache_key):
    """Lấy đường đã lưu từ cache"""
    cache = load_routes_cache()
    if cache_key in cache:
        return cache[cache_key]
    return None

def save_path_to_cache(cache_key, path):
    """Lưu đường vừa tính toán vào cache"""
    cache = load_routes_cache()
    cache[cache_key] = path
    save_routes_cache(cache)

# ==============================================================================
# 🧮 CALCULATION FUNCTIONS
# ==============================================================================
def calc_charge_time(curr_pct, target_pct, station, veh, health_mode):
    if target_pct <= curr_pct: 
        return 0.0
    
    station_power = station.get('power', 11.0)
    vehicle_max_input = veh.get('charge_rate', veh.get('bat', 0))
    power = min(station_power, vehicle_max_input)
    
    if health_mode and station.get('charger_code') in ('DC','DC_SUPER'):
        power *= 0.85
    
    cap = veh.get('bat', 0.0)
    energy_needed = (target_pct - curr_pct) / 100.0 * cap
    
    if power <= 0: 
        return 0.0
    
    return (energy_needed / power) * 60.0

def energy_needed_kwh(curr_pct, target_pct, veh):
    cap = veh.get('bat', 0.0)
    return max(0.0, (target_pct - curr_pct) / 100.0 * cap)

def point_to_segment_dist(lat, lon, A, B):
    x0, y0 = lat, lon
    x1, y1 = A
    x2, y2 = B
    dx = x2 - x1
    dy = y2 - y1
    if dx == 0 and dy == 0: 
        return math.hypot(x0-x1, y0-y1)
    t = ((x0-x1)*dx + (y0-y1)*dy) / (dx*dx + dy*dy)
    t = max(0, min(1, t))
    px = x1 + t*dx
    py = y1 + t*dy
    return math.hypot(x0-px, y0-py)

def check_toll(u, v, tolls, v_class):
    if v_class == 0 or not tolls: return 0, None
    if 'lat' not in u or 'lon' not in u or 'lat' not in v or 'lon' not in v: return 0, None
    
    try:
        lat1, lon1 = float(u['lat']), float(u['lon'])
        lat2, lon2 = float(v['lat']), float(v['lon'])
    except: return 0, None
    
    min_lat, max_lat = min(lat1, lat2), max(lat1, lat2)
    min_lon, max_lon = min(lon1, lon2), max(lon1, lon2)
    
    BUFFER = 0.3
    candidates = []
    
    for t in tolls:
        t_lat, t_lon = t['lat'], t['lon']
        if (min_lat - BUFFER <= t_lat <= max_lat + BUFFER) and \
           (min_lon - BUFFER <= t_lon <= max_lon + BUFFER):
            dist_km = point_to_segment_dist(t_lat, t_lon, (lat1, lon1), (lat2, lon2)) * 111
            if dist_km < 40.0:
                candidates.append((t, dist_km))
    
    if candidates:
        candidates.sort(key=lambda x: x[1])
        best_toll = candidates[0][0]
        price = best_toll['p1'] if v_class == 1 else best_toll['p2']
        return price, best_toll['name']
    
    return 0, None

# ==============================================================================
# 🚀 A* ALGORITHM 
# ==============================================================================
def find_path_astar(stations, grid, tolls, start, end, waypoints, veh, prefs, kd_struct=None, force_emergency=False):
    """A* TỐI ƯU """
    full_path = []
    curr_bat = prefs['bat']
    points = [start] + waypoints + [end]
    node_map_global = {s['id']: s for s in stations}
    
    def kd_neighbors(u_lat, u_lon, max_km):
        if not kd_struct or kd_struct.get('tree') is None: 
            return []
        deg_radius = (max_km / 111.0) * 1.2
        idxs = kd_struct['tree'].query_ball_point([u_lat, u_lon], r=deg_radius)
        return [stations[i] for i in idxs]
    
    MAX_CANDIDATES = 12
    visited_toll_global = set()
    
    for i in range(len(points)-1):
        p_start = points[i]
        p_end = points[i+1]
        
        n_start = {'id': f'WP_{i}' if i>0 else 'START', 'lat': p_start[0], 'lon': p_start[1], 'type': 'wp'}
        n_end   = {'id': f'WP_{i+1}' if i < len(points)-2 else 'END', 'lat': p_end[0], 'lon': p_end[1], 'type': 'wp'}
        n_start['lat_rad'] = _deg2rad(n_start['lat'])
        n_start['lon_rad'] = _deg2rad(n_start['lon'])
        n_end['lat_rad']   = _deg2rad(n_end['lat'])
        n_end['lon_rad']   = _deg2rad(n_end['lon'])
        
        veh_range = veh.get('range', 1.0)
        veh_toll_class = veh.get('toll_class', 1)
        opt_mode = prefs.get('opt')
        safe_level = prefs.get('safe', 20)
        target_pref = prefs.get('target', 80)
        health_pref = prefs.get('health', False)
        avoid_highway = prefs.get('avoid_highway', False)
        avoid_toll_mode = prefs.get('avoid_toll', False)
        
        speed_base = get_speed_for_location(n_start['lat'], n_start['lon'], avoid_highway)
        is_emergency = force_emergency or (curr_bat < safe_level)
        
        pq = []
        h0 = heuristic(n_start['lat_rad'], n_start['lon_rad'], n_end['lat_rad'], n_end['lon_rad'], opt_mode, speed_base)
        heapq.heappush(pq, (h0, 0.0, 0, n_start['id'], curr_bat, [(n_start['id'], curr_bat, 0, 0.0, 0, "", 0)]))
        
        visited = {}
        seg_path = None
        
        node_map = dict(node_map_global)
        node_map[n_start['id']] = n_start
        node_map[n_end['id']] = n_end
        
        neighbor_cache = {}
        
        while pq:
            _, g, num_charges, uid, bat, path = heapq.heappop(pq)
            
            if uid == n_end['id']:
                seg_path = path
                curr_bat = bat
                break
            
            state = (uid, int(bat/10))
            if state in visited and visited[state] <= g: 
                continue
            visited[state] = g
            
            u = node_map.get(uid)
            if u is None: 
                continue
            
            if uid in neighbor_cache:
                grid_neighbors = neighbor_cache[uid]
            else:
                kd_cands = kd_neighbors(u['lat'], u['lon'], veh_range * 1.8) if kd_struct else []
                grid_neighbors = kd_cands if kd_cands else stations
                neighbor_cache[uid] = grid_neighbors
            
            candidates = []
            u_lat_rad = u.get('lat_rad', _deg2rad(u['lat']))
            u_lon_rad = u.get('lon_rad', _deg2rad(u['lon']))
            
            for s in grid_neighbors:
                if s.get('lat') == u.get('lat') and s.get('lon') == u.get('lon'): 
                    continue
                
                s_lat_rad = s.get('lat_rad', _deg2rad(s['lat']))
                s_lon_rad = s.get('lon_rad', _deg2rad(s['lon']))
                
                d = haversine_rad(u_lat_rad, u_lon_rad, s_lat_rad, s_lon_rad)
                if d <= veh_range * 0.85:
                    candidates.append((s, d))
            
            d_end = haversine_rad(u_lat_rad, u_lon_rad, n_end['lat_rad'], n_end['lon_rad'])
            if d_end <= veh_range * 0.8:
                candidates.append((n_end, d_end))
            
            if not candidates: 
                continue
            
            candidates.sort(key=lambda x: x[1])
            candidates = candidates[:MAX_CANDIDATES]
            
            for v, dist in candidates:
                terrain = v.get('terrain_factor', 1.0)
                speed = get_speed_for_location(v['lat'], v['lon'], avoid_highway)
                consumption = calculate_consumption(speed, terrain, veh.get('consumption', 15.0))
                
                loss_kwh = (dist / 100.0) * consumption
                loss = (loss_kwh / veh.get('bat', 42.0)) * 100.0
                arr_bat = bat - loss
                
                min_allowed = 5.0 if is_emergency else safe_level
                if v['id'] == n_end['id']: 
                    min_allowed = 5.0
                
                if arr_bat < min_allowed: 
                    continue
                
                toll, tname = 0, None
                if tolls and veh_toll_class > 0 and not avoid_toll_mode:
                    toll, tname = check_toll(u, v, tolls, veh_toll_class)
                    if tname and tname in visited_toll_global:
                        toll = 0
                        tname = None
                    elif tname and toll > 0:
                        visited_toll_global.add(tname)
                
                penalty_toll = 0
                if avoid_toll_mode and toll > 0: 
                    penalty_toll = toll * TOLL_WEIGHT * 500 
                
                drive_time = (dist / speed) * 60.0
                
                if opt_mode == 'TIME':
                    step_cost = drive_time + (penalty_toll / COST_PER_MINUTE if penalty_toll > 0 else 0)
                elif opt_mode == 'DIST':
                    step_cost = dist + (penalty_toll / COST_PER_KM if penalty_toll > 0 else 0)
                elif opt_mode == 'MIN_CHARGES':
                    step_cost = penalty_toll
                else:  
                    step_cost = toll + penalty_toll + (drive_time * COST_PER_MINUTE) + (dist * COST_PER_KM)
                
                new_g = g + step_cost
                h_val = heuristic(v.get('lat_rad', 0), v.get('lon_rad', 0), n_end['lat_rad'], n_end['lon_rad'], opt_mode, speed_base)
                
                new_path = path + [(v['id'], arr_bat, 0, drive_time, toll, tname or "", num_charges)]
                
                if opt_mode == 'MIN_CHARGES':
                    heapq.heappush(pq, (num_charges, new_g + h_val, num_charges, v['id'], arr_bat, new_path))
                else:
                    heapq.heappush(pq, (new_g + h_val, new_g, num_charges, v['id'], arr_bat, new_path))
                
                # LOGIC SẠC PIN ĐÚNG - Sạc khi CẦN THIẾT
                if u.get('type') == 'station':
                    dist_to_end = haversine_rad(u_lat_rad, u_lon_rad, n_end['lat_rad'], n_end['lon_rad'])
                    battery_needed_pct = (dist_to_end / veh_range) * 100 * 1.2
                    
                    should_charge = (bat < battery_needed_pct + safe_level) or (bat < target_pref and opt_mode == 'MIN_CHARGES')
                    
                    if should_charge and target_pref > bat:
                        c_time = calc_charge_time(bat, target_pref, u, veh, health_pref)
                        new_bat = target_pref - loss
                        
                        if new_bat < min_allowed:
                            continue
                        
                        pre = path[:-1]
                        curr_s = path[-1]
                        upd_curr = (curr_s[0], curr_s[1], target_pref, c_time, curr_s[4], curr_s[5], num_charges + 1)
                        path_chg = pre + [upd_curr, (v['id'], new_bat, 0, drive_time, toll, tname or "", num_charges + 1)]
                        
                        if opt_mode == 'TIME':
                            c_cost = c_time
                        elif opt_mode == 'COST':
                            energy = energy_needed_kwh(bat, target_pref, veh)
                            c_cost = energy * CHARGING_PRICE
                        else:
                            c_cost = 0
                        
                        total_g_chg = new_g + c_cost
                        
                        if opt_mode == 'MIN_CHARGES':
                            heapq.heappush(pq, (num_charges + 1, total_g_chg + h_val, num_charges + 1, v['id'], new_bat, path_chg))
                        else:
                            heapq.heappush(pq, (total_g_chg + h_val, total_g_chg, num_charges + 1, v['id'], new_bat, path_chg))
        
        if seg_path is None: 
            return None
        if i > 0: 
            seg_path = seg_path[1:]
        full_path.extend(seg_path)
    
    return full_path

# ==============================================================================
# 🎨 DRAW MAP
# ==============================================================================
@st.cache_data
def osrm_route_geojson(a_lat, a_lon, b_lat, b_lon, avoid_highway=False):
    coords = f"{a_lon},{a_lat};{b_lon},{b_lat}"
    params = {"overview": "full", "geometries": "geojson"}
    if avoid_highway: params["exclude"] = "motorway"
    
    try:
        r = requests.get(f"{OSRM_BASE}/route/v1/driving/{coords}", params=params, timeout=5)
        if r.status_code == 200:
            j = r.json()
            if j.get('routes'): 
                return [[lat, lon] for lon, lat in j['routes'][0]['geometry']['coordinates']]
    except: 
        pass
    return None

def draw_map_enhanced(stations, tolls, path=None, follow_roads=True, user_pos=None, veh_info=None, show_tolls=False, avoid_highway=False):
    center = [16.0, 108.0]
    zoom = 6
    if user_pos: 
        center = user_pos
        zoom = 12 if path else 10
    
    m = folium.Map(location=center, zoom_start=zoom, tiles='CartoDB positron')
    plugins.LocateControl(auto_start=False).add_to(m)
    
    if not path and len(stations) > 500:
        data_points = [[s['lat'], s['lon']] for s in stations]
        FastMarkerCluster(data_points, disableClusteringAtZoom=13).add_to(m)
    elif not path and len(stations) > 100:
        marker_cluster = plugins.MarkerCluster(name='Trạm sạc', disableClusteringAtZoom=15).add_to(m)
        for s in stations:
            p = s.get('power', 0)
            color = '#10B981' if p >= 150 else ('#F59E0B' if p >= 60 else '#8B5CF6')
            folium.CircleMarker([s['lat'], s['lon']], radius=2, color=color, fill=True, fill_color=color, fill_opacity=0.7, weight=0).add_to(marker_cluster)
    else:
        marker_cluster = plugins.MarkerCluster(name='Trạm sạc', disableClusteringAtZoom=14).add_to(m)
        for s in stations:
            p = s.get('power', 0)
            color = '#10B981' if p >= 150 else ('#F59E0B' if p >= 60 else '#8B5CF6')
            popup = f"<b>{s['name']}</b><br>🏠 {s.get('address','?')}<br>⚡ {p} kW"
            folium.CircleMarker([s['lat'], s['lon']], radius=3, color=color, fill=True, fill_color=color, fill_opacity=0.8, popup=popup, weight=0).add_to(marker_cluster)
    
    fg_t = folium.FeatureGroup(name='Trạm Thu Phí', show=False).add_to(m)
    if tolls:
        for t in tolls:
            try: 
                folium.CircleMarker([t['lat'], t['lon']], radius=6, color='purple', fill=True, fill_color='purple', fill_opacity=0.9, tooltip=f"{t.get('name','BOT')}").add_to(fg_t)
            except: 
                pass
    
    if path and len(path) > 1 and user_pos:
        s_lookup = {s['id']: s for s in stations}
        node_coords = []
        
        for step in path:
            nid, bat_after, chg_tgt, tmin, toll, tname, num_chg = step
            if nid == 'START' and 'start_coords' in st.session_state: 
                node_coords.append(list(st.session_state.start_coords))
            elif nid == 'END' and 'end_coords' in st.session_state: 
                node_coords.append(list(st.session_state.end_coords))
            elif nid in s_lookup and chg_tgt > 0: 
                node_coords.append([s_lookup[nid]['lat'], s_lookup[nid]['lon']])
        
        if len(node_coords) >= 2:
            fg_route = folium.FeatureGroup(name='Lộ trình', show=True).add_to(m)
            route_points = []
            
            for a, b in zip(node_coords[:-1], node_coords[1:]):
                seg = osrm_route_geojson(a[0], a[1], b[0], b[1], avoid_highway)
                if seg: route_points.extend(seg)
                else: route_points.append(a)
            
            if node_coords: route_points.append(node_coords[-1])
            
            if len(route_points) > 1:
                try: 
                    plugins.AntPath(route_points, color="#2979FF", weight=5, opacity=0.8, delay=800).add_to(fg_route)
                except: 
                    folium.PolyLine(route_points, color="#2979FF", weight=4, opacity=0.9).add_to(fg_route)
                try: m.fit_bounds(route_points)
                except: pass
            
            for step in path:
                nid, bat_after, chg_tgt, tmin, toll, tname, num_chg = step
                
                if nid == 'START' and 'start_coords' in st.session_state:
                    folium.Marker(list(st.session_state.start_coords), icon=folium.Icon(color='green', icon='play', prefix='fa'), tooltip="🚩 Xuất phát").add_to(fg_route)
                
                elif nid == 'END' and 'end_coords' in st.session_state:
                    folium.Marker(list(st.session_state.end_coords), icon=folium.Icon(color='red', icon='flag', prefix='fa'), tooltip="🏁 Đích đến").add_to(fg_route)
                
                elif nid in s_lookup and chg_tgt > 0:
                    s = s_lookup[nid]
                    energy = energy_needed_kwh(bat_after, chg_tgt, veh_info)
                    cost = energy * CHARGING_PRICE
                    html = f"""<div style="font-family: Arial; width: 220px;"><h4 style="color: #2962FF; margin:0;">⚡ {s['name']}</h4><div style="font-size:12px; color:grey">Công suất: {s.get('power','?')} kW</div><hr style="margin:5px 0"><b>🔋 Pin:</b> {bat_after:.1f}% → <b style="color:green">{chg_tgt:.1f}%</b><br><b>🔌 Nạp:</b> {energy:.1f} kWh<br><b>⏱ Thời gian:</b> {int(tmin)} phút<br><b>💰 Chi phí:</b> <span style="color:red; font-weight:bold">{int(cost):,} đ</span></div>"""
                    folium.Marker([s['lat'], s['lon']], icon=folium.Icon(color='blue', icon='bolt', prefix='fa'), popup=folium.Popup(html, max_width=300), tooltip=f"⚡ Sạc tại {s['name']}").add_to(fg_route)
    
    folium.LayerControl().add_to(m)
    return m

# ==============================================================================
# 🎯 MAIN APP
# ==============================================================================
def main():
    st.set_page_config(page_title="EV Routing", page_icon="⚡", layout="wide")
    
    st.markdown("""
    <style>
        .stApp {background-color: #f8f9fa;}
        .route-card {
            background-color: white;
            padding: 15px;
            border-radius: 10px;
            margin-bottom: 10px;
            box-shadow: 0 2px 5px rgba(0,0,0,0.1);
            border-left: 5px solid #ccc;
        }
        .card-start { border-left-color: #2E7D32; }
        .card-charge { border-left-color: #2962FF; }
        .card-end { border-left-color: #D50000; }
        .route-info { font-size: 14px; color: #333; }
        .route-highlight { font-weight: bold; color: #00C853; }
        .route-cost { font-weight: bold; color: #D50000; }
        .small-text { font-size: 12px; color: #666; }
        .scrollable-container {
            max-height: 650px;
            overflow-y: auto;
            padding-right: 10px;
        }
    </style>
    """, unsafe_allow_html=True)
    
    stations_cache, kd_cache = load_stations_cache()
    
    if stations_cache:
        stations = stations_cache
        kd_struct = kd_cache
    else:
        current_folder = os.path.dirname(os.path.abspath(__file__))
        stations, grid = load_stations_smart(current_folder)
        
        if KDTree and stations:
            coords = np.array([[s['lat'], s['lon']] for s in stations], dtype=float)
            kd_struct = {'coords': coords, 'tree': KDTree(coords)}
        else: 
            kd_struct = {'coords': np.array([[s['lat'], s['lon']] for s in stations]), 'tree': None}
    
    tolls = load_tolls_smart(folder=os.path.dirname(os.path.abspath(__file__)), enabled=True)
    
    st.sidebar.header("🚘 CẤU HÌNH XE")
    st.sidebar.caption(f"📊 Đã tải: **{len(stations)}** trạm sạc | **{len(tolls)}** trạm thu phí")
    
    model = st.sidebar.selectbox("🚗 Dòng xe", list(VEHICLE_DB.keys()))
    veh = VEHICLE_DB[model]
    
    st.sidebar.header("📍 LỘ TRÌNH")
    start_sel = st.sidebar.selectbox("🚩 Điểm đi", list(LOCATIONS.keys()), index=0)
    end_sel = st.sidebar.selectbox("🏁 Điểm đến", list(LOCATIONS.keys()), index=1)
    wps = st.sidebar.multiselect("📌 Điểm dừng (tùy chọn)", list(LOCATIONS.keys()), default=[])
    
    bat = st.sidebar.slider("🔋 Pin hiện tại (%)", 10, 100, 80, step=5)
    safe = st.sidebar.slider("⚠️ Ngưỡng an toàn (%)", 5, 50, 20, step=5)
    
    st.sidebar.subheader("⚙️ Tùy chọn nâng cao")
    
    opt = st.sidebar.selectbox("🎯 Ưu tiên", ['⏱️ Thời gian nhanh nhất', '💰 Chi phí thấp nhất', '📏 Quãng đường ngắn nhất', '🔌 Ít trạm sạc nhất'])
    
    is_min_charge = ('Ít trạm sạc' in opt)
    health = st.sidebar.checkbox("🛡️ Bảo vệ pin sạc", value=True, disabled=is_min_charge)
    if is_min_charge:
        st.sidebar.warning("⚠️ Chế độ 'Ít trạm sạc': Tự động tắt bảo vệ pin & sạc 100%!")
    if 'Thời gian' in opt: opt_code = 'TIME'
    elif 'Chi phí' in opt: opt_code = 'COST'
    elif 'Quãng đường' in opt: opt_code = 'DIST'
    elif 'Ít trạm sạc' in opt: opt_code = 'MIN_CHARGES'
    else: opt_code = 'TIME'
    
    c1, c2 = st.sidebar.columns(2)
    with c1: avoid_toll = st.checkbox("🚫 Tránh thu phí")
    with c2: avoid_highway = st.checkbox("🛣️ Tránh cao tốc")
    
    submit = st.sidebar.button("🚀 TÌM LỘ TRÌNH", type="primary", use_container_width=True)
    
    if 'map_html' not in st.session_state or st.session_state.get('last_start') != start_sel:
        with st.spinner(f"🗺️ Đang khởi tạo bản đồ ({len(stations)} trạm)..."):
            initial_center = LOCATIONS[start_sel]
            m_default = draw_map_enhanced(stations, tolls, path=None, user_pos=initial_center, veh_info=veh)
            st.session_state['map_html'] = m_default.get_root().render()
            st.session_state['last_start'] = start_sel
    
    if submit:
        if start_sel == end_sel:
            st.error("❌ Điểm đi và đến trùng nhau!")
            st.stop()
        
        st.session_state.start_coords = LOCATIONS[start_sel]
        st.session_state.end_coords = LOCATIONS[end_sel]
        wp_coords = [LOCATIONS[x] for x in wps]
        
        target_charge = 100 if opt_code == 'MIN_CHARGES' else (80 if health else 90)
        
        if bat < safe:
            st.warning(f"⚠️ Pin ({bat}%) < ngưỡng an toàn ({safe}%)!", icon="🚨")
        
        prefs = {
            'bat': bat, 'safe': safe, 'target': target_charge, 'opt': opt_code,
            'avoid_toll': avoid_toll, 'avoid_highway': avoid_highway, 'health': health
        }
        
        # 💾 Kiểm tra cache trước
        cache_key = create_route_cache_key(
            st.session_state.start_coords, st.session_state.end_coords, wp_coords,
            model, opt_code, bat, safe, target_charge, avoid_toll, avoid_highway
        )
        
        cached_path = get_cached_path(cache_key)
        elapsed = 0
        if cached_path:
            path = cached_path
            st.session_state.route = path
            st.session_state.start_name = start_sel
            st.session_state.end_name = end_sel
            st.success("⚡ Tuyến đường từ cache!")
        else:
            with st.spinner("🔍 Đang tính toán lộ trình tối ưu..."):
                start_time = time.time()
                path = find_path_astar(stations, None, tolls, st.session_state.start_coords, st.session_state.end_coords, wp_coords, veh, prefs, kd_struct=kd_struct)
                elapsed = time.time() - start_time
                
                if not path:
                    st.warning("⚠️ Không tìm thấy đường! Thử chế độ CỨU HỘ...")
                    path = find_path_astar(stations, None, tolls, st.session_state.start_coords, st.session_state.end_coords, wp_coords, veh, prefs, kd_struct=kd_struct, force_emergency=True)
                    elapsed = time.time() - start_time
                
                # 💾 Lưu vào cache nếu tìm thấy đường
                if path:
                    save_path_to_cache(cache_key, path)
                    st.success(f"✅ Tuyến đường đã được lưu cache! (Tính trong {elapsed:.1f}s)")
                
                st.session_state.route = path
                st.session_state.start_name = start_sel
                st.session_state.end_name = end_sel
        
        if 'route' in st.session_state and st.session_state.route:
                m = draw_map_enhanced(stations, tolls, path=path, follow_roads=True, user_pos=st.session_state.start_coords, veh_info=veh, avoid_highway=avoid_highway)
                st.session_state['map_html'] = m.get_root().render()
                if elapsed > 0:
                    st.success(f"✅ Đã tìm thấy lộ trình trong {elapsed:.1f} giây!")
    
    st.markdown("""
        <style>
            .header-container {
                background-color: white;
                padding: 20px 25px;
                border-radius: 15px;
                box-shadow: 0 4px 12px rgba(0,0,0,0.1);
                margin-bottom: 25px;
                text-align: center;
                border: 1px solid #e0e0e0;
            }
            .header-title {
                color: #212529; /* Màu đen xám nhẹ cho sang, đỡ gắt hơn đen tuyền */
                /* Dùng font Segoe UI (chuẩn Windows) hoặc Roboto cho mượt */
                font-family: 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;
                font-size: 32px;
                font-weight: 700; /* Giảm từ 800 xuống 700 cho đỡ vỡ nét */
                margin-bottom: 8px;
                display: flex;
                align-items: center;
                justify-content: center;
                gap: 12px;
                letter-spacing: -0.5px; /* Thu hẹp khoảng cách chữ xíu cho hiện đại */
            }
            .header-subtitle {
                color: #555;
                font-family: 'Segoe UI', sans-serif;
                font-size: 16px;
                line-height: 1.6;
                margin-top: 0;
            }
            .tech-tag {
                background-color: #f8f9fa;
                color: #333;
                padding: 3px 10px;
                border-radius: 6px;
                font-weight: 500;
                font-size: 13px;
                margin: 0 4px;
                border: 1px solid #dee2e6;
                display: inline-block; /* Giữ khung tag không bị méo */
            }
        </style>
        
        <div class="header-container">
            <div class="header-title">
                <span>🚗⚡</span> Hệ Thống Tìm Đường Xe Điện - A* Search
            </div>
            <div class="header-subtitle">
                <b>Môn học:</b> Trí Tuệ Nhân Tạo &nbsp;|&nbsp; <b>GV:</b> ThS. Võ Hoàng Quân
                <br>
                <div style="margin-top: 8px;">
                    <b>Công nghệ:</b> 
                    <span class="tech-tag">Python</span>
                    <span class="tech-tag">Streamlit</span>
                    <span class="tech-tag">Folium</span>
                    <span class="tech-tag">OSRM API</span>
                    <span class="tech-tag">A* Algorithm</span>
                </div>
            </div>
        </div>
    """, unsafe_allow_html=True)
    
    col_map, col_list = st.columns([2.5, 1.2])
    
    with col_map:
        if 'route' in st.session_state and st.session_state.route:
            st.subheader(f"🗺️ Lộ trình: **{st.session_state.get('start_name', '?')}** → **{st.session_state.get('end_name', '?')}**")
        else: 
            st.subheader("🗺️ Bản đồ Trạm sạc EV Việt Nam")
        
        components.html(st.session_state['map_html'], height=750, scrolling=True)
    
    with col_list:
        st.subheader("📋 Chi tiết lộ trình")
        
        if 'route' in st.session_state and st.session_state.route:
            path = st.session_state.route
            s_lookup = {s['id']: s for s in stations}
            
            total_toll = 0
            total_charge_cost = 0
            total_charge_time = 0
            num_charges = 0
            total_km = 0.0
            toll_names_passed = set()
            
            for i, step in enumerate(path):
                nid, bat_after, chg_tgt, tmin, toll, tname, _ = step
                
                if nid in s_lookup and chg_tgt > 0:
                    num_charges += 1
                    total_charge_time += tmin
                    
                    if i > 0:
                        prev_bat = path[i-1][1]
                        energy = energy_needed_kwh(prev_bat, chg_tgt, veh)
                    else:
                        energy = energy_needed_kwh(bat_after, chg_tgt, veh)
                    
                    total_charge_cost += energy * CHARGING_PRICE
                
                if i > 0:
                    prev_step = path[i-1]
                    prev_bat_start = prev_step[2] if prev_step[2] > 0 else prev_step[1]
                    bat_used = prev_bat_start - bat_after
                    km_segment = (bat_used / 100.0) * veh.get('range', 0)
                    total_km += max(0, km_segment)
                
                if toll > 0:
                    total_toll += toll
                if tname and tname not in toll_names_passed:
                    toll_names_passed.add(tname)
            
            total_drive_time = sum(step[3] for step in path)
            total_time = total_drive_time + total_charge_time
            
            st.info(f"""
            **📊 TỔNG KẾT:**
            
            📏 **Quãng đường:** {total_km:.1f} km
            
            ⏱️ **Thời gian:**
            - Di chuyển: {int(total_drive_time)} phút ({int(total_drive_time//60)}h{int(total_drive_time%60)}p)
            - Sạc pin: {int(total_charge_time)} phút ({int(total_charge_time//60)}h{int(total_charge_time%60)}p)
            - **Tổng:** {int(total_time)} phút ({int(total_time//60)}h{int(total_time%60)}p)
            
            ⚡ **Sạc điện:**
            - Số lần: {num_charges}
            - Chi phí: **{int(total_charge_cost):,} đ**
            
            🚧 **Thu phí:**
            - Số trạm: {len(toll_names_passed)}
            - Chi phí: **{int(total_toll):,} đ**
            
            💵 **TỔNG CHI PHÍ: {int(total_charge_cost + total_toll):,} đ**
            """)
            
            st.markdown("---")
            
            scroll_content = '<div class="scrollable-container">'
            
            for i, step in enumerate(path):
                nid, bat_after, chg_tgt, tmin, toll, tname, _ = step
                
                if nid == 'START':
                    scroll_content += f"""<div class="route-card card-start"><b>🚩 Xuất phát: {st.session_state.get('start_name', '?')}</b><br><span class="small-text">🔋 Pin: {bat}%</span></div>"""
                    continue
                
                if toll > 0 and tname:
                    scroll_content += f'<div style="background:#fff3cd; padding:8px; border-radius:5px; margin:5px 0; border-left:3px solid #ffc107;">🚧 <b>{tname}</b><br>💸 Phí: <b style="color:#D50000">{int(toll):,} đ</b></div>'
                
                if nid in s_lookup and chg_tgt > 0:
                    s = s_lookup[nid]
                    
                    if i > 0:
                        prev_bat = path[i-1][1]
                        energy = energy_needed_kwh(prev_bat, chg_tgt, veh)
                    else:
                        energy = energy_needed_kwh(bat_after, chg_tgt, veh)
                    
                    cost = energy * CHARGING_PRICE
                    scroll_content += f"""<div class="route-card card-charge"><div style="display:flex; justify-content:space-between;"><b>⚡ {s['name']}</b><span style="color:#F57F17; font-weight:bold">{s.get('power','?')} kW</span></div><div class="small-text">{s.get('address','')}</div><hr style="margin:5px 0;"><div class="route-info">🔋 Sạc: {bat_after:.1f}% ➜ <span class="route-highlight">{chg_tgt:.0f}%</span><br>🔌 Nạp: {energy:.1f} kWh | ⏱ {int(tmin)} phút<br>💰 <span class="route-cost">{int(cost):,} đ</span></div></div>"""
                
                elif nid == 'END':
                    scroll_content += f"""<div class="route-card card-end"><b>🏁 Đích đến: {st.session_state.get('end_name', '?')}</b><br><span class="route-info">🔋 Pin còn: <b style="color:{'green' if bat_after > safe else 'red'}">{bat_after:.1f}%</b></span></div>"""
            
            scroll_content += '</div>'
            st.markdown(scroll_content, unsafe_allow_html=True)
        
        else:
            st.info("👈 **Hướng dẫn:**\n\n1. Chọn xe và lộ trình\n2. Điều chỉnh pin & tùy chọn\n3. Bấm **Tìm lộ trình**")
            
            st.markdown("---")
            st.markdown("### 📊 Thống kê")
            
            ac_count = sum(1 for s in stations if s.get('charger_code') == 'AC')
            dc_count = sum(1 for s in stations if s.get('charger_code') == 'DC')
            super_count = sum(1 for s in stations if s.get('charger_code') == 'DC_SUPER')
            
            st.write(f"🟣 **Sạc chậm:** {ac_count} trạm")
            st.write(f"🟠 **Sạc nhanh:** {dc_count} trạm")
            st.write(f"🟢 **Siêu nhanh:** {super_count} trạm")
if __name__ == '__main__':
    main()