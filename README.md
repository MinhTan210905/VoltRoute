# 🚗⚡ EV Path Planner - Hệ thống Tìm Đường Tối Ưu Cho Xe Ô tô Điện (VinFast)

Ứng dụng tìm kiếm lộ trình thông minh cho xe ô tô điện tại Việt Nam sử dụng thuật toán **A* (A-Star)** kết hợp với trạm sạc xe điện, trạm thu phí đường bộ và dữ liệu độ cao địa hình.

---

## 🌟 Tính Năng Nổi Bật

- 🧮 **Thuật toán A* Tối Ưu**: Tìm đường đi ngắn nhất hoặc tối ưu dựa trên 4 chế độ:
  - **TIME**: Tối ưu thời gian di chuyển (Phút).
  - **DIST**: Tối ưu khoảng cách di chuyển (Km).
  - **COST**: Tối ưu chi phí (Tiền sạc + Tiền BOT).
  - **MIN_CHARGES**: Tối thiểu hóa số lần phải dừng lại sạc pin.
- ⚡ **Quản Lý Trạm Sạc Thông Minh**: Bản đồ trạm sạc khắp cả nước với công suất sạc cụ thể (AC, DC, DC Super) và tự động tính toán thời gian sạc pin cần thiết dựa trên mức pin mục tiêu.
- 🚧 **Tránh Trạm Thu Phí & Cao Tốc**: Cho phép tùy chọn tránh trạm thu phí (BOT) và tránh đường cao tốc.
- 🎯 **Thêm Điểm Dừng (Waypoints)**: Linh hoạt thêm các địa điểm mong muốn dọc theo tuyến đường.
- 🗺️ **Bản Đồ Trực Quan & Sống Động**: Giao diện bản đồ Folium tích hợp OSRM API để hiển thị đường đi chính xác từng mét.

---

## 🛠️ Công Nghệ Sử Dụng

- **Python** (Phiên bản 3.8+)
- **Streamlit**: Xây dựng giao diện web mượt mà, phản hồi nhanh.
- **Folium**: Hiển thị bản đồ tương tác và lộ trình di chuyển.
- **Scipy & NumPy**: Xử lý không gian tọa độ (KDTree) để tìm trạm sạc gần nhất nhanh chóng.
- **Pandas**: Quản lý và xử lý dữ liệu trạm sạc/thu phí từ file Excel và Parquet.
- **OSRM API**: Tìm đường trên mạng lưới giao thông thực tế.

---

## 🚀 Hướng Dẫn Cài Đặt & Chạy Ứng Dụng

### 1️⃣ Clone mã nguồn dự án:
```powershell
git clone https://github.com/MinhTan210905/DeTaiXeDien.git
cd DeTaiXeDien
```

### 2️⃣ Cài đặt các thư viện Python:
```powershell
pip install streamlit folium pandas numpy openpyxl scipy requests
```

### 3️⃣ Khởi chạy ứng dụng:
```powershell
streamlit run main.py
```

Ứng dụng sẽ được mở tại: **[http://localhost:8501](http://localhost:8501)**

---

## 📊 Cấu Trúc Thư Mục Dự Án

```text
DeTaiXeDien/
├── main.py              # File chạy chính của ứng dụng Streamlit
├── CaoToc.json          # Dữ liệu đường cao tốc
├── Tram_Sac_EV.xlsx     # Dữ liệu trạm sạc xe điện
├── Tram_Thu_Phi.xlsx    # Dữ liệu trạm thu phí
├── Trạm sạc.json        # Dữ liệu bổ sung các trạm sạc
├── cache_ev/            # Thư mục lưu dữ liệu cache để tăng tốc ứng dụng
└── README.md            # Tài liệu hướng dẫn dự án
```

---

## 🧑‍💻 Tác giả

Phát triển bởi **[MinhTan210905](https://github.com/MinhTan210905)**.  
Đồ án thuộc học phần Trí Tuệ Nhân Tạo (TTNT) tại HCMUE.
