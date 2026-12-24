import glob
import html
import os
import re
import time

import folium
import pandas as pd
import requests
import streamlit as st
import streamlit.components.v1 as components
from folium import plugins
from folium.plugins import FastMarkerCluster

from routing import (
    StationGrid, classify_charger, find_route, load_stations,
    make_elevation, make_osrm_road,
)

# ==============================================================================
# 🚀 CONSTANTS & CONFIG
# ==============================================================================
APP_DIR = os.path.dirname(os.path.abspath(__file__))
STATIONS_JSON = os.path.join(APP_DIR, "Trạm sạc.json")
OSRM_BASE = "https://router.project-osrm.org"
ELEVATION_URL = "https://api.open-elevation.com/api/v1/lookup"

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
# 📁 LOAD DATA
# ==============================================================================
@st.cache_resource
def load_grid():
    """Đọc trạm sạc và chia khối một lần, các lượt sau dùng lại."""
    return StationGrid(load_stations(STATIONS_JSON))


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
                            'p1': price, 'p2': int(price * 1.5), 'type': 'toll'
                        })
                    except: continue
        except: 
            pass
            
    return tolls

# ==============================================================================
# 🌐 GỌI MÁY CHỦ BẢN ĐỒ
# ==============================================================================
@st.cache_data(ttl=86400, max_entries=200, show_spinner=False)
def _get_json(url, params):
    # Lỗi mạng sẽ ném ngoại lệ nên không bị lưu cache. Lỗi 4xx vẫn có JSON mô tả lý do.
    r = requests.get(url, params=params, timeout=15)
    if r.status_code >= 500 or r.status_code == 429:
        r.raise_for_status()
    return r.json()


def fetch_osrm(url, params):
    try:
        return _get_json(url, params)
    except (requests.RequestException, ValueError):
        return None


@st.cache_data(ttl=86400, max_entries=200, show_spinner=False)
def _post_elevation(locations):
    r = requests.post(ELEVATION_URL, json={"locations": locations}, timeout=6)
    r.raise_for_status()
    return r.json()


def fetch_elevation(locations):
    try:
        return _post_elevation(locations)
    except (requests.RequestException, ValueError):
        return None


# ==============================================================================
# 🎨 DRAW MAP
# ==============================================================================
# Vẽ mỗi trạm ở phía trình duyệt, nhẹ hơn nhiều so với tạo từng marker bằng Folium
STATION_CALLBACK = """
function (row) {
    var p = row[3];
    var color = p === null ? '#9CA3AF' : (p >= 150 ? '#10B981' : (p >= 22 ? '#F59E0B' : '#8B5CF6'));
    var marker = L.circleMarker(new L.LatLng(row[0], row[1]),
        {radius: 5, color: color, weight: 1, fillColor: color, fillOpacity: 0.8});
    var box = document.createElement('div');
    var name = document.createElement('b');
    name.textContent = row[2];
    box.appendChild(name);
    box.appendChild(document.createElement('br'));
    box.appendChild(document.createTextNode('⚡ ' + (p === null ? 'chưa rõ công suất' : p + ' kW')));
    marker.bindPopup(box);
    return marker;
}
"""


