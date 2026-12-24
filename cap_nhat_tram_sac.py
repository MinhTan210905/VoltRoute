"""Làm mới file "Trạm sạc.json" từ dữ liệu công khai của trang tìm trạm sạc VinFast.

Nguồn vị trí và trạng thái: https://github.com/lahoanglong/chang-public (chụp mỗi giờ từ trang VinFast).
Nguồn công suất: "Trạm sạc.json" đang có và Tram_Sac_EV.xlsx (app Trạm Sạc EV, 11/2025),
ghép theo tọa độ vì hai bên dùng mã trạm khác nhau.

Cách chạy:
    git clone --depth 1 https://github.com/lahoanglong/chang-public ../chang-public
    python cap_nhat_tram_sac.py ../chang-public/data
"""
import csv
import json
import os
import re
import sys
import unicodedata
from collections import Counter

import numpy as np
import pandas as pd

from routing import haversine_km

HERE = os.path.dirname(os.path.abspath(__file__))
STATIONS_JSON = os.path.join(HERE, "Trạm sạc.json")
STATIONS_XLSX = os.path.join(HERE, "Tram_Sac_EV.xlsx")
SUSPECT_CSV = os.path.join(HERE, "tram_nghi_sai_vi_tri.csv")

SAME_PLACE_KM = 0.05     # hai trạm cách nhau dưới 50 m thì coi là một chỗ
FAR_FROM_PROVINCE_KM = 30  # tọa độ cách tỉnh ghi trong địa chỉ quá mức này thì nghi sai

STATUS = {"A": "hoat_dong", "B": "hoat_dong", "I": "bao_tri", "U": "chua_mo", "O": "ngung", "-": "ngung"}

# Tên tỉnh sau sáp nhập 7/2025 : các tên cũ. Địa chỉ trong nguồn trộn cả hai kiểu.
PROVINCES = {
    "Hà Nội": [], "Hải Phòng": ["Hải Dương"], "Đà Nẵng": ["Quảng Nam"], "Huế": [],
    "Hồ Chí Minh": ["Bình Dương", "Bà Rịa", "HCM", "TPHCM"], "Cần Thơ": ["Sóc Trăng", "Hậu Giang"],
    "Tuyên Quang": ["Hà Giang"], "Lào Cai": ["Yên Bái"], "Thái Nguyên": ["Bắc Kạn"],
    "Phú Thọ": ["Vĩnh Phúc", "Hòa Bình", "Hoà Bình"], "Bắc Ninh": ["Bắc Giang"], "Hưng Yên": ["Thái Bình"],
    "Ninh Bình": ["Hà Nam", "Nam Định"], "Quảng Trị": ["Quảng Bình"], "Quảng Ngãi": ["Kon Tum"],
    "Gia Lai": ["Bình Định"], "Khánh Hòa": ["Ninh Thuận", "Khánh Hoà"],
    "Lâm Đồng": ["Đắk Nông", "Đắc Nông", "Bình Thuận"], "Đắk Lắk": ["Phú Yên", "Đắc Lắc", "Dak Lak"],
    "Đồng Nai": ["Bình Phước"], "Tây Ninh": ["Long An"], "Đồng Tháp": ["Tiền Giang"],
    "Vĩnh Long": ["Bến Tre", "Trà Vinh"], "An Giang": ["Kiên Giang"], "Cà Mau": ["Bạc Liêu"],
    "Cao Bằng": [], "Lạng Sơn": [], "Quảng Ninh": [], "Lai Châu": [], "Điện Biên": [], "Sơn La": [],
    "Thanh Hóa": ["Thanh Hoá"], "Nghệ An": [], "Hà Tĩnh": [],
}


