import inspect

import streamlit as st

from net import get_json, or_none
from places import PlacesDown, find_places
from planner import (LOCATIONS, MODES, NO_ROUTE, SAME_PLACE, VEHICLE_DB, charge_target, load_grid, load_tolls, post_elevation,
                     same_place, search)
from view import overview_data, render, route_data


# ==============================================================================
# DỮ LIỆU: đọc và gọi mạng một lần, các lượt sau dùng lại
# ==============================================================================
@st.cache_resource
def load_data():
    return load_grid(), load_tolls()


# Lỗi mạng sẽ ném ngoại lệ nên không bị lưu lại
cached_json = st.cache_data(ttl=86400, max_entries=200, show_spinner=False)(get_json)
cached_elevation = st.cache_data(ttl=86400, max_entries=200, show_spinner=False)(post_elevation)


class UnknownPlace(Exception):
    """Địa chỉ người dùng nhập không tìm ra, kèm câu báo cho họ."""


def locate(text):
    """Tên có sẵn hoặc địa chỉ tự nhập -> (tên, (vĩ độ, kinh độ))."""
    if text in LOCATIONS:
        return text, LOCATIONS[text]
    try:
        found = find_places(text or "", or_none(cached_json), final=True)
    except PlacesDown:
        raise UnknownPlace("Chưa kết nối được máy chủ địa chỉ. Bạn thử lại sau ít phút hoặc chọn nơi có sẵn trong danh sách.")
    if not found:
        raise UnknownPlace(f"Không tìm thấy \"{text}\". Bạn thêm tên quận, tỉnh hoặc dán tọa độ chép từ Google Maps.")
    best = found[0]
    return ", ".join(filter(None, (best['name'], best['detail']))), (best['lat'], best['lon'])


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
    # Streamlit từ bản 1.45 cho gõ thêm lựa chọn mới, bản cũ hơn chỉ chọn được trong danh sách
    free = {'accept_new_options': True} if 'accept_new_options' in inspect.signature(st.selectbox).parameters else {}
    trip['start'] = side.selectbox("Điểm đi", places, index=0, help="Chọn trong danh sách hoặc gõ địa chỉ bất kỳ." if free else None, **free)
    trip['end'] = side.selectbox("Điểm đến", places, index=1, **free)
    trip['waypoints'] = side.multiselect("Ghé qua", places, default=[], placeholder="Không bắt buộc", **free)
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
    trip['target'] = charge_target(trip['opt'], gentle)

    submit = side.button("Tìm đường", type="primary", use_container_width=True)
    side.markdown(COURSE, unsafe_allow_html=True)
    return trip, submit


def show_page(page):
    if hasattr(st, 'iframe'):
        st.iframe(page, height=820)
    else:   # Streamlit bản cũ
        import streamlit.components.v1 as components
        components.html(page, height=820)


def main():
    st.set_page_config(page_title="VoltRoute", page_icon="⚡", layout="wide")
    st.markdown(PAGE_CSS, unsafe_allow_html=True)

    grid, tolls = load_data()
    trip, submit = ask_trip()

    if submit:
        try:
            with st.spinner("Đang tìm đường..."):
                trip.update(start=locate(trip['start']), end=locate(trip['end']), waypoints=[locate(x) for x in trip['waypoints']])
                route = None if same_place(trip) else search(grid, tolls, trip, cached_json, cached_elevation)
            if route:
                st.session_state['page'] = render(route_data(grid, route))
            else:
                st.error(SAME_PLACE if same_place(trip) else NO_ROUTE)
        except UnknownPlace as e:
            st.error(str(e))

    if 'page' not in st.session_state:
        st.session_state['page'] = render(overview_data(grid))
    show_page(st.session_state['page'])


if __name__ == '__main__':
    main()
