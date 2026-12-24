import glob
import os
import re
import time

import pandas as pd
import requests
import streamlit as st

from routing import StationGrid, find_route, load_stations, make_elevation, make_osrm_road
from view import overview_data, render, route_data

# ==============================================================================
# CONSTANTS & CONFIG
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

MODES = {
    "Thời gian nhanh nhất": "TIME",
    "Chi phí thấp nhất": "COST",
    "Quãng đường ngắn nhất": "DIST",
    "Ít lần sạc nhất": "MIN_CHARGES",
}

# ==============================================================================
# LOAD DATA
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
# GỌI MÁY CHỦ BẢN ĐỒ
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
# GIAO DIỆN
# ==============================================================================
PAGE_CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Be+Vietnam+Pro:wght@400;500;600;700&display=swap');
.stApp, .stApp p, .stApp label, .stApp button, .stApp input {
    font-family: "Be Vietnam Pro", "Segoe UI", system-ui, sans-serif;
}
[data-testid="stHeader"] {background: transparent;}
[data-testid="stMainBlockContainer"], .block-container {max-width: 100%; padding: 1rem 1rem 0;}
[data-testid="stMain"] iframe {height: calc(100vh - 2.2rem) !important; min-height: 600px;}
[data-testid="stSidebar"] {border-right: 1px solid #dce3e0;}
[data-testid="stSidebarUserContent"] {padding-top: 0; padding-bottom: 1.5rem;}
.brand {display: flex; align-items: center; gap: 12px; margin-bottom: 4px;}
.brand b {display: block; font-size: 22px; font-weight: 700; letter-spacing: -0.01em; line-height: 1.2;}
.brand span {font-size: 13px; color: #586762;}
.course {font-size: 12px; line-height: 1.6; color: #586762; margin-top: 12px;}
@media (max-width: 860px) {[data-testid="stMain"] iframe {height: 1500px !important;}}
</style>
"""

BRAND = """
<div class="brand">
  <svg width="32" height="41" viewBox="0 0 28 36" aria-hidden="true">
    <path d="M3 34V13a11 11 0 0 1 22 0v21z" fill="#fff"/>
    <path d="M3 16v-3a11 11 0 0 1 22 0v3z" fill="#c4262e"/>
    <path d="M3 34V13a11 11 0 0 1 22 0v21z" fill="none" stroke="#1b2623" stroke-width="1.5" stroke-linejoin="round"/>
    <path d="M15.4 18.5 10.6 26h3.2l-1.2 5.2 4.9-7.4h-3.3z" fill="#0b6b4c"/>
  </svg>
  <div><b>VoltRoute</b><span>Tìm đường cho xe điện VinFast</span></div>
</div>
"""

COURSE = """
<p class="course">Đồ án môn Trí tuệ nhân tạo, HCMUE<br>GV hướng dẫn: ThS. Võ Hoàng Quân</p>
"""


def ask_trip():
    """Biểu mẫu ở cột bên trái. Trả về lựa chọn của người dùng và nút đã được bấm hay chưa."""
    side = st.sidebar
    side.markdown(BRAND, unsafe_allow_html=True)
    places = list(LOCATIONS)

    trip = {}
    trip['start'] = side.selectbox("Điểm đi", places, index=0)
    trip['end'] = side.selectbox("Điểm đến", places, index=1)
    trip['waypoints'] = side.multiselect("Ghé qua", places, default=[], placeholder="Không bắt buộc")
    trip['car'] = side.selectbox("Xe", list(VEHICLE_DB))
    trip['bat'] = side.slider("Pin lúc xuất phát", 10, 100, 80, step=5, format="%d%%")
    mode = side.selectbox("Ưu tiên", list(MODES))
    trip['opt'] = MODES[mode]
    trip['avoid_toll'] = side.checkbox("Tránh trạm thu phí")
    trip['avoid_highway'] = side.checkbox("Tránh cao tốc")

    with side.expander("Tùy chỉnh pin và sạc"):
        trip['search_from'] = st.slider(
            "Tìm trạm khi pin còn", 20, 70, 40, step=5, format="%d%%",
            help="Xe chạy tới khi pin xuống mức này mới tìm trạm trong đoạn đường phía trước.")
        trip['safe'] = st.slider("Không để pin dưới", 5, 50, 20, step=5, format="%d%%")
        few = trip['opt'] == 'MIN_CHARGES'
        gentle = st.checkbox("Bảo vệ pin khi sạc", value=True, disabled=few,
                             help="Sạc tới 80% và giảm công suất sạc nhanh. Bỏ chọn thì sạc tới 90%.")
        trip['health'] = gentle and not few
        if few:
            st.caption("Chế độ ít lần sạc nhất luôn sạc đầy 100%.")
    trip['target'] = 100 if few else (80 if gentle else 90)

    submit = side.button("Tìm đường", type="primary", use_container_width=True)
    side.markdown(COURSE, unsafe_allow_html=True)
    return trip, submit


def route_notes(route, trip):
    """Những điều người lái cần biết về lộ trình này."""
    notes = []
    if trip['bat'] < trip['safe']:
        notes.append(f"Pin lúc xuất phát ({trip['bat']}%) đã thấp hơn mức an toàn {trip['safe']}%, nên sạc ngay ở trạm đầu tiên.")
    if route['emergency']:
        notes.append("Không giữ được pin trên mức an toàn suốt chuyến. Có đoạn pin xuống thấp hơn, chỉ nên đi khi cần gấp.")
    if not route['real_road']:
        notes.append("Chưa kết nối được máy chủ bản đồ, nên tuyến và số km chỉ là ước tính.")
    if "toll" in route['not_avoided']:
        notes.append("Máy chủ bản đồ không hỗ trợ tránh trạm thu phí, tuyến này vẫn có thể đi qua.")
    if "motorway" in route['not_avoided']:
        notes.append("Máy chủ bản đồ không hỗ trợ tránh cao tốc, tuyến này vẫn có thể đi qua.")
    return notes


def search(grid, tolls, trip):
    started = time.time()
    route = find_route(
        grid, tolls, LOCATIONS[trip['start']], LOCATIONS[trip['end']], [LOCATIONS[x] for x in trip['waypoints']],
        VEHICLE_DB[trip['car']], trip,
        road=make_osrm_road(fetch_osrm, OSRM_BASE, trip['avoid_highway'], trip['avoid_toll']),
        elevation=make_elevation(fetch_elevation))
    if route:
        route.update(start_name=trip['start'], end_name=trip['end'], waypoints=trip['waypoints'], car=trip['car'],
                     safe=trip['safe'], search_from=trip['search_from'], elapsed=time.time() - started)
        route['notes'] = route_notes(route, trip)
    return route


def show_page(page):
    if hasattr(st, 'iframe'):
        st.iframe(page, height=820)
    else:   # Streamlit bản cũ
        import streamlit.components.v1 as components
        components.html(page, height=820)


def main():
    st.set_page_config(page_title="VoltRoute", page_icon="⚡", layout="wide")
    st.markdown(PAGE_CSS, unsafe_allow_html=True)

    grid = load_grid()
    tolls = load_tolls_smart(folder=APP_DIR, enabled=True)
    trip, submit = ask_trip()

    if submit:
        if trip['start'] == trip['end']:
            st.error("Điểm đi và điểm đến đang trùng nhau. Bạn đổi một trong hai rồi tìm lại.")
        else:
            with st.spinner("Đang tìm đường..."):
                route = search(grid, tolls, trip)
            if route:
                st.session_state['page'] = render(route_data(grid, route))
            else:
                st.error("Dọc đường không đủ trạm sạc với mức pin này. "
                         "Bạn thử tăng pin lúc xuất phát, giảm mức pin an toàn hoặc đổi xe.")

    if 'page' not in st.session_state:
        st.session_state['page'] = render(overview_data(grid))
    show_page(st.session_state['page'])


if __name__ == '__main__':
    main()
