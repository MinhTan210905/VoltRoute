# 🚗⚡ VoltRoute - Hệ thống Tìm Đường Tối Ưu Cho Xe Ô tô Điện (VinFast)

Ứng dụng tìm kiếm lộ trình thông minh cho xe ô tô điện tại Việt Nam sử dụng thuật toán **A* (A-Star)** kết hợp với trạm sạc xe điện, trạm thu phí đường bộ và dữ liệu độ cao địa hình.

---

## 🌟 Tính Năng Nổi Bật

- 🧱 **Tìm trạm theo khối**: Xe chạy dọc tuyến tới khi pin còn khoảng 40% (chỉnh được) mới tìm trạm trong đoạn đường từ đó đến ngưỡng an toàn, không dò từng trạm trên cả nước.
- 🧮 **Thuật toán A\***: Chọn trạm qua các khối theo 4 chế độ:
  - **TIME**: Tối ưu thời gian di chuyển (Phút).
  - **DIST**: Tối ưu khoảng cách di chuyển (Km).
  - **COST**: Tối ưu chi phí (Tiền sạc + Tiền BOT).
  - **MIN_CHARGES**: Tối thiểu hóa số lần phải dừng lại sạc pin.
- ⚡ **Quản Lý Trạm Sạc Thông Minh**: Bản đồ trạm sạc VinFast khắp cả nước, phân loại theo công suất (AC, DC, DC Super) và tự động tính toán thời gian sạc pin cần thiết dựa trên mức pin mục tiêu.
- 🚧 **Tránh Trạm Thu Phí & Cao Tốc**: Gửi yêu cầu tránh trạm thu phí (BOT) và cao tốc tới máy chủ bản đồ. Nếu máy chủ không hỗ trợ, ứng dụng sẽ báo.
- 🔎 **Nhập Địa Chỉ Bất Kỳ**: Gõ địa chỉ và chọn trong gợi ý, hoặc dán tọa độ, liên kết đầy đủ của Google Maps. Dữ liệu địa chỉ lấy từ OpenStreetMap nên có nơi chưa có số nhà.
- 🎯 **Thêm Điểm Dừng (Waypoints)**: Linh hoạt thêm các địa điểm mong muốn dọc theo tuyến đường.
- 🗺️ **Bản Đồ và Lịch Trình**: Tuyến tô vàng ở đoạn cần tìm trạm, trạm dừng sạc là cột mốc đánh số, kèm biểu đồ pin dọc đường. Đường đi và số km lấy từ OSRM API, khi mất kết nối thì vẽ tuyến ước tính bằng nét đứt.
- 🧭 **Chỉ Đường Bằng Google Maps**: Mở cả chuyến hoặc từng điểm dừng trong Google Maps. Google Maps nhận tối đa 9 điểm giữa đường, nên chuyến dài được chia thành nhiều phần.

---

## 🛠️ Công Nghệ Sử Dụng