def draw_map(grid, tolls, center, route=None):
    m = folium.Map(location=center, zoom_start=10, tiles=None)
    # Nền CartoDB giờ cần API key nên đổi sang OpenStreetMap. Máy chủ OSM chỉ trả ảnh khi có Referer.
    folium.TileLayer('OpenStreetMap', control=False, referrerPolicy='strict-origin-when-cross-origin').add_to(m)
    plugins.LocateControl(auto_start=False).add_to(m)

    if route:
        # Đã có lộ trình thì chỉ hiện trạm trong các khối dọc đường
        lat, lon = zip(*route['line'][::max(1, len(route['line']) // 2000)])
        shown = [grid.stations[i] for i in grid.near(lat, lon, 5)]
    else:
        shown = grid.stations
    rows = [[s['lat'], s['lon'], s['name'].replace('<', '‹'), s.get('power_kw')] for s in shown]
    FastMarkerCluster(rows, callback=STATION_CALLBACK, name='Trạm sạc', disableClusteringAtZoom=14).add_to(m)

    fg_t = folium.FeatureGroup(name='Trạm Thu Phí', show=False).add_to(m)
    for t in tolls:
        folium.CircleMarker([t['lat'], t['lon']], radius=6, color='purple', fill=True, fill_color='purple',
                            fill_opacity=0.9, tooltip=html.escape(t['name'])).add_to(fg_t)

    if route:
        fg_route = folium.FeatureGroup(name='Lộ trình', show=True).add_to(m)
        line = [list(p) for p in route['line']]
        if route['real_road']:
            plugins.AntPath(line, color="#2979FF", weight=5, opacity=0.8, delay=800).add_to(fg_route)
        else:
            folium.PolyLine(line, color="#2979FF", weight=4, opacity=0.8, dash_array="8 10",
                            tooltip="Tuyến ước tính").add_to(fg_route)
        m.fit_bounds([[min(p[0] for p in line), min(p[1] for p in line)],
                      [max(p[0] for p in line), max(p[1] for p in line)]])

        for s in route['steps']:
            at = [s['lat'], s['lon']]
            if s['kind'] == 'start':
                folium.Marker(at, icon=folium.Icon(color='green', icon='play', prefix='fa'), tooltip="🚩 Xuất phát").add_to(fg_route)
            elif s['kind'] == 'end':
                folium.Marker(at, icon=folium.Icon(color='red', icon='flag', prefix='fa'), tooltip="🏁 Đích đến").add_to(fg_route)
            elif s['kind'] == 'waypoint':
                folium.Marker(at, icon=folium.Icon(color='orange', icon='map-pin', prefix='fa'), tooltip=f"📌 Điểm dừng {s['n']}").add_to(fg_route)
            else:
                name = html.escape(s['station']['name'])
                popup = f"""<div style="font-family: Arial; width: 220px;"><h4 style="color: #2962FF; margin:0;">⚡ {name}</h4><div style="font-size:12px; color:grey">Công suất: {power_text(s['station'])}</div><hr style="margin:5px 0"><b>🔋 Pin:</b> {s['arrive']:.1f}% → <b style="color:green">{s['charge_to']:.1f}%</b><br><b>🔌 Nạp:</b> {s['kwh']:.1f} kWh<br><b>⏱ Thời gian:</b> {int(s['charge_min'])} phút<br><b>💰 Chi phí:</b> <span style="color:red; font-weight:bold">{int(s['cost']):,} đ</span></div>"""
                folium.Marker(at, icon=folium.Icon(color='blue', icon='bolt', prefix='fa'), popup=folium.Popup(popup, max_width=300), tooltip=f"⚡ Sạc tại {name}").add_to(fg_route)

    folium.LayerControl().add_to(m)
    return m


def power_text(station):
    return f"{station['power_kw']:g} kW" if station.get('power_kw') else "chưa rõ công suất"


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
    
    grid = load_grid()
    stations = grid.stations
    tolls = load_tolls_smart(folder=APP_DIR, enabled=True)
    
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
    search_from = st.sidebar.slider(
        "🔍 Bắt đầu tìm trạm khi pin còn (%)", 20, 70, 40, step=5,
        help="Xe chạy tới khi pin xuống mức này mới tìm trạm trong khối quanh đó, cho tới ngưỡng an toàn.")
    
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
            m_default = draw_map(grid, tolls, initial_center)
            st.session_state['map_html'] = m_default.get_root().render()
            st.session_state['last_start'] = start_sel
            st.session_state.pop('route', None)
    
    if submit:
        if start_sel == end_sel:
            st.error("❌ Điểm đi và đến trùng nhau!")
            st.stop()
        
        wp_coords = [LOCATIONS[x] for x in wps]
        
        target_charge = 100 if opt_code == 'MIN_CHARGES' else (80 if health else 90)
        
        if bat < safe:
            st.warning(f"⚠️ Pin ({bat}%) < ngưỡng an toàn ({safe}%)!", icon="🚨")
        
        prefs = {
            'bat': bat, 'safe': safe, 'target': target_charge, 'opt': opt_code, 'search_from': search_from,
            'avoid_toll': avoid_toll, 'avoid_highway': avoid_highway, 'health': health and not is_min_charge
        }
        
        with st.spinner("🔍 Đang tìm lộ trình..."):
            start_time = time.time()
            route = find_route(
                grid, tolls, LOCATIONS[start_sel], LOCATIONS[end_sel], wp_coords, veh, prefs,
                road=make_osrm_road(fetch_osrm, OSRM_BASE, avoid_highway, avoid_toll),
                elevation=make_elevation(fetch_elevation))
            elapsed = time.time() - start_time
        
        st.session_state.route = route
        if route:
            route.update(start_name=start_sel, end_name=end_sel, waypoints=wps, safe=safe, elapsed=elapsed)
            st.session_state['map_html'] = draw_map(grid, tolls, LOCATIONS[start_sel], route).get_root().render()
        else:
            st.error("❌ Không tìm được lộ trình: dọc đường không đủ trạm sạc với mức pin này. "
                     "Bạn thử tăng pin ban đầu, giảm ngưỡng an toàn hoặc đổi xe.")
    
    route = st.session_state.get('route')
    if route:
        st.success(f"✅ Đã tìm thấy lộ trình trong {route['elapsed']:.1f} giây!")
        if route['emergency']:
            st.warning("🚨 Không có cách nào giữ pin trên ngưỡng an toàn suốt chuyến. "
                       "Lộ trình này có đoạn pin xuống thấp hơn, chỉ nên dùng khi cần gấp.")
        if not route['real_road']:
            st.warning("🗺️ Chưa kết nối được máy chủ bản đồ nên tuyến và số km chỉ là ước tính (nét đứt).")
        for name in route['not_avoided']:
            st.warning({"toll": "🚧 Máy chủ bản đồ không hỗ trợ tránh trạm thu phí, tuyến này vẫn có thể đi qua.",
                        "motorway": "🛣️ Máy chủ bản đồ không hỗ trợ tránh cao tốc, tuyến này vẫn có thể đi qua."}[name])
    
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
        if route:
            st.subheader(f"🗺️ Lộ trình: **{route['start_name']}** → **{route['end_name']}**")
        else: 
            st.subheader("🗺️ Bản đồ Trạm sạc EV Việt Nam")
        
        if hasattr(st, 'iframe'):
            st.iframe(st.session_state['map_html'], height=750)
        else:   # Streamlit bản cũ
            components.html(st.session_state['map_html'], height=750, scrolling=True)
    
    with col_list:
        st.subheader("📋 Chi tiết lộ trình")
        
        if route:
            total_time = route['drive_min'] + route['charge_min']
            
            st.info(f"""
            **📊 TỔNG KẾT:**
            
            📏 **Quãng đường:** {route['km']:.1f} km
            
            ⏱️ **Thời gian:**
            - Di chuyển: {int(route['drive_min'])} phút ({int(route['drive_min']//60)}h{int(route['drive_min']%60)}p)
            - Sạc pin: {int(route['charge_min'])} phút ({int(route['charge_min']//60)}h{int(route['charge_min']%60)}p)
            - **Tổng:** {int(total_time)} phút ({int(total_time//60)}h{int(total_time%60)}p)
            
            ⚡ **Sạc điện:**
            - Số lần: {route['charges']}
            - Chi phí: **{int(route['charge_cost']):,} đ**
            
            🚧 **Thu phí:**
            - Số trạm: {len(route['tolls'])}
            - Chi phí: **{int(route['toll_cost']):,} đ**
            
            💵 **TỔNG CHI PHÍ: {int(route['charge_cost'] + route['toll_cost']):,} đ**
            """)
            
            st.markdown("---")
            
            scroll_content = '<div class="scrollable-container">'
            
            passed_km, tolls_left = 0.0, list(route['tolls'])
            for s in route['steps']:
                passed_km += s['drive_km']
                while tolls_left and tolls_left[0]['km'] <= passed_km:
                    t = tolls_left.pop(0)
                    scroll_content += f'<div style="background:#fff3cd; padding:8px; border-radius:5px; margin:5px 0; border-left:3px solid #ffc107;">🚧 <b>{html.escape(t["name"])}</b><br>💸 Phí: <b style="color:#D50000">{int(t["price"]):,} đ</b></div>'
                
                leg = f"🛣️ Chặng này: {s['drive_km']:.0f} km, {int(s['drive_min'])} phút<br>"
                if s['kind'] == 'start':
                    scroll_content += f"""<div class="route-card card-start"><b>🚩 Xuất phát: {route['start_name']}</b><br><span class="small-text">🔋 Pin: {s['arrive']:.0f}%</span></div>"""
                
                elif s['kind'] == 'charge':
                    station = s['station']
                    scroll_content += f"""<div class="route-card card-charge"><div style="display:flex; justify-content:space-between;"><b>⚡ {html.escape(station['name'])}</b><span style="color:#F57F17; font-weight:bold">{power_text(station)}</span></div><div class="small-text">{html.escape(station.get('address', ''))}</div><hr style="margin:5px 0;"><div class="route-info">{leg}🔋 Sạc: {s['arrive']:.1f}% ➜ <span class="route-highlight">{s['charge_to']:.0f}%</span><br>🔌 Nạp: {s['kwh']:.1f} kWh | ⏱ {int(s['charge_min'])} phút<br>💰 <span class="route-cost">{int(s['cost']):,} đ</span></div></div>"""
                
                elif s['kind'] == 'waypoint':
                    scroll_content += f"""<div class="route-card"><b>📌 Điểm dừng: {route['waypoints'][s['n'] - 1]}</b><br><span class="route-info">{leg}🔋 Pin còn: <b>{s['arrive']:.1f}%</b></span></div>"""
                
                else:
                    scroll_content += f"""<div class="route-card card-end"><b>🏁 Đích đến: {route['end_name']}</b><br><span class="route-info">{leg}🔋 Pin còn: <b style="color:{'green' if s['arrive'] >= route['safe'] else 'red'}">{s['arrive']:.1f}%</b></span></div>"""
            
            scroll_content += '</div>'
            st.markdown(scroll_content, unsafe_allow_html=True)
        
        else:
            st.info("👈 **Hướng dẫn:**\n\n1. Chọn xe và lộ trình\n2. Điều chỉnh pin & tùy chọn\n3. Bấm **Tìm lộ trình**")
            
            st.markdown("---")
            st.markdown("### 📊 Thống kê")
            
            count = {'AC': 0, 'DC': 0, 'DC_SUPER': 0, 'UNKNOWN': 0}
            for s in stations:
                count[classify_charger(s.get('power_kw'))[0]] += 1
            
            st.write(f"🟣 **Sạc chậm:** {count['AC']} trạm")
            st.write(f"🟠 **Sạc nhanh:** {count['DC']} trạm")
            st.write(f"🟢 **Siêu nhanh:** {count['DC_SUPER']} trạm")
            st.write(f"⚪ **Chưa rõ công suất:** {count['UNKNOWN']} trạm")


if __name__ == '__main__':
    main()
