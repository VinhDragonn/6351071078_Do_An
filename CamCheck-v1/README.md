# CamCheck Web (Clean Build)

Project da duoc don gon cho ban web Flask. Ban nay giu lai dung cac file can de chay tren may khac.

## Cau truc con lai

```text
CamCheck-v1/
├── app.py
├── requirements.txt
├── RUN.bat
├── dlib-19.24.1-cp311-cp311-win_amd64.whl
├── known_faces/
├── static/
└── templates/
```

## Yeu cau

- Windows 10/11 (64-bit)
- Python 3.11.x
- PostgreSQL server dang chay va co bang `employees`, `scan_history`

## Cai dat tren may moi

1. Mo PowerShell tai thu muc project.
2. Tải python 3.11 nếu chưa có
3. Vô terminal: py -3.11 -m pip install -r requirements.txt

4. Nếu lỗi conflict numpy/opencv: install cụ thể như:
py -3.11 -m pip install opencv-python==4.13.0.92 numpy==2.3.3
Cài dlib từ wheel nếu pip build lỗi:
py -3.11 -m pip install dlib-19.24.1-cp311-cp311-win_amd64.whl
Rồi cài face-recognition:
py -3.11 -m pip install face-recognition==1.2.3
Cài thêm Flask nếu báo lỗi:
py -3.11 -m pip install Flask==3.1.3


5. Chay app:
py -3.11 app.py

## Truy cap tu may client trong LAN

Server dang bind `0.0.0.0:5000` trong `app.py`, nen may khac trong cung mang LAN co the vao:

```text
http://<IP-LAN-CUA-SERVER>:5000
```

Lay IP LAN tren may server:

```powershell
ipconfig
```

Tim dong `IPv4 Address`, vi du `192.168.1.25`, thi URL la:

```text
http://192.168.1.25:5000
```

## Khi cong ty doi mang LAN moi

Ban can cap nhat 2 phan:

1. IP truy cap web:
- Sau khi doi LAN, IP may server se doi.
- Chay `ipconfig` lai va dung IP moi cho client truy cap.

2. Cau hinh database trong `app.py`:
- Sua `DB_CONFIG`:
	- `host`: IP moi cua may PostgreSQL
	- `port`: thuong la `5432`
	- `database`, `user`, `password`: theo server moi

Vi tri: `app.py` phan bien `DB_CONFIG` o dau file.

## Ghi chu quan trong

- Neu gap loi `Unsupported image type...`, kiem tra dung `numpy==1.26.4`.
- Neu doi camera/client, nho cho phep quyen camera tren browser.
- Neu khong vao duoc tu may khac, kiem tra firewall mo cong `5000` tren may server.
-phải gõ dòng này vô chrome rồi mới mở cam được: chrome://flags/#unsafely-treat-insecure-origin-as-secure bỏ ip máy vô: http://172.26.202.143:5000 
Run project: ter-> python app.py

## Seed du lieu demo KPI (de lam do an)

Neu ban muon KPI dep va co nhieu lich su cham cong, chay script seed:

```powershell
py -3.11 seed_demo_data.py --employees 44 --days 240
```

Goi y:
- `--employees`: so nhan vien demo them moi.
- `--days`: so ngay lich su check-in duoc sinh.
- Script khong xoa du lieu cu, chi them du lieu moi.

Sau khi seed xong, restart app va mo lai trang KPI.

## Nang cap de bao ve do an (pro version)

### 1) Authentication system
- Trang login: `/login`
- Trang register (admin): `/register`
- Trang audit logs (admin): `/audit-logs`
- Tai khoan mac dinh:
	- username: `admin`
	- password: `admin123`
- Nen doi mat khau qua bien moi truong trong production:
	- `ADMIN_USERNAME`
	- `ADMIN_PASSWORD`

### Role model
- `admin`: full quyền (tạo user, xóa nhân viên, xem audit logs)
- `supervisor`: vận hành check-in, thêm nhân viên
- `viewer`: chỉ xem dữ liệu/KPI/docs, không thao tác vận hành

### Audit logs
- API xem log: `GET /api/audit_logs`
- Log ghi lại: login/logout, tạo user, export KPI, xóa nhân viên, từ chối truy cập quyền.

### 2) PostgreSQL cho production
- App dung PostgreSQL qua bien moi truong:

```powershell
set POSTGRES_DSN=postgresql://postgres:password@127.0.0.1:5432/camcheck
py -3.11 app.py
```

- Khoi tao schema va seed demo:

```powershell
py -3.11 init_database.py
py -3.11 seed_demo_data.py --reset
```

### 3) Unit tests + API docs
- Chay test:

```powershell
py -3.11 -m unittest discover -s tests -p "test_*.py"
```

- API docs:
	- HTML: `/api/docs`
	- OpenAPI JSON: `/api/openapi.json`

### 4) Real-time notifications
- App da co stream SSE tai `/api/notifications/stream`.
- Khi co check-in moi, UI se hien toast thong bao realtime.

### 5) Export KPI reports
- Trong trang KPI co nut export:
	- Excel (`.xlsx`)
	- PDF (`.pdf`)
- API export truc tiep: `POST /api/kpi_export` voi `format=csv|xlsx|pdf`.

1 Tắt tiến trình đang chạy nền ngay bây giờ (PowerShell):
Stop-Process -Name python -Force -ErrorAction SilentlyContinue

2 Tắt tự chạy khi mở máy:
reg delete "HKCU\Software\Microsoft\Windows\CurrentVersion\Run" /v "CamCheck_AutoStart" /f

3 Xóa file startup dự phòng (nếu còn):
Remove-Item "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\Startup\CamCheck_AutoStart.vbs" -Force -ErrorAction SilentlyContinue