- **Python** (Phiên bản 3.8+)
- **Streamlit**: Giao diện khi chạy trên máy.
- **Vercel**: Chạy bản web, gồm một trang HTML và hai hàm Python (`api/route.py`, `api/place.py`).
- **MapLibre GL JS**: Bản đồ tương tác, nền [OpenFreeMap](https://openfreemap.org) (dữ liệu OpenStreetMap, không cần API key).
- **NumPy**: Chia trạm vào lưới khối và tính khoảng cách tới tuyến đường.
- **openpyxl, Pandas**: Đọc dữ liệu trạm thu phí, làm mới dữ liệu trạm sạc từ file Excel.
- **OSRM API**: Tìm đường trên mạng lưới giao thông thực tế.
- **Photon, Nominatim**: Đổi địa chỉ thành tọa độ, không cần API key. Nominatim chỉ được hỏi khi người dùng bấm Tìm đường mà Photon không có kết quả, tối đa 1 yêu cầu mỗi giây theo [quy định sử dụng](https://operations.osmfoundation.org/policies/nominatim/). Đặt biến môi trường `NOMINATIM=0` để tắt. Cả hai là máy chủ cộng đồng, chỉ hợp với lượng dùng nhỏ.

---

## 🚀 Hướng Dẫn Cài Đặt & Chạy Ứng Dụng

### 1️⃣ Clone mã nguồn dự án:
```powershell
git clone https://github.com/MinhTan210905/VoltRoute.git
cd VoltRoute
```

### 2️⃣ Cài đặt các thư viện Python:
```powershell
pip install streamlit pandas numpy openpyxl requests
```

### 3️⃣ Khởi chạy ứng dụng:
```powershell
streamlit run main.py
```

Ứng dụng sẽ được mở tại: **[http://localhost:8501](http://localhost:8501)**

### ☁️ Bản web:
Mở thẳng tại **[volt-route-omega.vercel.app](https://volt-route-omega.vercel.app)**. Muốn tự đưa lên Vercel:
vào [vercel.com/new](https://vercel.com/new), chọn repo này rồi bấm **Deploy**, giữ nguyên các mục khác. Cấu hình đã nằm trong `vercel.json`, sau đó mỗi lần đẩy lên `main` là bản web tự cập nhật.

---

## 📊 Cấu Trúc Thư Mục Dự Án

```text
VoltRoute/
├── main.py                    # Ứng dụng Streamlit
├── public/, api/              # Bản web trên Vercel
├── vercel.json, requirements.txt  # Cấu hình và thư viện của bản web
├── planner.py                 # Danh sách xe, địa điểm, đọc dữ liệu, gọi máy chủ bản đồ (dùng chung)
├── places.py, net.py          # Tìm tọa độ từ địa chỉ, gọi các máy chủ bên ngoài
├── view.py, view.html         # Bản đồ, biểu đồ pin và lịch trình
├── .streamlit/config.toml     # Màu giao diện
├── routing.py                 # Tìm lộ trình theo khối trạm sạc
├── test_routing.py, test_web.py  # Kiểm thử (python -m unittest)
├── cap_nhat_tram_sac.py       # Làm mới "Trạm sạc.json"
├── Trạm sạc.json              # Dữ liệu trạm sạc mà ứng dụng dùng
├── tram_nghi_sai_vi_tri.csv   # Trạm có tọa độ không khớp địa chỉ, đã loại khỏi lộ trình
├── Tram_Sac_EV.xlsx           # Dữ liệu gốc từ app Trạm Sạc EV (11/2025), giờ chỉ dùng để lấy công suất
├── Tram_Thu_Phi.xlsx          # Dữ liệu trạm thu phí
├── TramThuPhi.json, CaoToc.json  # Dữ liệu trạm thu phí và cao tốc từ OpenStreetMap (chưa dùng)
└── README.md
```

---

## 🧱 Cách Tìm Đường

1. Lấy một tuyến đường chính đi qua điểm đi, các điểm dừng và điểm đến. Đi xa theo hướng Bắc - Nam thì ưu tiên trục đồng bằng ven biển (quốc lộ 1, cao tốc) thay vì đường lên Tây Nguyên, miễn là không lâu hơn đường nhanh nhất quá 1,3 lần. Riêng chế độ quãng đường ngắn nhất vẫn đi đường núi. Nếu tuyến chính không đủ trạm sạc thì đổi sang tuyến đi theo chuỗi khối có trạm.
2. Tính pin tụt dần theo từng km trên tuyến. Đoạn đường mà pin còn từ mức "bắt đầu tìm trạm" (40%) xuống ngưỡng an toàn (20%) là một khối.
3. A* chọn trạm qua từng khối. Mỗi khối chỉ giữ 12 trạm tốt nhất theo chế độ đang chọn, ưu tiên trạm từ 20 kW trở lên và nằm cách tuyến dưới 5 km. Khối nào không có trạm phù hợp thì tìm lùi lại hoặc nới rộng ra.
4. Hỏi lại số km thật đi qua đúng các trạm đã chọn rồi tính lại pin. Nếu có chặng tụt dưới ngưỡng an toàn thì chừa thêm pin và chọn lại.

Bản trước cho xe đi từng bước qua 12 trạm gần nhất, nên trong thành phố dày trạm phải xét tới hàng trăm nghìn trạng thái.

Thời gian tìm đường, không tính thời gian chờ mạng (VF e34, pin 80%, ngưỡng an toàn 20%, chế độ thời gian nhanh nhất, cùng một máy, 24/12/2026):

| Lộ trình | Bản trước | Bản này | Số lần sạc (trước → nay) |
|---|---|---|---|
| Hà Nội → Hạ Long | 0,3 giây | 0,01 giây | 0 → 1 |
| TP.HCM → Cần Thơ | 1,2 giây | 0,01 giây | 1 → 1 |
| TP.HCM → Đà Lạt | 2,0 giây | 0,01 giây | 1 → 2 |
| Hà Nội → Sa Pa | 1,6 giây | 0,02 giây | 1 → 2 |
| TP.HCM → Đà Nẵng | 20,8 giây | 0,06 giây | 6 → 7 |
| TP.HCM → Nha Trang | 87,5 giây | 0,02 giây | 5 → 2 |
| TP.HCM → Hà Nội | 52,1 giây | 0,24 giây | 11 → 14 |
| TP.HCM → Đà Lạt → Đà Nẵng | không tìm ra | 0,04 giây | – → 7 |

Bản trước tính theo đường chim bay và cho phép tới đích khi pin chỉ còn 5%, bản này tính theo đường bộ và giữ trên ngưỡng an toàn tới tận đích, lại đi ven biển thay vì cắt qua Tây Nguyên, nên một số chuyến có thêm lần sạc. Phép đo này chạy lúc không có máy chủ bản đồ, km đường bộ là ước tính.

---

## 📍 Dữ Liệu Trạm Sạc

- **Vị trí và trạng thái:** bản chụp ngày 24/12/2026 từ trang tìm trạm sạc của VinFast, lấy qua [lahoanglong/chang-public](https://github.com/lahoanglong/chang-public). Có 25.250 trạm, trong đó 18.064 trạm công cộng đang hoạt động được đưa vào tìm đường.
- **Công suất:** lấy từ dữ liệu cũ của dự án, ghép theo tọa độ. Trong 18.064 trạm đó có 9.775 trạm, phần lớn mới mở, chưa rõ công suất. Ứng dụng coi chúng như trạm 11 kW và chỉ dùng khi không có trạm nào khác.
- **Vị trí nghi sai:** 272 trạm có tọa độ nằm cách xa tỉnh ghi trong địa chỉ (trên 30 km) hoặc ngoài Việt Nam đã bị loại. Cách kiểm này không phát hiện được trạm lệch trong cùng một tỉnh.
- **Trạm thu phí:** tọa độ và giá trong `Tram_Thu_Phi.xlsx` vẫn là số cũ. Tọa độ chỉ chính xác cỡ vài km nên phí đường là con số tham khảo.

Để làm mới dữ liệu:

```powershell
git clone --depth 1 https://github.com/lahoanglong/chang-public ../chang-public
python cap_nhat_tram_sac.py ../chang-public/data
```

---

## 🧑‍💻 Tác giả

Phát triển bởi **[MinhTan210905](https://github.com/MinhTan210905)**.  
Đồ án thuộc học phần Trí Tuệ Nhân Tạo (TTNT) tại HCMUE.
