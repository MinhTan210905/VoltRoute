"""Gọi các máy chủ bên ngoài."""
import time
from urllib.parse import urlsplit

import requests

# Máy chủ của OpenStreetMap yêu cầu mỗi ứng dụng tự xưng tên
HEADERS = {"User-Agent": "VoltRoute/1.0 (+https://volt-route-omega.vercel.app)"}

# Máy chủ dùng chung của cộng đồng, chỉ nên gửi mỗi giây một yêu cầu
GAP = {"valhalla1.openstreetmap.de": 1.0}
last_call = {}


def get_json(url, params):
    host = urlsplit(url).netloc
    if host in GAP:
        time.sleep(max(0.0, last_call.get(host, 0.0) + GAP[host] - time.monotonic()))
        last_call[host] = time.monotonic()
    # Lỗi 4xx vẫn có JSON mô tả lý do, nên chỉ coi lỗi máy chủ và quá tải là mất kết nối
    r = requests.get(url, params=params, headers=HEADERS, timeout=15)
    if r.status_code >= 500 or r.status_code in (403, 429):
        r.raise_for_status()
    return r.json()


def or_none(call):
    """Bọc hàm gọi mạng: mất kết nối thì trả None thay vì báo lỗi."""
    def safe_call(*args):
        try:
            return call(*args)
        except (requests.RequestException, ValueError):
            return None
    return safe_call