def plain(text):
    """Bỏ dấu, viết thường, chỉ giữ chữ và số."""
    text = unicodedata.normalize("NFD", str(text).lower().replace("đ", "d"))
    text = "".join(c for c in text if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


PROVINCE_OF = {plain(alias): new for new, old in PROVINCES.items() for alias in [new] + old}
_names = "|".join(sorted(PROVINCE_OF, key=len, reverse=True))
# Chỉ tin tên tỉnh khi có chữ "tỉnh/TP" đứng trước, hoặc khi nó là phần cuối cùng sau dấu phẩy.
# Nhờ vậy "đường Điện Biên Phủ" hay "Bãi xe Hòa Bình" không bị hiểu nhầm thành tỉnh.
PROVINCE_RE = re.compile(rf"\b(?:tinh|tp|thanh pho|thanh pho trung uong) ({_names})\b")


def provinces_in(*texts):
    found = set()
    for text in texts:
        found.update(PROVINCE_OF[m] for m in PROVINCE_RE.findall(plain(text)))
        parts = re.split(r"[,;–-]", str(text))
        if len(parts) > 1 and plain(parts[-1]) in PROVINCE_OF:
            found.add(PROVINCE_OF[plain(parts[-1])])
    return found


def unit_xyz(lat, lon):
    la, lo = np.radians(lat), np.radians(lon)
    return np.c_[np.cos(la) * np.cos(lo), np.cos(la) * np.sin(lo), np.sin(la)]


def nearest(lat, lon, lat2, lon2, k=1):
    """k điểm gần nhất trong (lat2, lon2) cho mỗi điểm (lat, lon): trả (km, chỉ số)."""
    a, b = unit_xyz(lat, lon), unit_xyz(lat2, lon2)
    km, idx = [], []
    for i in range(0, len(a), 1000):
        dot = a[i:i + 1000] @ b.T
        top = np.argpartition(-dot, k - 1, axis=1)[:, :k] if k < len(b) else np.tile(np.arange(len(b)), (len(dot), 1))
        d = np.take_along_axis(dot, top, 1)
        order = np.argsort(-d, axis=1)
        idx.append(np.take_along_axis(top, order, 1))
        km.append(6371.0 * np.arccos(np.clip(np.take_along_axis(d, order, 1), -1, 1)))
    return np.concatenate(km), np.concatenate(idx)


def power_from_xlsx(path):
    """Công suất lớn nhất của mỗi trạm trong file Excel xuất từ app Trạm Sạc EV."""
    out = []
    for df in pd.read_excel(path, sheet_name=None, dtype=str).values():
        cur = None
        for row in df.itertuples(index=False):
            m = re.search(r"POINT\s*\(([\d.\-]+)\s+([\d.\-]+)\)", str(row[0]))
            if m:
                cur = [float(m[2]), float(m[1]), None]
                out.append(cur)
            elif cur:
                text = " ".join(str(x) for x in row if pd.notna(x))
                kws = [float(x.replace(",", ".")) for x in re.findall(r"(\d{1,4}(?:[.,]\d+)?)\s*kW", text, re.I)]
                if kws:
                    cur[2] = max(kws + [cur[2] or 0])
    return [r for r in out if r[2]]


def find_suspects(rows):
    """Trạm có tọa độ nằm xa hẳn tỉnh ghi trong tên hoặc địa chỉ của chính nó."""
    lat = np.array([r["lat"] for r in rows])
    lon = np.array([r["lon"] for r in rows])
    said = [provinces_in(r["address"], r["name"]) for r in rows]
    _, idx = nearest(lat, lon, lat, lon, k=26)
    # Tỉnh thật của một điểm = tỉnh mà đa số trạm xung quanh ghi trong địa chỉ
    around = []
    for i, row in enumerate(idx):
        votes = Counter(p for j in row if j != i and len(said[j]) == 1 for p in said[j])
        around.append({p for p, n in votes.items() if n >= 3})
    suspects = {}
    for i, r in enumerate(rows):
        if not (8 < r["lat"] < 23.5 and 102 < r["lon"] < 110):
            suspects[i] = "tọa độ nằm ngoài Việt Nam"
        elif said[i] and around[i] and not (said[i] & around[i]):
            same = [j for j in range(len(rows)) if j != i and said[j] & said[i] and said[j] & around[j]]
            if same:
                km = np.sort(haversine_km(r["lat"], r["lon"], lat[same], lon[same]))[min(2, len(same) - 1)]
                if km > FAR_FROM_PROVINCE_KM:
                    suspects[i] = f"địa chỉ ghi {'/'.join(sorted(said[i]))}, tọa độ cách đó khoảng {km:.0f} km"
    return suspects


def build(data_dir):
    def read(name):
        with open(os.path.join(data_dir, name), encoding="utf-8") as f:
            return json.load(f)

    index, stations, latest, stats = read("index.json"), read("stations.json"), read("latest.json"), read("stats.json")["s"]
    rows = []
    for i, sid in enumerate(index):
        if sid not in stations:
            continue
        name, addr, lat, lon, _, access = stations[sid]
        code = latest["s"][i] if i < len(latest["s"]) else "-"
        rows.append({
            "id": sid, "name": " ".join(name.split()), "address": " ".join(addr.split()),
            "lat": lat, "lon": lon, "type": None, "power_kw": None,
            "status": STATUS.get(code, "ngung"), "uptime": stats.get(sid, [None])[0], "public": access == "Public",
        })

    with open(STATIONS_JSON, encoding="utf-8") as f:
        old = json.load(f)
    known = [(s["lat"], s["lon"], s["power_kw"]) for s in old if s.get("power_kw")] + power_from_xlsx(STATIONS_XLSX)
    klat, klon, kpow = (np.array(c, float) for c in zip(*known))
    km, idx = nearest(np.array([r["lat"] for r in rows]), np.array([r["lon"] for r in rows]), klat, klon, k=4)
    for r, d, j in zip(rows, km, idx):
        kws = kpow[j[d < SAME_PLACE_KM]]
        if len(kws):
            r["power_kw"] = float(kws.max())
            r["type"] = "DC" if r["power_kw"] > 22 else "AC"

    suspects = find_suspects(rows)
    for i, why in suspects.items():
        rows[i]["status"] = "nghi_sai_vi_tri"
        rows[i]["note"] = why
    return rows, latest.get("lm", "")


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    rows, taken_at = build(sys.argv[1])
    with open(STATIONS_JSON, "w", encoding="utf-8") as f:
        f.write("[\n" + ",\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n]\n")
    with open(SUSPECT_CSV, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "name", "address", "lat", "lon", "ly_do"])
        w.writerows([r["id"], r["name"], r["address"], r["lat"], r["lon"], r["note"]] for r in rows if "note" in r)
    print("Bản chụp:", taken_at)
    print("Tổng:", len(rows), dict(Counter(r["status"] for r in rows)))
    print("Có công suất:", sum(r["power_kw"] is not None for r in rows))


if __name__ == "__main__":
    main()
