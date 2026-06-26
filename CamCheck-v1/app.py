# -*- coding: utf-8 -*-
from flask import Flask, render_template, Response, request, jsonify, session, redirect, url_for, stream_with_context
import cv2
import face_recognition
import numpy as np
import psycopg2
from psycopg2.extras import RealDictCursor
from contextlib import contextmanager
from datetime import datetime, timedelta, date
import time
import re
import unicodedata
import difflib
import threading
import logging
import os
import json
import pandas as pd
from io import BytesIO
from functools import wraps
from werkzeug.security import generate_password_hash, check_password_hash

# Enhanced Security & AI Imports
from security_enhanced import EnhancedSecurity, jwt_required, role_required, rate_limit, security_manager

try:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas as reportlab_canvas
except Exception:
    A4 = None
    reportlab_canvas = None

app = Flask(__name__)
# Khuyến nghị: Đưa Secret Key vào file .env trong thực tế
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'nidec-precision-vietnam-2024')

# Initialize Enhanced Security & AI
app.config['JWT_EXPIRY_HOURS'] = 24
app.config['REDIS_URL'] = os.environ.get('REDIS_URL', 'disabled')

# Initialize security manager
security_manager.init_app(app, app.config['REDIS_URL'])
app.extensions['security'] = security_manager

# Suppress Flask request logging
log = logging.getLogger('werkzeug')
log.setLevel(logging.ERROR)
app.logger.setLevel(logging.ERROR)

# Database configuration
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
POSTGRES_DSN = os.environ.get(
    'POSTGRES_DSN',
    'postgresql://postgres:123456@localhost:5432/postgres'
)

DEFAULT_ADMIN_USERNAME = os.environ.get('ADMIN_USERNAME', 'admin').strip()
DEFAULT_ADMIN_PASSWORD = os.environ.get('ADMIN_PASSWORD', 'admin123').strip()

notification_condition = threading.Condition()
notification_events = []
MAX_NOTIFICATION_EVENTS = 200

ROLE_ADMIN = 'admin'
ROLE_SUPERVISOR = 'supervisor'
ROLE_VIEWER = 'viewer'
ROLE_CHOICES = {ROLE_ADMIN, ROLE_SUPERVISOR, ROLE_VIEWER}


class CursorProxy:
    """Normalize SQL placeholder style for PostgreSQL connections."""

    def __init__(self, cursor):
        self._cursor = cursor

    @property
    def rowcount(self):
        return self._cursor.rowcount

    def _normalize_query(self, query):
        return query.replace('?', '%s')

    def execute(self, query, params=None):
        normalized = self._normalize_query(query)
        if params is None:
            return self._cursor.execute(normalized)
        return self._cursor.execute(normalized, params)

    def executemany(self, query, seq_of_params):
        normalized = self._normalize_query(query)
        return self._cursor.executemany(normalized, seq_of_params)

    def fetchone(self):
        return self._cursor.fetchone()

    def fetchall(self):
        return self._cursor.fetchall()

    @property
    def lastrowid(self):
        return getattr(self._cursor, 'lastrowid', None)

    def close(self):
        return self._cursor.close()


def get_db_connection():
    """Get database connection"""
    return psycopg2.connect(POSTGRES_DSN, cursor_factory=RealDictCursor)


@contextmanager
def get_db_cursor(commit=False):
    """Context manager để lấy và tự động đóng connection"""
    conn = get_db_connection()
    cursor = conn.cursor()
    proxy = CursorProxy(cursor)
    try:
        yield proxy
        if commit:
            conn.commit()
    except Exception as e:
        if commit:
            conn.rollback()
        raise e
    finally:
        proxy.close()
        conn.close()


def create_schema(cursor):
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS employees (
            employee_code TEXT PRIMARY KEY,
            full_name TEXT NOT NULL,
            section TEXT NOT NULL,
            face_encoding TEXT NOT NULL,
            photo_data BYTEA,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS scan_logs (
            id SERIAL PRIMARY KEY,
            employee_code TEXT NOT NULL REFERENCES employees (employee_code) ON DELETE CASCADE,
            full_name TEXT NOT NULL,
            section TEXT NOT NULL,
            scan_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            ketqua_test TEXT
        )
        """
    )
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_scan_logs_employee_code ON scan_logs (employee_code)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_scan_logs_scan_time ON scan_logs (scan_time)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_employees_section ON employees (section)")
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS app_users (
            id SERIAL PRIMARY KEY,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'admin',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS app_audit_logs (
            id SERIAL PRIMARY KEY,
            user_id INTEGER NULL,
            username TEXT NULL,
            role TEXT NULL,
            action TEXT NOT NULL,
            status TEXT NOT NULL,
            details TEXT NULL,
            request_path TEXT NULL,
            request_method TEXT NULL,
            client_ip TEXT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_audit_logs_created_at ON app_audit_logs (created_at DESC)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_audit_logs_action ON app_audit_logs (action)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_audit_logs_username ON app_audit_logs (username)")

def emit_notification(event_type, payload):
    event = {
        'id': int(time.time() * 1000),
        'type': event_type,
        'payload': payload,
        'timestamp': datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    }
    with notification_condition:
        notification_events.append(event)
        if len(notification_events) > MAX_NOTIFICATION_EVENTS:
            del notification_events[:-MAX_NOTIFICATION_EVENTS]
        notification_condition.notify_all()


def is_authenticated():
    return bool(session.get('user_id'))


def current_user_role():
    role = str(session.get('role', ROLE_VIEWER)).strip().lower()
    return role if role in ROLE_CHOICES else ROLE_VIEWER


def has_any_role(*roles):
    return current_user_role() in roles


def get_client_ip():
    forwarded = request.headers.get('X-Forwarded-For', '').split(',')[0].strip()
    return forwarded or request.remote_addr or 'local'


def log_audit(action, status='success', details=''):
    try:
        with get_db_cursor(commit=True) as cursor:
            cursor.execute(
                """
                INSERT INTO app_audit_logs
                (user_id, username, role, action, status, details, request_path, request_method, client_ip, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session.get('user_id'),
                    session.get('username'),
                    current_user_role() if is_authenticated() else None,
                    action,
                    status,
                    str(details or '')[:1000],
                    request.path,
                    request.method,
                    get_client_ip(),
                    datetime.now(),
                )
            )
    except Exception:
        # Never break business flow because of audit insert failure.
        pass


def init_auth_table_and_default_user():
    with get_db_cursor(commit=True) as cursor:
        create_schema(cursor)

        cursor.execute("SELECT id FROM app_users WHERE username = ?", (DEFAULT_ADMIN_USERNAME,))
        existing = cursor.fetchone()
        if not existing:
            cursor.execute(
                "INSERT INTO app_users (username, password_hash, role) VALUES (?, ?, ?)",
                (DEFAULT_ADMIN_USERNAME, generate_password_hash(DEFAULT_ADMIN_PASSWORD), 'admin')
            )


@app.before_request
def require_authentication():
    path = request.path or '/'
    public_paths = {
        '/login',
        '/logout',
        '/api/login',
        '/api/openapi.json',
        '/api/docs'
    }

    if path.startswith('/static/'):
        return None
    if path in public_paths:
        return None
    if is_authenticated():
        role = current_user_role()
        admin_only_paths = {
            '/register',
            '/audit-logs',
            '/api/register',
            '/api/audit_logs',
            '/api/delete_employees',
        }
        supervisor_or_admin_exact = {
            '/',
            '/add_user',
            '/video_feed',
            '/video_feed_add_user',
            '/api/process_frame',
            '/api/capture_frame',
            '/api/save_employee',
        }

        supervisor_or_admin_prefixes = (
            '/api/get_employee/',
        )

        if path in admin_only_paths and role != ROLE_ADMIN:
            log_audit('ACCESS_DENIED', 'forbidden', f'role={role}')
            if path.startswith('/api/'):
                return jsonify({'success': False, 'message': 'Forbidden: admin only'}), 403
            return render_template('forbidden.html', message='Bạn không có quyền admin để truy cập trang này.'), 403

        if (path in supervisor_or_admin_exact or any(path.startswith(p) for p in supervisor_or_admin_prefixes)) and role not in (ROLE_ADMIN, ROLE_SUPERVISOR):
            log_audit('ACCESS_DENIED', 'forbidden', f'role={role}')
            if path.startswith('/api/'):
                return jsonify({'success': False, 'message': 'Forbidden: supervisor/admin only'}), 403
            return render_template('forbidden.html', message='Bạn cần quyền supervisor hoặc admin để truy cập trang này.'), 403

        return None

    if path.startswith('/api/'):
        return jsonify({'success': False, 'message': 'Unauthorized'}), 401
    return redirect(url_for('login'))

# Global variables
known_encodings = []
known_names = []
face_data_lock = threading.Lock() # Lock an toàn khi cập nhật danh sách khuôn mặt

frame_count = 0
last_scan_times = {}
last_scan_times_lock = threading.Lock()
last_scan_cleanup_at = 0.0
LAST_SCAN_CACHE_TTL_SECONDS = 300
scan_mode = "Camera"

capture_cache = {}
capture_cache_lock = threading.Lock()
CAPTURE_TTL_SECONDS = 180
FACE_MATCH_TOLERANCE = 0.43
FACE_MIN_GAP = 0.03

CAPTURE_MIN_SHARPNESS = 60.0         # chấp nhận blur nhẹ hơn
CAPTURE_MIN_BRIGHTNESS = 40.0        # chấp nhận ánh sáng yếu hơn
CAPTURE_MAX_BRIGHTNESS = 240.0       # cho phép ánh sáng mạnh hơn

CAPTURE_MIN_FACE_RATIO = 0.06        # chấp nhận mặt nhỏ hơn trong khung
CAPTURE_MAX_FACE_RATIO = 0.90        # chấp nhận mặt gần hơn

CAPTURE_MAX_CENTER_OFFSET_X = 0.32   # nới lỏng vị trí lệch ngang
CAPTURE_MAX_CENTER_OFFSET_Y = 0.35   # nới lỏng vị trí lệch dọc

CAPTURE_MAX_EYE_ANGLE = 25.0         # cho phép nghiêng đầu nhiều hơn
CAPTURE_MAX_NOSE_OFFSET_RATIO = 0.55 # nới lỏng lệch mặt
HAAR_FACE_CASCADE = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")

# Liveness Detection (Blink) Globals
BLINK_SESSIONS = {}
BLINK_SESSIONS_LOCK = threading.Lock()
EAR_THRESHOLD = 0.22
BLINK_TTL_SECONDS = 15

def calculate_ear(eye):
    A = np.linalg.norm(np.array(eye[1]) - np.array(eye[5]))
    B = np.linalg.norm(np.array(eye[2]) - np.array(eye[4]))
    C = np.linalg.norm(np.array(eye[0]) - np.array(eye[3]))
    if C == 0:
        return 0.0
    return (A + B) / (2.0 * C)

# Khởi tạo Camera và Lock (chống giật/crash khi có nhiều kết nối)
camera = None
camera_lock = threading.Lock()

def get_capture_key():
    forwarded = request.headers.get('X-Forwarded-For', '').split(',')[0].strip()
    return forwarded or request.remote_addr or 'local'


def format_db_datetime(value):
    if not value:
        return "N/A"
    if isinstance(value, str):
        return value
    if isinstance(value, bytes):
        try:
            return value.decode('utf-8')
        except Exception:
            return str(value)
    try:
        return value.strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return str(value)


def normalize_image_for_face_recognition(image):
    """Normalize image to ensure compatibility with face_recognition library"""
    if image is None:
        return None
    
    # Convert to numpy array if not already
    image = np.asarray(image)
    
    # Handle different image formats and convert to proper format
    if len(image.shape) == 3:
        # Convert color format if needed
        if image.shape[2] == 4:  # RGBA -> RGB
            image = cv2.cvtColor(image, cv2.COLOR_RGBA2RGB)
        elif image.shape[2] == 3:
            # Check if it's BGR (common from OpenCV) and convert to RGB
            # We'll assume it's BGR if it came from cv2.imdecode
            image = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
        else:
            # Unexpected number of channels, take first 3
            image = image[:, :, :3]
    
    # Ensure 8-bit depth
    if image.dtype != np.uint8:
        # Clip values to [0, 255] and convert to uint8
        image = np.clip(image * 255, 0, 255).astype(np.uint8)
    
    # Ensure C-contiguous memory layout
    if not image.flags['C_CONTIGUOUS']:
        image = np.ascontiguousarray(image)
    
    return image


def should_log_scan(emp_code, cooldown_seconds):
    """Thread-safe cooldown gate cho mỗi nhân viên để tránh ghi DB dồn dập."""
    global last_scan_cleanup_at
    now = time.time()

    with last_scan_times_lock:
        if now - last_scan_cleanup_at >= 60:
            expire_before = now - LAST_SCAN_CACHE_TTL_SECONDS
            stale_codes = [code for code, ts in last_scan_times.items() if ts < expire_before]
            for code in stale_codes:
                last_scan_times.pop(code, None)
            last_scan_cleanup_at = now

        last_time = last_scan_times.get(emp_code)
        if last_time is not None and (now - last_time) < cooldown_seconds:
            return False

        last_scan_times[emp_code] = now
        return True

def check_recent_scan(emp_code, cooldown_seconds):
    """Kiểm tra xem nhân viên đã scan gần đây chưa (không làm thay đổi thời gian)"""
    with last_scan_times_lock:
        last_time = last_scan_times.get(emp_code)
        if last_time is not None and (time.time() - last_time) < cooldown_seconds:
            return True
        return False

def is_valid_name(name):
    return bool(name) and all(ch.isalpha() or ch.isspace() for ch in name)

def is_confident_match(face_distances, best_match_index):
    """Giảm nhận diện nhầm bằng cách kiểm tra ngưỡng + độ tách biệt so với ứng viên thứ 2."""
    best_distance = float(face_distances[best_match_index])
    if best_distance >= FACE_MATCH_TOLERANCE:
        return False

    if len(face_distances) > 1:
        sorted_distances = np.sort(face_distances)
        if float(sorted_distances[1] - sorted_distances[0]) < FACE_MIN_GAP:
            return False

    return True

def validate_capture_quality(gray_frame, face_box):
    x, y, w, h = face_box
    frame_h, frame_w = gray_frame.shape[:2]

    face_ratio = (w * h) / float(frame_w * frame_h)
    if face_ratio < CAPTURE_MIN_FACE_RATIO:
        return False, f"Đưa mặt gần camera hơn (mặt đang quá nhỏ: {face_ratio*100:.1f}%)."
    if face_ratio > CAPTURE_MAX_FACE_RATIO:
        return False, "Bạn đang đứng quá gần camera, vui lòng lùi lại một chút."

    center_x = x + w / 2.0
    center_y = y + h / 2.0
    offset_x = abs(center_x - (frame_w / 2.0)) / frame_w
    offset_y = abs(center_y - (frame_h / 2.0)) / frame_h

    if offset_x > CAPTURE_MAX_CENTER_OFFSET_X or offset_y > CAPTURE_MAX_CENTER_OFFSET_Y:
        return False, "Giữ khuôn mặt vào giữa khung hướng dẫn rồi chụp lại."

    face_roi = gray_frame[y:y + h, x:x + w]
    blur_score = float(cv2.Laplacian(face_roi, cv2.CV_64F).var())
    if blur_score < CAPTURE_MIN_SHARPNESS:
        return False, f"Ảnh mờ (độ nét={blur_score:.1f}). Giữ máy ổn định và chụp lại."

    brightness = float(np.mean(face_roi))
    if brightness < CAPTURE_MIN_BRIGHTNESS:
        return False, "Ảnh quá tối. Vui lòng tăng ánh sáng khuôn mặt."
    if brightness > CAPTURE_MAX_BRIGHTNESS:
        return False, "Ảnh quá sáng/chói. Vui lòng giảm ánh sáng trực tiếp vào mặt."

    return True, f"Ảnh OK (độ nét={blur_score:.1f}, sáng={brightness:.0f})."

def validate_capture_pose(rgb_frame, face_location):
    landmarks_list = face_recognition.face_landmarks(rgb_frame, [face_location])
    if not landmarks_list:
        return False, "Không xác định được mốc khuôn mặt. Vui lòng nhìn thẳng camera."

    landmarks = landmarks_list[0]
    left_eye_points = landmarks.get('left_eye')
    right_eye_points = landmarks.get('right_eye')
    nose_points = landmarks.get('nose_tip')

    if not left_eye_points or not right_eye_points or not nose_points:
        return False, "Không nhận đủ đặc trưng mắt/mũi. Vui lòng nhìn rõ và không che mặt."

    left_eye_center = np.mean(np.array(left_eye_points), axis=0)
    right_eye_center = np.mean(np.array(right_eye_points), axis=0)

    eye_dx = float(right_eye_center[0] - left_eye_center[0])
    eye_dy = float(right_eye_center[1] - left_eye_center[1])
    eye_distance = abs(eye_dx)
    if eye_distance < 1.0:
        return False, "Không đo được khoảng cách mắt. Vui lòng chụp lại."

    eye_angle = abs(np.degrees(np.arctan2(eye_dy, eye_dx)))
    if eye_angle > CAPTURE_MAX_EYE_ANGLE:
        return False, "Giữ đầu thẳng, không nghiêng trái/phải khi chụp."

    nose_x = float(np.mean(np.array(nose_points)[:, 0]))
    eye_mid_x = float((left_eye_center[0] + right_eye_center[0]) / 2.0)
    if abs(nose_x - eye_mid_x) > eye_distance * CAPTURE_MAX_NOSE_OFFSET_RATIO:
        return False, "Vui lòng nhìn thẳng camera, không quay lệch góc mặt."

    return True, "Pose OK"

# 2. TỐI ƯU: Dùng Thread-safe Lock khi load DB và ghi đè mảng
def load_known_faces():
    global known_encodings, known_names
    print("Loading dữ liệu khuôn mặt từ Database...")
    try:
        temp_encodings = []
        temp_names = []
        
        with get_db_cursor() as cursor:
            cursor.execute("SELECT employee_code, full_name, section, face_encoding FROM employees")
            rows = cursor.fetchall()
            
            for row in rows:
                emp_code = row['employee_code']
                name = row['full_name']
                section = row['section']
                encoding = row['face_encoding']
                
                # Handle both list and JSON string formats
                if isinstance(encoding, str):
                    encoding_np = np.array(json.loads(encoding), dtype=np.float64).flatten()
                else:
                    encoding_np = np.array(encoding, dtype=np.float64).flatten()
                
                if encoding_np.size != 128:
                    continue
                
                full_data_string = f"{emp_code}-{name}-{section}"
                temp_encodings.append(encoding_np)
                temp_names.append(full_data_string)
        
        # Cập nhật global data một cách an toàn (Atomic update)
        with face_data_lock:
            known_encodings = temp_encodings
            known_names = temp_names
            
        print(f"✅ Tổng số dữ liệu loaded: {len(known_encodings)}")
        if len(known_encodings) == 0:
            print("⚠️ WARNING: Không có dữ liệu nhân viên trong database!")
    except Exception as e:
        print(f"❌ Lỗi kết nối Database: {e}")

# Lấy thông tin nhân viên (Đã dùng Pool)
def get_employee_info(emp_code):
    try:
        with get_db_cursor() as cursor:
            cursor.execute("SELECT employee_code, full_name, section FROM employees WHERE employee_code = ?", (emp_code,))
            row = cursor.fetchone()
            if row:
                return {"emp_code": row['employee_code'], "name": row['full_name'], "section": row['section']}
        return None
    except Exception as e:
        print(f"Lỗi DB: {e}")
        return None

# Lưu thông tin quét (Đã dùng Pool)
def save_scan_to_db(emp_code, name, section):
    try:
        current_dt = datetime.now()
        with get_db_cursor(commit=True) as cursor:
            cursor.execute(
                "INSERT INTO scan_logs (employee_code, full_name, section, scan_time) VALUES (?, ?, ?, ?)",
                (emp_code, name, section, current_dt)
            )
        emit_notification('checkin', {
            'employee_code': emp_code,
            'name': name,
            'section': section,
            'scan_time': current_dt.strftime('%Y-%m-%d %H:%M:%S')
        })
        return True
    except Exception as e:
        print(f"Lỗi DB: {e}")
        return False


def parse_db_datetime(value):
    if isinstance(value, datetime):
        return value
    if isinstance(value, bytes):
        value = value.decode('utf-8', errors='ignore')
    if not isinstance(value, str):
        return None

    raw = value.strip()
    if not raw:
        return None

    for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue
    return None


def parse_iso_date(date_str, fallback_date):
    if not date_str:
        return fallback_date
    if isinstance(date_str, datetime):
        return date_str.date()
    if isinstance(date_str, date):
        return date_str
    try:
        return datetime.strptime(str(date_str), "%Y-%m-%d").date()
    except Exception:
        return fallback_date


def period_bucket_label(scan_date, period):
    if period == 'month':
        return scan_date.strftime("%Y-%m")
    if period == 'week':
        iso_year, iso_week, _ = scan_date.isocalendar()
        return f"{iso_year}-W{iso_week:02d}"
    return scan_date.strftime("%Y-%m-%d")


def get_month_labels(from_date, to_date):
    labels = []
    cursor = date(from_date.year, from_date.month, 1)
    last_month = date(to_date.year, to_date.month, 1)
    while cursor <= last_month:
        labels.append(cursor.strftime("%Y-%m"))
        if cursor.month == 12:
            cursor = date(cursor.year + 1, 1, 1)
        else:
            cursor = date(cursor.year, cursor.month + 1, 1)
    return labels


def count_weekdays_in_month(year, month):
    start = date(year, month, 1)
    if month == 12:
        end = date(year + 1, 1, 1)
    else:
        end = date(year, month + 1, 1)

    total = 0
    cursor = start
    while cursor < end:
        if cursor.weekday() < 5:
            total += 1
        cursor += timedelta(days=1)
    return total

# 3. TỐI ƯU: Đọc Camera thread-safe (Ngăn rách khung hình & crash C++)
def safe_read_camera():
    global camera
    with camera_lock:
        if camera is None or not camera.isOpened():
            camera = cv2.VideoCapture(0)
            camera.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
            camera.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
        success, frame = camera.read()
        return success, frame

def generate_frames():
    global frame_count
    while True:
        success, frame = safe_read_camera()
        if not success or frame is None:
            time.sleep(0.1)
            continue
            
        frame = cv2.flip(frame, 1)
        frame_count += 1
        
        # Nhận diện mỗi 10 frame để tăng hiệu suất
        if frame_count % 10 == 0:
            small_frame = cv2.resize(frame, (0, 0), fx=0.25, fy=0.25)
            rgb_small = cv2.cvtColor(small_frame, cv2.COLOR_BGR2RGB)
            
            face_locations = face_recognition.face_locations(rgb_small)
            
            with face_data_lock: # Đọc an toàn
                local_encodings = known_encodings
                local_names = known_names
                
            if len(face_locations) > 0 and len(local_encodings) > 0:
                face_encodings = face_recognition.face_encodings(rgb_small, face_locations)
                
                for face_encoding in face_encodings:
                    face_distances = face_recognition.face_distance(local_encodings, face_encoding)
                    
                    if len(face_distances) > 0:
                        best_match_index = int(np.argmin(face_distances))
                        distance = face_distances[best_match_index]
                        tolerance = 0.45 if len(local_encodings) > 50 else 0.6
                        
                        if distance < tolerance:
                            full_str = local_names[best_match_index]
                            parts = full_str.split("-")
                            if len(parts) == 3:
                                emp_code, name, section = parts
                                if should_log_scan(emp_code, 5):
                                    save_scan_to_db(emp_code, name, section)

        ret, buffer = cv2.imencode('.jpg', frame)
        if ret:
            yield (b'--frame\r\n'
                   b'Content-Type: image/jpeg\r\n\r\n' + buffer.tobytes() + b'\r\n')

def generate_add_user_frames():
    face_cascade = HAAR_FACE_CASCADE
    while True:
        success, frame = safe_read_camera()
        if not success or frame is None:
            time.sleep(0.1)
            continue
            
        frame = cv2.flip(frame, 1)
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        faces = face_cascade.detectMultiScale(gray, scaleFactor=1.2, minNeighbors=5, minSize=(80, 80))
        
        for (x, y, w, h) in faces:
            cv2.rectangle(frame, (x, y), (x+w, y+h), (0, 255, 0), 2)
            
        ret, buffer = cv2.imencode('.jpg', frame)
        if ret:
            yield (b'--frame\r\n'
                   b'Content-Type: image/jpeg\r\n\r\n' + buffer.tobytes() + b'\r\n')


@app.route('/login')
def login():
    if is_authenticated():
        return redirect(url_for('index'))
    return render_template('login.html')


@app.route('/register')
def register_page():
    return render_template('register.html')


@app.route('/audit-logs')
def audit_logs_page():
    return render_template('audit_logs.html')


@app.route('/logout')
def logout():
    log_audit('LOGOUT', 'success', 'logout via web route')
    session.clear()
    return redirect(url_for('login'))


@app.route('/api/login', methods=['POST'])
def api_login():
    try:
        init_auth_table_and_default_user()
        data = request.get_json(silent=True) or {}
        username = str(data.get('username', '')).strip()
        password = str(data.get('password', '')).strip()

        if not username or not password:
            log_audit('LOGIN', 'failed', 'missing credentials')
            return jsonify({'success': False, 'message': 'Vui lòng nhập username và password'}), 400

        with get_db_cursor() as cursor:
            cursor.execute("SELECT id, username, password_hash, role FROM app_users WHERE username = ?", (username,))
            user = cursor.fetchone()

        if not user or not check_password_hash(user['password_hash'], password):
            log_audit('LOGIN', 'failed', f'username={username}')
            return jsonify({'success': False, 'message': 'Thông tin đăng nhập không đúng'}), 401

        session['user_id'] = int(user['id'])
        session['username'] = user['username']
        session['role'] = user.get('role', 'admin') if isinstance(user, dict) else user['role']
        log_audit('LOGIN', 'success', f"username={session.get('username')}")

        return jsonify({'success': True, 'message': 'Đăng nhập thành công'})
    except Exception as e:
        log_audit('LOGIN', 'error', str(e))
        return jsonify({'success': False, 'message': f'Lỗi đăng nhập: {str(e)}'}), 500


@app.route('/api/register', methods=['POST'])
def api_register():
    try:
        data = request.get_json(silent=True) or {}
        username = str(data.get('username', '')).strip()
        password = str(data.get('password', '')).strip()
        role = str(data.get('role', ROLE_VIEWER)).strip().lower()

        if not username or not password:
            log_audit('REGISTER_USER', 'failed', 'missing username/password')
            return jsonify({'success': False, 'message': 'Vui lòng nhập username và password'}), 400
        if len(password) < 6:
            log_audit('REGISTER_USER', 'failed', 'password too short')
            return jsonify({'success': False, 'message': 'Password phải từ 6 ký tự trở lên'}), 400
        if role not in ROLE_CHOICES:
            log_audit('REGISTER_USER', 'failed', f'invalid role={role}')
            return jsonify({'success': False, 'message': 'Role không hợp lệ'}), 400

        with get_db_cursor() as cursor:
            cursor.execute("SELECT id FROM app_users WHERE username = ?", (username,))
            existed = cursor.fetchone()
            if existed:
                log_audit('REGISTER_USER', 'failed', f'username_exists={username}')
                return jsonify({'success': False, 'message': 'Username đã tồn tại'}), 409

        with get_db_cursor(commit=True) as cursor:
            cursor.execute(
                "INSERT INTO app_users (username, password_hash, role) VALUES (?, ?, ?)",
                (username, generate_password_hash(password), role)
            )

        log_audit('REGISTER_USER', 'success', f'username={username}, role={role}')
        return jsonify({'success': True, 'message': f'Đã tạo user {username} ({role})'})
    except Exception as e:
        log_audit('REGISTER_USER', 'error', str(e))
        return jsonify({'success': False, 'message': f'Lỗi tạo user: {str(e)}'}), 500


@app.route('/api/logout', methods=['POST'])
def api_logout():
    log_audit('LOGOUT', 'success', 'logout via api')
    session.clear()
    return jsonify({'success': True, 'message': 'Đã đăng xuất'})


@app.route('/api/me')
def api_me():
    if not is_authenticated():
        return jsonify({'success': False, 'message': 'Unauthorized'}), 401
    return jsonify({
        'success': True,
        'data': {
            'username': session.get('username'),
            'role': session.get('role', 'admin')
        }
    })


@app.route('/api/audit_logs')
def api_audit_logs():
    try:
        limit = int(request.args.get('limit', 100))
        limit = max(10, min(limit, 1000))
        action_filter = str(request.args.get('action', '')).strip()
        username_filter = str(request.args.get('username', '')).strip()

        query = """
            SELECT id, username, role, action, status, details, request_path, request_method, client_ip, created_at
            FROM app_audit_logs
            WHERE 1=1
        """
        params = []
        if action_filter:
            query += " AND action = ?"
            params.append(action_filter)
        if username_filter:
            query += " AND username = ?"
            params.append(username_filter)
        query += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)

        with get_db_cursor() as cursor:
            cursor.execute(query, tuple(params))
            rows = cursor.fetchall()

        data = []
        for row in rows:
            data.append({
                'id': row['id'],
                'username': row['username'] or '-',
                'role': row['role'] or '-',
                'action': row['action'],
                'status': row['status'],
                'details': row['details'] or '',
                'path': row['request_path'] or '',
                'method': row['request_method'] or '',
                'client_ip': row['client_ip'] or '',
                'created_at': format_db_datetime(row['created_at'])
            })

        return jsonify({'success': True, 'data': data})
    except Exception as e:
        return jsonify({'success': False, 'message': f'Lỗi audit logs: {str(e)}'}), 500


@app.route('/api/notifications/stream')
def notifications_stream():
    @stream_with_context
    def event_stream():
        cursor = len(notification_events)
        while True:
            with notification_condition:
                if cursor >= len(notification_events):
                    notification_condition.wait(timeout=15)

                if cursor < len(notification_events):
                    event = notification_events[cursor]
                    cursor += 1
                    yield f"event: {event['type']}\n"
                    yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
                else:
                    yield "event: heartbeat\n"
                    yield "data: {}\n\n"

    return Response(event_stream(), mimetype='text/event-stream')


@app.route('/api/openapi.json')
def openapi_json():
    docs = {
        'openapi': '3.0.0',
        'info': {
            'title': 'CamCheck API',
            'version': '1.0.0'
        },
        'paths': {
            '/api/login': {'post': {'summary': 'Login with username/password'}},
            '/api/register': {'post': {'summary': 'Create user account (admin only)'}},
            '/api/me': {'get': {'summary': 'Get current authenticated user'}},
            '/api/audit_logs': {'get': {'summary': 'Get audit logs (admin only)'}},
            '/api/process_frame': {'post': {'summary': 'Face recognition check-in from camera frame'}},
            '/api/get_employee/{emp_code}': {'get': {'summary': 'Check-in by QR employee code'}},
            '/api/search_checkins': {'post': {'summary': 'Search check-in logs by date range'}},
            '/api/kpi_summary': {'post': {'summary': 'Get KPI dashboard aggregate data'}},
            '/api/kpi_export': {'post': {'summary': 'Export KPI report as csv/xlsx/pdf'}},
            '/api/chatbot': {'post': {'summary': 'Ask attendance chatbot questions'}},
            '/api/notifications/stream': {'get': {'summary': 'Realtime check-in notifications via SSE'}}
        }
    }
    return jsonify(docs)


@app.route('/api/docs')
def api_docs_page():
    return render_template('api_docs.html')

# --- Các Route Giao Diện (Giữ nguyên) ---
@app.route('/')
def index(): return render_template('index.html')

@app.route('/video_feed')
def video_feed(): return Response(generate_frames(), mimetype='multipart/x-mixed-replace; boundary=frame')

@app.route('/video_feed_add_user')
def video_feed_add_user(): return Response(generate_add_user_frames(), mimetype='multipart/x-mixed-replace; boundary=frame')

@app.route('/add_user')
def add_user(): return render_template('add_user.html')

@app.route('/search_user')
def search_user(): 
    return render_template('search_user.html')


@app.route('/kpi')
def kpi_dashboard():
    return render_template('kpi.html')

@app.route('/chatbot')
def chatbot_page():
    return render_template('chatbot.html')

@app.route('/static_electricity')
def static_electricity():
    try:
        file_path = get_static_csv_path()
        left, right, result = read_latest_static_metrics(file_path)
        value_resistance = (left + right) / 2
        return render_template('static_electricity.html', static_value=value_resistance, result=result)
    except Exception:
        return render_template('static_electricity.html')

# --- API Endpoints ---
@app.route('/api/process_frame', methods=['POST'])
def process_frame():
    try:
        if 'frame' not in request.files:
            return jsonify({'success': False, 'message': 'No frame received'})
        
        file = request.files['frame']
        file_data = file.read()
        nparr = np.frombuffer(file_data, np.uint8)
        frame = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
        if frame is None:
            return jsonify({'success': False, 'message': 'Invalid frame format'})
        
        # Normalize image to ensure proper format (converts BGR to RGB)
        frame_rgb = normalize_image_for_face_recognition(frame)
        if frame_rgb is None:
            return jsonify({'success': False, 'message': 'Invalid frame format'})
        
        if frame_rgb is None or frame_rgb.size == 0:
            return jsonify({'success': False, 'message': 'Empty frame'})
            
        rgb_small = cv2.resize(frame_rgb, (0, 0), fx=0.25, fy=0.25, interpolation=cv2.INTER_LINEAR)
        rgb_small = np.ascontiguousarray(rgb_small)
        
        face_locations = face_recognition.face_locations(rgb_small)
        faces = []
        
        # Lấy dữ liệu an toàn
        with face_data_lock:
            local_encodings = known_encodings
            local_names = known_names
            
        if len(face_locations) > 0:
            # 4. TỐI ƯU: Bỏ tính encoding ảnh lật (flip) để tăng tốc độ xử lý gấp đôi
            face_encodings = face_recognition.face_encodings(rgb_small, face_locations)
            
            for idx, (top, right, bottom, left) in enumerate(face_locations):
                name_display = "Unknown"
                emp_code_display = ""
                section_display = ""
                already_scanned = False
                needs_blink = False
                
                if len(local_encodings) > 0 and idx < len(face_encodings):
                    candidate_encoding = face_encodings[idx]
                    face_distances = face_recognition.face_distance(local_encodings, candidate_encoding)
                    
                    if len(face_distances) > 0:
                        best_match_index = int(np.argmin(face_distances))
                        if is_confident_match(face_distances, best_match_index):
                            full_str = local_names[best_match_index]
                            parts = full_str.split("-")
                            
                            if len(parts) == 3:
                                emp_code_display, name_display, section_display = parts
                                
                                already_scanned = check_recent_scan(emp_code_display, 10)
                                if not already_scanned:
                                    current_time = time.time()
                                    with BLINK_SESSIONS_LOCK:
                                        # Clean up stale sessions
                                        stale = [k for k, v in BLINK_SESSIONS.items() if current_time - v['last_seen'] > BLINK_TTL_SECONDS]
                                        for k in stale:
                                            BLINK_SESSIONS.pop(k, None)
                                            
                                        if emp_code_display not in BLINK_SESSIONS:
                                            BLINK_SESSIONS[emp_code_display] = {'verified': False, 'last_seen': current_time, 'history': []}
                                            
                                        session = BLINK_SESSIONS[emp_code_display]
                                        session['last_seen'] = current_time
                                        
                                        if not session['verified']:
                                            landmarks_list = face_recognition.face_landmarks(rgb_small, [(top, right, bottom, left)])
                                            if landmarks_list:
                                                landmarks = landmarks_list[0]
                                                if 'left_eye' in landmarks and 'right_eye' in landmarks:
                                                    left_ear = calculate_ear(landmarks['left_eye'])
                                                    right_ear = calculate_ear(landmarks['right_eye'])
                                                    ear = (left_ear + right_ear) / 2.0
                                                    session['history'].append(ear)
                                                    
                                                    if len(session['history']) > 15:
                                                        session['history'].pop(0)
                                                        
                                                    if min(session['history']) < EAR_THRESHOLD and ear >= EAR_THRESHOLD:
                                                        session['verified'] = True
                                            
                                            if not session['verified']:
                                                needs_blink = True
                                                
                                    if not needs_blink:
                                        if should_log_scan(emp_code_display, 10):
                                            save_scan_to_db(emp_code_display, name_display, section_display)
                                            with BLINK_SESSIONS_LOCK:
                                                BLINK_SESSIONS.pop(emp_code_display, None)
                                        else:
                                            already_scanned = True
                
                faces.append({
                    'x': left * 4, 'y': top * 4, 'w': (right - left) * 4, 'h': (bottom - top) * 4,
                    'name': name_display, 'emp_code': emp_code_display, 'section': section_display,
                    'already_scanned': already_scanned if emp_code_display else False,
                    'needs_blink': needs_blink
                })
                
        return jsonify({'success': True, 'faces': faces})
    except Exception as e:
        print(f" Process frame error: {e}")
        return jsonify({'success': False, 'message': str(e)})

@app.route('/api/capture_frame', methods=['POST'])
def capture_frame():
    try:
        if 'frame' not in request.files:
            return jsonify({'success': False, 'message': 'No frame received'})
        
        file_bytes = request.files['frame'].read()
        nparr = np.frombuffer(file_bytes, np.uint8)
        frame = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
        
        if frame is None:
            return jsonify({'success': False, 'message': 'Không thể đọc frame'})
        
        # Normalize image to ensure proper format
        frame = normalize_image_for_face_recognition(frame)
        if frame is None:
            return jsonify({'success': False, 'message': 'Không thể đọc frame'})
        
        face_cascade = HAAR_FACE_CASCADE
        if face_cascade.empty():
            return jsonify({'success': False, 'message': 'Không thể tải bộ nhận diện khuôn mặt của OpenCV'})
        
        # Convert to grayscale for face detection (frame is already RGB)
        gray = cv2.cvtColor(frame, cv2.COLOR_RGB2GRAY)
        faces = face_cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=3, minSize=(60, 60))
        
        if len(faces) == 0:
            return jsonify({'success': False, 'message': 'Không thấy khuôn mặt, vui lòng nhìn thẳng camera.'})
        if len(faces) > 1:
            return jsonify({'success': False, 'message': 'Có nhiều khuôn mặt trong ảnh, chỉ chụp 1 người.'})
            
        x, y, w, h = faces[0]
        is_quality_ok, quality_message = validate_capture_quality(gray, (x, y, w, h))
        if not is_quality_ok:
            return jsonify({'success': False, 'message': quality_message})

        # Frame is already RGB from normalization, no need to convert
        rgb_frame = frame

        fixed_face_location = [(int(y), int(x + w), int(y + h), int(x))]

        is_pose_ok, pose_message = validate_capture_pose(rgb_frame, fixed_face_location[0])
        if not is_pose_ok:
            return jsonify({'success': False, 'message': pose_message})

        try:
            encodings = face_recognition.face_encodings(rgb_frame, fixed_face_location)
        except Exception as e:
            print(f"Face encoding error: {e}")
            return jsonify({'success': False, 'message': 'Không thể mã hóa khuôn mặt. Vui lòng chụp lại.'})

        if len(encodings) == 0:
            fallback_locations = face_recognition.face_locations(rgb_frame)
            if len(fallback_locations) != 1:
                return jsonify({'success': False, 'message': 'Không thể mã hóa khuôn mặt. Vui lòng chụp lại.'})
            try:
                encodings = face_recognition.face_encodings(rgb_frame, fallback_locations)
            except Exception as e:
                print(f"Fallback face encoding error: {e}")
                return jsonify({'success': False, 'message': 'Không thể mã hóa khuôn mặt. Vui lòng chụp lại.'})
            
        if len(encodings) == 0:
            return jsonify({'success': False, 'message': 'Không thể mã hóa khuôn mặt. Vui lòng chụp lại.'})

        capture_key = get_capture_key()
        with capture_cache_lock:
            capture_cache[capture_key] = {
                'encoding': encodings[0].tolist(),
                'photo_data': bytes(file_bytes),
                'created_at': time.time()
            }
        return jsonify({'success': True, 'message': f'{quality_message} - có thể lưu.'})
    except Exception as e:
        print(f"Capture frame error: {e}")
        return jsonify({'success': False, 'message': f'Lỗi: {str(e)}'})

@app.route('/api/save_employee', methods=['POST'])
def save_employee():
    try:
        data = request.get_json(silent=True) or {}
        emp_code = data.get('emp_code', '').strip()
        name = data.get('name', '').strip()
        section = data.get('section', '').strip()
        
        print(f"🔍 DEBUG: Save employee request - emp_code: '{emp_code}', name: '{name}', section: '{section}'")
        
        if not emp_code or not name or not section:
            error_msg = 'Vui lòng nhập đầy đủ thông tin'
            print(f"❌ DEBUG: Missing data - {error_msg}")
            log_audit('SAVE_EMPLOYEE', 'failed', error_msg)
            return jsonify({'success': False, 'message': error_msg})
        if not re.match(r'^\d{10}$', emp_code):
            error_msg = 'Emp.No bắt buộc phải là 10 chữ số'
            print(f"❌ DEBUG: Invalid emp_code - {error_msg}")
            return jsonify({'success': False, 'message': error_msg})
        if not is_valid_name(name):
            error_msg = 'Tên chỉ được chứa chữ cái và khoảng trắng'
            print(f"❌ DEBUG: Invalid name - {error_msg}")
            return jsonify({'success': False, 'message': error_msg})
        if '-' in emp_code or '-' in name or '-' in section:
            error_msg = 'Không được chứa ký tự \'-\''
            print(f"❌ DEBUG: Invalid characters - {error_msg}")
            return jsonify({'success': False, 'message': error_msg})
            
        capture_key = get_capture_key()
        print(f"🔍 DEBUG: Capture key: {capture_key}")
        
        with capture_cache_lock:
            capture_data = capture_cache.get(capture_key)
            print(f"🔍 DEBUG: Capture data found: {capture_data is not None}")
            
        if not capture_data:
            error_msg = 'Vui lòng chụp ảnh trước khi lưu'
            print(f"❌ DEBUG: No capture data - {error_msg}")
            return jsonify({'success': False, 'message': error_msg})
            
        capture_time = capture_data.get('created_at', 0)
        current_time = time.time()
        print(f"🔍 DEBUG: Capture time: {capture_time}, Current time: {current_time}, Diff: {current_time - capture_time}")
        
        if current_time - capture_time > CAPTURE_TTL_SECONDS:
            error_msg = 'Ảnh chụp đã hết hạn. Vui lòng chụp lại'
            print(f"❌ DEBUG: Capture expired - {error_msg}")
            with capture_cache_lock:
                capture_cache.pop(capture_key, None)
            return jsonify({'success': False, 'message': error_msg})

        face_encoding = np.array(capture_data['encoding'], dtype=np.float64)
        print(f"🔍 DEBUG: Face encoding shape: {face_encoding.shape}, size: {face_encoding.size}")
        
        if face_encoding.size != 128:
            error_msg = 'Dữ liệu khuôn mặt không hợp lệ.'
            print(f"❌ DEBUG: Invalid encoding size - {error_msg}")
            return jsonify({'success': False, 'message': error_msg})

        print(f"🔍 DEBUG: Checking if employee exists...")
        with get_db_cursor() as cursor:
            cursor.execute("SELECT employee_code FROM employees WHERE employee_code = ?", (emp_code,))
            existing = cursor.fetchone()
            print(f"🔍 DEBUG: Existing employee: {existing}")
            
        if existing:
            error_msg = 'Mã nhân viên đã tồn tại'
            print(f"❌ DEBUG: Employee exists - {error_msg}")
            log_audit('SAVE_EMPLOYEE', 'failed', f'{error_msg}: {emp_code}')
            return jsonify({'success': False, 'message': error_msg})
                
        print(f"🔍 DEBUG: Inserting new employee...")
        with get_db_cursor(commit=True) as cursor:
            cursor.execute(
                "INSERT INTO employees (employee_code, full_name, section, face_encoding, photo_data, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (emp_code, name, section, json.dumps(face_encoding.tolist()), capture_data['photo_data'], datetime.now())
            )
            print(f"🔍 DEBUG: Insert successful, rows affected: {cursor.rowcount}")
        with capture_cache_lock:
            capture_cache.pop(capture_key, None)
            print(f"🔍 DEBUG: Cache cleared for key: {capture_key}")

        print(f"🔍 DEBUG: Reloading known faces...")
        load_known_faces() # Reload cache vào bộ nhớ
        success_msg = f'Đã lưu nhân viên: {emp_code} - {name}'
        print(f"✅ DEBUG: Save successful - {success_msg}")
        log_audit('SAVE_EMPLOYEE', 'success', f'{emp_code} - {name} - {section}')
        return jsonify({'success': True, 'message': success_msg})
    except Exception as e:
        error_msg = f'Lỗi: {str(e)}'
        print(f"❌ DEBUG: Exception in save_employee: {error_msg}")
        import traceback
        print(f"❌ DEBUG: Traceback: {traceback.format_exc()}")
        log_audit('SAVE_EMPLOYEE', 'error', error_msg)
        return jsonify({'success': False, 'message': error_msg})

@app.route('/api/employee_photo/<emp_code>')
def employee_photo(emp_code):
    try:
        with get_db_cursor() as cursor:
            cursor.execute("SELECT photo_data FROM employees WHERE employee_code = ?", (emp_code,))
            row = cursor.fetchone()
            if row and row['photo_data']:
                return Response(row['photo_data'], mimetype='image/jpeg')
        return jsonify({'success': False, 'message': 'Không tìm thấy ảnh'}), 404
    except Exception as e:
        return jsonify({'success': False, 'message': f'Lỗi: {str(e)}'}), 500

@app.route('/api/get_employee/<emp_code>')
def get_employee(emp_code):
    info = get_employee_info(emp_code)
    if info:
        if not should_log_scan(emp_code, 5):
            return jsonify({'success': False, 'message': 'Đã quét rồi'})
            
        if save_scan_to_db(info['emp_code'], info['name'], info['section']):
            info['photo_url'] = f'/api/employee_photo/{emp_code}'
            return jsonify({'success': True, 'data': info})
        return jsonify({'success': False, 'message': 'Lỗi lưu dữ liệu'})
    return jsonify({'success': False, 'message': 'Không tìm thấy nhân viên'}) 

@app.route('/api/fetch_all_users')
def fetch_all_users():
    try:
        users = []
        with get_db_cursor() as cursor:
            cursor.execute("SELECT full_name, employee_code, section, created_at FROM employees ORDER BY created_at DESC")
            rows = cursor.fetchall()
            for row in rows:
                users.append({
                    'name': row['full_name'], 'code': row['employee_code'], 'section': row['section'],
                    'time': format_db_datetime(row['created_at']),
                    'static_result': "-"  # Giá trị mặc định khi ở tab User
                })
        return jsonify({'success': True, 'data': users})
    except Exception as e:
        return jsonify({'success': False, 'message': f'Lỗi: {str(e)}'})

# ĐÃ SỬA ROUTE NÀY
@app.route('/api/search_checkins', methods=['POST'])
def search_checkins():
    try:
        data = request.json
        emp_code = data.get('emp_code', '').strip()
        time_range = data.get('time_range', '').strip()
        
        if not time_range or '~' not in time_range:
            return jsonify({'success': False, 'message': 'Khoảng thởi gian không hợp lệ'})
            
        from_d, to_d = [x.strip() for x in time_range.split('~')]
        if datetime.strptime(from_d, "%Y-%m-%d") > datetime.strptime(to_d, "%Y-%m-%d"):
            return jsonify({'success': False, 'message': 'Ngày bắt đầu không được lớn hơn ngày kết thúc'})
            
        with get_db_cursor() as cursor:
            # THÊM KETQUA_TEST VÀO CÂU SELECT
            if emp_code:
                query = """
                    SELECT full_name, employee_code, section, scan_time, ketqua_test 
                    FROM scan_logs 
                    WHERE employee_code = ? AND scan_time >= ? AND scan_time <= ? 
                    ORDER BY scan_time DESC
                """
                cursor.execute(query, (emp_code, from_d + " 00:00:00", to_d + " 23:59:59"))
            else:
                query = """
                    SELECT full_name, employee_code, section, scan_time, ketqua_test 
                    FROM scan_logs 
                    WHERE scan_time >= ? AND scan_time <= ? 
                    ORDER BY scan_time DESC
                """
                cursor.execute(query, (from_d + " 00:00:00", to_d + " 23:59:59"))
                
            rows = cursor.fetchall()
            
            # MAP THÊM KEY static_result
            checkins = []
            for row in rows:
                checkins.append({
                    'name': row['full_name'], 
                    'code': row['employee_code'], 
                    'section': row['section'], 
                    'time': format_db_datetime(row['scan_time']),
                    'static_result': row['ketqua_test'] if row['ketqua_test'] else "N/A" # Lấy kết quả tĩnh điện
                })
            
        if not checkins:
            return jsonify({'success': False, 'message': 'Không tìm thấy dữ liệu'})
        return jsonify({'success': True, 'data': checkins})
    except Exception as e:
        return jsonify({'success': False, 'message': f'Lỗi: {str(e)}'})


def compute_kpi_data(payload):
    today = datetime.now().date()
    default_from_date = today - timedelta(days=90)

    from_date = parse_iso_date(payload.get('from_date'), default_from_date)
    to_date = parse_iso_date(payload.get('to_date'), today)
    section = str(payload.get('section', '')).strip()
    emp_code = str(payload.get('emp_code', '')).strip()
    period = str(payload.get('period', 'day')).strip().lower()

    if from_date > to_date:
        raise ValueError('Ngày bắt đầu không được lớn hơn ngày kết thúc')

    if period not in ('day', 'week', 'month'):
        period = 'day'

    employee_info = None
    if emp_code:
        employee_info = get_employee_info(emp_code)
        if not employee_info:
            raise ValueError('Không tìm thấy nhân viên theo mã đã nhập')

    cutoff_minutes = 7 * 60
    employee_payload = None
    if employee_info:
        employee_payload = {
            'employee_code': employee_info['emp_code'],
            'full_name': employee_info['name'],
            'section': employee_info['section']
        }
    else:
        employee_payload = {
            'employee_code': None,
            'full_name': None,
            'section': None
        }

    from_dt = f"{from_date.strftime('%Y-%m-%d')} 00:00:00"
    to_dt = f"{to_date.strftime('%Y-%m-%d')} 23:59:59"
    where_clause = "scan_time >= ? AND scan_time <= ?"
    params = [from_dt, to_dt]
    if emp_code:
        where_clause += " AND employee_code = ?"
        params.append(emp_code)
    if section:
        where_clause += " AND section = ?"
        params.append(section)

    checkout_minutes = 17 * 60
    hour_expr = "TO_CHAR(scan_time, 'HH24')"

    with get_db_cursor() as cursor:
        cursor.execute("SELECT DISTINCT section FROM employees ORDER BY section")
        sections = [row['section'] for row in cursor.fetchall() if row['section']]

        if section:
            cursor.execute("SELECT COUNT(*) AS total FROM employees WHERE section = ?", (section,))
        elif emp_code:
            cursor.execute("SELECT COUNT(*) AS total FROM employees WHERE employee_code = ?", (emp_code,))
        else:
            cursor.execute("SELECT COUNT(*) AS total FROM employees")
        employee_count = int(cursor.fetchone()['total'])

        cursor.execute(f"SELECT COUNT(*) AS total FROM scan_logs WHERE {where_clause}", tuple(params))
        total_checkins = int(cursor.fetchone()['total'])

        daily_scan_query = f"""
            SELECT employee_code, full_name, section, DATE(scan_time) AS scan_date,
                   MIN(scan_time) AS first_scan,
                   MAX(scan_time) AS last_scan,
                   COUNT(*) AS scan_count
            FROM scan_logs
            WHERE {where_clause}
            GROUP BY employee_code, full_name, section, DATE(scan_time)
        """
        cursor.execute(daily_scan_query, tuple(params))
        daily_scan_rows = cursor.fetchall()

        employee_checkin_query = f"""
            SELECT employee_code, full_name, section, COUNT(*) AS checkin_count
            FROM scan_logs
            WHERE {where_clause}
            GROUP BY employee_code, full_name, section
            ORDER BY checkin_count DESC, full_name ASC
            LIMIT 10
        """
        cursor.execute(employee_checkin_query, tuple(params))
        top_employee_rows = cursor.fetchall()

        section_checkin_query = f"""
            SELECT section, COUNT(*) AS checkin_count
            FROM scan_logs
            WHERE {where_clause}
            GROUP BY section
            ORDER BY checkin_count DESC, section ASC
        """
        cursor.execute(section_checkin_query, tuple(params))
        section_rows = cursor.fetchall()

        hour_query = f"""
            SELECT {hour_expr} AS hour_slot, COUNT(*) AS total
            FROM scan_logs
            WHERE {where_clause}
            GROUP BY hour_slot
            ORDER BY hour_slot
        """
        cursor.execute(hour_query, tuple(params))
        hour_rows = cursor.fetchall()

    period_stats = {}
    employee_day_stats = {}
    month_present_person_days = {}
    on_time_day_count = 0
    full_attendance_days = 0
    total_late_days = 0
    total_early_leave_days = 0

    for row in daily_scan_rows:
        first_scan_dt = parse_db_datetime(row['first_scan'])
        last_scan_dt = parse_db_datetime(row['last_scan'])
        scan_date_obj = parse_iso_date(row['scan_date'], from_date)
        if first_scan_dt is None or last_scan_dt is None:
            continue

        first_minutes = first_scan_dt.hour * 60 + first_scan_dt.minute
        last_minutes = last_scan_dt.hour * 60 + last_scan_dt.minute
        scan_count = int(row['scan_count'])

        if scan_count <= 0:
            continue

        # Mốc 12:00 để phân biệt có vào làm thật hay chỉ quét lẻ giữa ngày
        noon_minutes = 12 * 60

        # Có vào làm thực sự: lần quét đầu trước hoặc đúng 12:00
        has_real_work_start = first_minutes <= noon_minutes

        # Đủ ngày công: phải vô trước/đúng 07:00 và ra sau/đúng 17:00
        has_full_day = first_minutes <= cutoff_minutes and last_minutes >= checkout_minutes

        # Đi trễ: lần quét đầu sau 07:00
        is_late = first_minutes > cutoff_minutes

        # Về sớm: có vào làm trước 12:00, có ít nhất 2 lần quét, nhưng lần cuối trước 17:00
        # 08:00 + 16:00 => đi trễ + về sớm
        # 13:00 + 13:08 => đi trễ, KHÔNG tính về sớm
        is_early_leave = has_real_work_start and scan_count >= 2 and last_minutes < checkout_minutes
        if has_full_day:
            full_attendance_days += 1

        if not is_late and has_full_day:
            on_time_day_count += 1

        if is_late:
            total_late_days += 1
        if is_early_leave:
            total_early_leave_days += 1

        bucket = period_bucket_label(scan_date_obj, period)
        if bucket not in period_stats:
         period_stats[bucket] = {'on_time': 0, 'total': 0}

        # Tổng ngày có scan, kể cả trễ/về sớm/thiếu checkout
        period_stats[bucket]['total'] += 1

        # Đúng giờ chỉ khi đủ công và không đi trễ
        if has_full_day and not is_late:
            period_stats[bucket]['on_time'] += 1

        emp_code = row['employee_code']
        if emp_code not in employee_day_stats:
            employee_day_stats[emp_code] = {
                'employee_code': emp_code,
                'full_name': row['full_name'],
                'section': row['section'],
                'total_days': 0,
                'on_time_days': 0,
                'late_days': 0,
                'early_leave_days': 0
            }
        employee_day_stats[emp_code]['total_days'] += 1
        if has_full_day and not is_late:
            employee_day_stats[emp_code]['on_time_days'] += 1
        if is_late:
            employee_day_stats[emp_code]['late_days'] += 1
        if is_early_leave:
            employee_day_stats[emp_code]['early_leave_days'] += 1

        month_label = scan_date_obj.strftime('%Y-%m')
        month_present_person_days[month_label] = month_present_person_days.get(month_label, 0) + 1

    if period == 'day':
        sorted_period_labels = sorted(period_stats.keys())
    elif period == 'week':
        sorted_period_labels = sorted(period_stats.keys(), key=lambda x: (int(x.split('-W')[0]), int(x.split('-W')[1])))
    else:
        sorted_period_labels = sorted(period_stats.keys())

    on_time_rate_labels = []
    on_time_rate_values = []
    for label in sorted_period_labels:
        total = period_stats[label]['total']
        on_time = period_stats[label]['on_time']
        rate = (on_time / total * 100.0) if total else 0.0
        on_time_rate_labels.append(label)
        on_time_rate_values.append(round(rate, 2))

    total_scan_days = len(daily_scan_rows)
    overall_on_time_rate = round((on_time_day_count / total_scan_days * 100.0), 2) if total_scan_days else 0.0
    
    top_late = []
    for emp in employee_day_stats.values():
        if emp['late_days'] <= 0:
            continue
        late_rate = (emp['late_days'] / emp['total_days'] * 100.0) if emp['total_days'] else 0.0
        top_late.append({
            'employee_code': emp['employee_code'],
            'full_name': emp['full_name'],
            'section': emp['section'],
            'late_days': emp['late_days'],
            'total_days': emp['total_days'],
            'late_rate': round(late_rate, 2)
        })
    top_late.sort(key=lambda x: (-x['late_days'], -x['total_days'], x['employee_code']))
    top_late = top_late[:10]

    top_early_leave = []
    for emp in employee_day_stats.values():
        if emp['early_leave_days'] <= 0:
            continue
        early_leave_rate = (emp['early_leave_days'] / emp['total_days'] * 100.0) if emp['total_days'] else 0.0
        top_early_leave.append({
            'employee_code': emp['employee_code'],
            'full_name': emp['full_name'],
            'section': emp['section'],
            'early_leave_days': emp['early_leave_days'],
            'total_days': emp['total_days'],
            'early_leave_rate': round(early_leave_rate, 2)
        })
    top_early_leave.sort(key=lambda x: (-x['early_leave_days'], -x['total_days'], x['employee_code']))
    top_early_leave = top_early_leave[:10]

    month_labels = get_month_labels(from_date, to_date)
    monthly_attendance_rate = []
    for month_label in month_labels:
        year, month = [int(x) for x in month_label.split('-')]
        workdays = count_weekdays_in_month(year, month)
        expected_person_days = employee_count * workdays
        present_person_days = month_present_person_days.get(month_label, 0)
        attendance_rate = (present_person_days / expected_person_days * 100.0) if expected_person_days else 0.0
        monthly_attendance_rate.append(round(attendance_rate, 2))

    hourly_trend_map = {f"{h:02d}": 0 for h in range(24)}
    for row in hour_rows:
        hour_slot = row['hour_slot']
        if hour_slot in hourly_trend_map:
            hourly_trend_map[hour_slot] = int(row['total'])
    hourly_labels = [f"{h:02d}:00" for h in range(24)]
    hourly_values = [hourly_trend_map[f"{h:02d}"] for h in range(24)]

    return {
        'success': True,
        'filters': {
            'from_date': from_date.strftime('%Y-%m-%d'),
            'to_date': to_date.strftime('%Y-%m-%d'),
            'section': section,
            'emp_code': emp_code,
            'period': period,
            'sections': sections,
            'employee': employee_payload
        },
        'summary': {
            'total_checkins': total_checkins,
            'employee_count': employee_count,
            'attendance_days': full_attendance_days,
            'on_time_rate': overall_on_time_rate,
            'late_days': total_late_days,
            'early_leave_days': total_early_leave_days,
            'employee': employee_payload
        },
        'charts': {
            'on_time_rate': {
                'labels': on_time_rate_labels,
                'values': on_time_rate_values
            },
            'monthly_attendance_rate': {
                'labels': month_labels,
                'values': monthly_attendance_rate
            },
            'hourly_trend': {
                'labels': hourly_labels,
                'values': hourly_values
            }
        },
        'tables': {
            'top_checkins_by_employee': [
                {
                    'employee_code': row['employee_code'],
                    'full_name': row['full_name'],
                    'section': row['section'],
                    'checkin_count': int(row['checkin_count']),
                    'on_time_days': int(employee_day_stats.get(row['employee_code'], {}).get('on_time_days', 0)),
                    'late_days': int(employee_day_stats.get(row['employee_code'], {}).get('late_days', 0)),
                    'early_leave_days': int(employee_day_stats.get(row['employee_code'], {}).get('early_leave_days', 0))
                }
                for row in top_employee_rows
            ],
            'checkins_by_section': [
                {
                    'section': row['section'] or 'N/A',
                    'checkin_count': int(row['checkin_count'])
                }
                for row in section_rows
            ],
            'top_late_employees': top_late,
            'top_early_leave_employees': top_early_leave
        }
    }


# --- Chatbot nghiệp vụ chấm công PRO ---
def normalize_vi_text(text):
    """Bỏ dấu tiếng Việt + chuẩn hóa khoảng trắng để bắt intent ổn định hơn."""
    text = str(text or '').lower().strip()
    text = unicodedata.normalize('NFD', text)
    text = ''.join(ch for ch in text if unicodedata.category(ch) != 'Mn')
    text = text.replace('đ', 'd')
    text = re.sub(r'[^a-z0-9/\-\s:]', ' ', text)
    return re.sub(r'\s+', ' ', text).strip()


def month_range(target_date):
    first_day = date(target_date.year, target_date.month, 1)
    if target_date.month == 12:
        next_month = date(target_date.year + 1, 1, 1)
    else:
        next_month = date(target_date.year, target_date.month + 1, 1)
    return first_day, min(target_date, next_month - timedelta(days=1))


def full_month_range(year, month):
    first_day = date(year, month, 1)
    if month == 12:
        next_month = date(year + 1, 1, 1)
    else:
        next_month = date(year, month + 1, 1)
    return first_day, next_month - timedelta(days=1)


def previous_month_range(today):
    first_this_month = date(today.year, today.month, 1)
    last_prev_month = first_this_month - timedelta(days=1)
    return date(last_prev_month.year, last_prev_month.month, 1), last_prev_month


def previous_week_range(today):
    start_this_week = today - timedelta(days=today.weekday())
    start_prev_week = start_this_week - timedelta(days=7)
    return start_prev_week, start_prev_week + timedelta(days=6)


def safe_make_date(year, month, day):
    try:
        return date(int(year), int(month), int(day))
    except Exception:
        return None


def extract_date_tokens(raw_text):
    """Lấy các ngày cụ thể trong câu: yyyy-mm-dd, dd/mm/yyyy, dd/mm, dd-mm."""
    raw_text = str(raw_text or '')
    today = datetime.now().date()
    results = []

    # yyyy-mm-dd
    for match in re.finditer(r'\b(20\d{2})-(\d{1,2})-(\d{1,2})\b', raw_text):
        y, m, d = match.groups()
        target = safe_make_date(y, m, d)
        if target:
            results.append((match.start(), target))

    # dd/mm[/yyyy] hoặc dd-mm-yyyy; nếu thiếu năm thì lấy năm hiện tại.
    for match in re.finditer(r'\b(\d{1,2})[/-](\d{1,2})(?:[/-](20\d{2}))?\b', raw_text):
        d, m, y = match.groups()
        # Tránh bắt lại yyyy-mm-dd theo kiểu 2026-06.
        if len(d) == 4:
            continue
        target = safe_make_date(y or today.year, m, d)
        if target:
            results.append((match.start(), target))

    results.sort(key=lambda item: item[0])
    # Loại trùng ngày nhưng giữ thứ tự xuất hiện.
    unique = []
    seen = set()
    for _, target in results:
        if target not in seen:
            unique.append(target)
            seen.add(target)
    return unique


def extract_chatbot_date_range(message, default_period='today'):
    """Hiểu mốc thời gian tốt hơn: hôm nay/hôm qua/hôm kia, tuần này/trước, tháng này/trước/tháng 6, từ ngày đến ngày."""
    raw_text = str(message or '')
    text = normalize_vi_text(raw_text)
    today = datetime.now().date()

    # Khoảng từ ngày A đến ngày B: "từ 1/6 đến 10/6", "01/06 - 10/06/2026".
    date_tokens = extract_date_tokens(raw_text)
    has_range_word = any(key in text for key in ('tu ', 'den ', 'toi ', '->')) or '-' in raw_text
    if len(date_tokens) >= 2 and has_range_word:
        start, end = date_tokens[0], date_tokens[1]
        if start > end:
            start, end = end, start
        return start, end, f'từ {start.strftime("%d/%m/%Y")} đến {end.strftime("%d/%m/%Y")}'

    if any(key in text for key in ('hom kia', 'bua kia')):
        target = today - timedelta(days=2)
        return target, target, 'hôm kia'

    if any(key in text for key in ('hom qua', 'bua qua')):
        target = today - timedelta(days=1)
        return target, target, 'hôm qua'

    if 'tuan truoc' in text:
        start, end = previous_week_range(today)
        return start, end, f'tuần trước ({start.strftime("%d/%m/%Y")} - {end.strftime("%d/%m/%Y")})'

    if 'tuan nay' in text:
        start = today - timedelta(days=today.weekday())
        return start, today, f'tuần này ({start.strftime("%d/%m/%Y")} - {today.strftime("%d/%m/%Y")})'

    if 'thang truoc' in text:
        start, end = previous_month_range(today)
        return start, end, f'tháng trước ({start.strftime("%d/%m/%Y")} - {end.strftime("%d/%m/%Y")})'

    if 'thang nay' in text:
        start, end = month_range(today)
        return start, end, f'tháng này ({start.strftime("%d/%m/%Y")} - {end.strftime("%d/%m/%Y")})'

    # "tháng 6", "tháng 6/2026", "thang 06-2026".
    month_match = re.search(r'\bthang\s+(\d{1,2})(?:[/-](20\d{2}))?\b', text)
    if month_match:
        month = int(month_match.group(1))
        year = int(month_match.group(2) or today.year)
        if 1 <= month <= 12:
            start, end = full_month_range(year, month)
            if year == today.year and month == today.month:
                end = min(end, today)
            return start, end, f'tháng {month:02d}/{year} ({start.strftime("%d/%m/%Y")} - {end.strftime("%d/%m/%Y")})'

    # Một ngày cụ thể.
    if len(date_tokens) == 1:
        target = date_tokens[0]
        return target, target, target.strftime('%d/%m/%Y')

    if any(key in text for key in ('hom nay', 'ngay nay')) or re.search(r'\bnay\b', text):
        return today, today, 'hôm nay'

    if default_period == 'week':
        start = today - timedelta(days=today.weekday())
        return start, today, f'tuần này ({start.strftime("%d/%m/%Y")} - {today.strftime("%d/%m/%Y")})'

    if default_period == 'month':
        start, end = month_range(today)
        return start, end, f'tháng này ({start.strftime("%d/%m/%Y")} - {end.strftime("%d/%m/%Y")})'

    return today, today, 'hôm nay'


def get_workdays_between(from_date, to_date):
    days = []
    cursor_day = from_date
    while cursor_day <= to_date:
        if cursor_day.weekday() < 5:
            days.append(cursor_day)
        cursor_day += timedelta(days=1)
    return days


def extract_section_filter(message):
    """Nếu câu hỏi có nhắc đúng tên section hiện có thì tự lọc theo section đó."""
    text = normalize_vi_text(message)
    try:
        with get_db_cursor() as cursor:
            cursor.execute("SELECT DISTINCT section FROM employees WHERE section IS NOT NULL AND section <> '' ORDER BY section")
            sections = [row['section'] for row in cursor.fetchall()]
    except Exception:
        return ''

    for section in sections:
        section_norm = normalize_vi_text(section)
        if section_norm and re.search(rf'(^|\W){re.escape(section_norm)}($|\W)', text):
            return section
    return ''


CHATBOT_STOP_TOKENS = {
    'co', 'khong', 'ko', 'k', 'kh', 'la', 'cua', 'cho', 'trong', 'ngay', 'di', 'vao', 'ra',
    'tre', 'som', 've', 'vang', 'nghi', 'lam', 'hom', 'nay', 'qua', 'kia', 'thang', 'tuan',
    'kpi', 'du', 'cong', 'dung', 'gio', 'ai', 'bao', 'nhieu', 'may', 'moi', 'top', 'nhan',
    'vien', 'bo', 'phan', 'danh', 'sach', 'kiem', 'tra', 'thong', 'ke', 'tu', 'den', 'toi'
}


def extract_message_name_tokens(message):
    text = normalize_vi_text(message)
    return [t for t in re.findall(r'[a-z0-9]+', text) if t not in CHATBOT_STOP_TOKENS and len(t) >= 2]


def find_employee_in_message(message):
    """Tìm nhân viên được nhắc bằng mã NV, họ tên đầy đủ, tên thiếu dấu hoặc gần đúng."""
    raw_message = str(message or '')
    text = normalize_vi_text(raw_message)
    try:
        with get_db_cursor() as cursor:
            cursor.execute("SELECT employee_code, full_name, section FROM employees ORDER BY full_name")
            employees = [dict(row) for row in cursor.fetchall()]
    except Exception:
        return {'status': 'error', 'employee': None, 'matches': []}

    # 1) Mã nhân viên là duy nhất.
    for emp in employees:
        code = str(emp.get('employee_code') or '').strip()
        if code and re.search(rf'(^|\D){re.escape(code)}($|\D)', raw_message):
            return {'status': 'found', 'employee': emp, 'matches': [emp], 'confidence': 1.0}

    # 2) Họ tên đầy đủ, có hoặc không dấu.
    exact_matches = []
    for emp in employees:
        name_norm = normalize_vi_text(emp.get('full_name') or '')
        if name_norm and re.search(rf'(^|\W){re.escape(name_norm)}($|\W)', text):
            exact_matches.append(emp)
    if len(exact_matches) == 1:
        return {'status': 'found', 'employee': exact_matches[0], 'matches': exact_matches, 'confidence': 0.98}
    if len(exact_matches) > 1:
        return {'status': 'ambiguous', 'employee': None, 'matches': exact_matches, 'confidence': 0.9}

    # 3) Khớp token tên. Ví dụ: "long vinh", "nguyen vinh".
    message_tokens = set(extract_message_name_tokens(message))
    scored = []
    for emp in employees:
        name_norm = normalize_vi_text(emp.get('full_name') or '')
        name_tokens = [t for t in re.findall(r'[a-z0-9]+', name_norm) if t not in CHATBOT_STOP_TOKENS and len(t) >= 2]
        if not name_tokens:
            continue
        matched_tokens = [t for t in name_tokens if t in message_tokens]
        if len(name_tokens) >= 2 and len(matched_tokens) >= 2:
            last_name_bonus = 1 if name_tokens[-1] in message_tokens else 0
            coverage = len(matched_tokens) / max(len(name_tokens), 1)
            scored.append((len(matched_tokens), last_name_bonus, coverage, emp))

    if scored:
        scored.sort(key=lambda item: (-item[0], -item[1], -item[2], str(item[3].get('employee_code') or '')))
        best = scored[0]
        matches = [item[3] for item in scored if item[0] == best[0] and item[1] == best[1]]
        if len(matches) == 1:
            return {'status': 'found', 'employee': matches[0], 'matches': matches, 'confidence': min(0.95, 0.65 + best[2] * 0.3)}
        return {'status': 'ambiguous', 'employee': None, 'matches': matches[:10], 'confidence': 0.65}

    # 4) Fuzzy nhẹ cho trường hợp gõ sai 1-2 ký tự, chỉ dùng khi câu còn lại giống tên rõ ràng.
    candidate_phrase = ' '.join(extract_message_name_tokens(message))
    if len(candidate_phrase) >= 5:
        fuzzy = []
        for emp in employees:
            name_norm = normalize_vi_text(emp.get('full_name') or '')
            ratio = difflib.SequenceMatcher(None, candidate_phrase, name_norm).ratio()
            if ratio >= 0.72:
                fuzzy.append((ratio, emp))
        fuzzy.sort(key=lambda item: (-item[0], str(item[1].get('employee_code') or '')))
        if fuzzy:
            best_ratio = fuzzy[0][0]
            matches = [emp for ratio, emp in fuzzy if abs(ratio - best_ratio) < 0.03]
            if len(matches) == 1:
                return {'status': 'found', 'employee': matches[0], 'matches': matches, 'confidence': round(best_ratio, 2)}
            return {'status': 'ambiguous', 'employee': None, 'matches': matches[:10], 'confidence': round(best_ratio, 2)}

    return {'status': 'not_found', 'employee': None, 'matches': [], 'confidence': 0.0}


def extract_metric_flags(message):
    text = normalize_vi_text(message)
    return {
        'absent': any(key in text for key in ('vang', 'nghi', 'khong di lam', 'ko di lam', 'khong co mat', 'ko co mat')),
        'late': any(key in text for key in ('di tre', 'vao tre', 'tre', 'muon')),
        # Trong project hiện tại "đi sớm" đang được hiểu theo nghiệp vụ là về sớm/early leave.
        'early_leave': any(key in text for key in ('ve som', 'di som', 'ra som', 'som')),
        'full_day': any(key in text for key in ('du cong', 'du ngay cong', 'cong ngay', 'du gio')),
        'on_time': any(key in text for key in ('dung gio', 'khong tre', 'ko tre', 'on time')),
        'present': any(key in text for key in ('co mat', 'di lam', 'co di lam', 'da quet', 'quyet mat', 'quet mat')),
        'top': any(key in text for key in ('top', 'nhieu nhat', 'ai', 'danh sach', 'liet ke')),
        'count': any(key in text for key in ('bao nhieu', 'may ngay', 'mấy ngày', 'may luot', 'so ngay', 'tong')),
        'help': any(key in text for key in ('help', 'huong dan', 'hoi gi', 'cau hoi mau'))
    }


def detect_chatbot_intent(message, employee_match=None):
    flags = extract_metric_flags(message)
    text = normalize_vi_text(message)
    if flags['help']:
        return {'intent': 'help', 'confidence': 0.99, 'metrics': flags}
    if employee_match and employee_match.get('status') in ('found', 'ambiguous'):
        return {'intent': 'employee_detail', 'confidence': employee_match.get('confidence', 0.9), 'metrics': flags}
    if flags['absent']:
        return {'intent': 'absence_query', 'confidence': 0.92, 'metrics': flags}
    if any(flags[k] for k in ('late', 'early_leave', 'full_day', 'on_time', 'present')) or 'kpi' in text:
        return {'intent': 'kpi_query', 'confidence': 0.88, 'metrics': flags}
    return {'intent': 'unknown', 'confidence': 0.3, 'metrics': flags}


def daily_status_from_scan(first_scan_dt, last_scan_dt, scan_count):
    cutoff_minutes = 7 * 60
    checkout_minutes = 17 * 60
    noon_minutes = 12 * 60
    first_minutes = first_scan_dt.hour * 60 + first_scan_dt.minute
    last_minutes = last_scan_dt.hour * 60 + last_scan_dt.minute
    has_real_work_start = first_minutes <= noon_minutes
    has_full_day = first_minutes <= cutoff_minutes and last_minutes >= checkout_minutes
    is_late = first_minutes > cutoff_minutes
    is_early_leave = has_real_work_start and scan_count >= 2 and last_minutes < checkout_minutes
    is_on_time = has_full_day and not is_late
    return {
        'is_late': is_late,
        'is_early_leave': is_early_leave,
        'has_full_day': has_full_day,
        'is_on_time': is_on_time
    }


def query_employee_attendance_detail(emp_code, from_date, to_date):
    """Tính chi tiết đi trễ/về sớm/đủ công/vắng cho một nhân viên."""
    from_dt = f'{from_date.strftime("%Y-%m-%d")} 00:00:00'
    to_dt = f'{to_date.strftime("%Y-%m-%d")} 23:59:59'

    with get_db_cursor() as cursor:
        cursor.execute(
            "SELECT employee_code, full_name, section FROM employees WHERE employee_code = ?",
            (emp_code,)
        )
        emp = cursor.fetchone()
        if not emp:
            raise ValueError('Không tìm thấy nhân viên này')

        cursor.execute(
            """
            SELECT DATE(scan_time) AS scan_date,
                   MIN(scan_time) AS first_scan,
                   MAX(scan_time) AS last_scan,
                   COUNT(*) AS scan_count
            FROM scan_logs
            WHERE employee_code = ? AND scan_time >= ? AND scan_time <= ?
            GROUP BY DATE(scan_time)
            ORDER BY DATE(scan_time)
            """,
            (emp_code, from_dt, to_dt)
        )
        scan_rows = cursor.fetchall()

    workdays = get_workdays_between(from_date, to_date)
    present_days = set()
    daily_rows = []

    for row in scan_rows:
        scan_day = parse_iso_date(row['scan_date'], from_date)
        first_scan_dt = parse_db_datetime(row['first_scan'])
        last_scan_dt = parse_db_datetime(row['last_scan'])
        scan_count = int(row['scan_count'] or 0)
        if not first_scan_dt or not last_scan_dt or scan_count <= 0:
            continue

        present_days.add(scan_day)
        status = daily_status_from_scan(first_scan_dt, last_scan_dt, scan_count)
        daily_rows.append({
            'scan_date': scan_day,
            'first_scan': first_scan_dt.strftime('%H:%M'),
            'last_scan': last_scan_dt.strftime('%H:%M'),
            'scan_count': scan_count,
            **status
        })

    absent_dates = [day for day in workdays if day not in present_days]
    late_rows = [row for row in daily_rows if row['is_late']]
    early_rows = [row for row in daily_rows if row['is_early_leave']]
    full_day_rows = [row for row in daily_rows if row['has_full_day']]
    on_time_rows = [row for row in daily_rows if row['is_on_time']]

    return {
        'employee': dict(emp),
        'workday_count': len(workdays),
        'present_days': len(present_days),
        'absent_dates': absent_dates,
        'late_rows': late_rows,
        'early_rows': early_rows,
        'full_day_rows': full_day_rows,
        'on_time_rows': on_time_rows,
        'daily_rows': daily_rows
    }


def format_day_list(days_or_rows, limit=8):
    parts = []
    for item in days_or_rows[:limit]:
        if isinstance(item, dict):
            day = item['scan_date'].strftime('%d/%m')
            parts.append(f'{day} ({item["first_scan"]}-{item["last_scan"]})')
        else:
            parts.append(item.strftime('%d/%m'))
    if len(days_or_rows) > limit:
        parts.append(f'... +{len(days_or_rows) - limit} ngày')
    return ', '.join(parts) if parts else 'không có'


def build_employee_chat_answer(message, employee):
    flags = extract_metric_flags(message)
    default_period = 'today' if any(key in normalize_vi_text(message) for key in ('hom nay', 'ngay nay')) or re.search(r'\bnay\b', normalize_vi_text(message)) else 'month'
    from_date, to_date, label = extract_chatbot_date_range(message, default_period=default_period)
    emp_code = str(employee.get('employee_code') or '').strip()
    data = query_employee_attendance_detail(emp_code, from_date, to_date)
    emp = data['employee']

    lines = [f'📌 {emp["employee_code"]} - {emp["full_name"]} ({emp["section"]}) trong {label}:']

    metric_count = sum(1 for k in ('late', 'early_leave', 'absent', 'full_day', 'on_time', 'present') if flags.get(k))

    if flags['late'] and metric_count == 1:
        if data['late_rows']:
            lines.append(f'- Có đi trễ: {len(data["late_rows"])} ngày.')
            lines.append(f'- Ngày trễ: {format_day_list(data["late_rows"])}')
        else:
            lines.append('- Không có ngày đi trễ.')
        lines.append(f'- Đủ công: {len(data["full_day_rows"])} ngày / có quét {data["present_days"]} ngày.')
        return '\n'.join(lines)

    if flags['early_leave'] and metric_count == 1:
        if data['early_rows']:
            lines.append(f'- Có về sớm: {len(data["early_rows"])} ngày.')
            lines.append(f'- Ngày về sớm: {format_day_list(data["early_rows"])}')
        else:
            lines.append('- Không có ngày về sớm.')
        lines.append(f'- Đủ công: {len(data["full_day_rows"])} ngày / có quét {data["present_days"]} ngày.')
        return '\n'.join(lines)

    if flags['absent'] and metric_count == 1:
        if data['absent_dates']:
            lines.append(f'- Có vắng: {len(data["absent_dates"])} ngày.')
            lines.append(f'- Ngày vắng: {format_day_list(data["absent_dates"])}')
        else:
            lines.append('- Không vắng trong các ngày làm việc của phạm vi này.')
        return '\n'.join(lines)

    if flags['full_day'] and metric_count == 1:
        lines.append(f'- Đủ công: {len(data["full_day_rows"])} ngày / {data["workday_count"]} ngày làm việc.')
        if data['full_day_rows']:
            lines.append(f'- Ngày đủ công: {format_day_list(data["full_day_rows"])}')
        return '\n'.join(lines)

    if flags['on_time'] and metric_count == 1:
        lines.append(f'- Đúng giờ/đủ ngày công: {len(data["on_time_rows"])} ngày.')
        if data['on_time_rows']:
            lines.append(f'- Ngày đúng giờ: {format_day_list(data["on_time_rows"])}')
        return '\n'.join(lines)

    lines.append(f'- Có quét mặt: {data["present_days"]} ngày / {data["workday_count"]} ngày làm việc.')
    lines.append(f'- Đi trễ: {len(data["late_rows"])} ngày.')
    if data['late_rows']:
        lines.append(f'  Ngày trễ: {format_day_list(data["late_rows"])}')
    lines.append(f'- Về sớm: {len(data["early_rows"])} ngày.')
    if data['early_rows']:
        lines.append(f'  Ngày về sớm: {format_day_list(data["early_rows"])}')
    lines.append(f'- Đủ công: {len(data["full_day_rows"])} ngày.')
    lines.append(f'- Vắng: {len(data["absent_dates"])} ngày.')
    if data['absent_dates']:
        lines.append(f'  Ngày vắng: {format_day_list(data["absent_dates"])}')
    on_time_rate = round(len(data['on_time_rows']) / data['present_days'] * 100.0, 2) if data['present_days'] else 0.0
    lines.append(f'- Tỷ lệ đúng giờ theo ngày có quét: {on_time_rate}%')
    return '\n'.join(lines)


def build_ambiguous_employee_answer(matches):
    lines = ['Mình thấy có nhiều nhân viên gần giống tên bạn nhập, bạn ghi rõ mã hoặc họ tên đầy đủ hơn nha:']
    for emp in matches[:8]:
        lines.append(f'- {emp["employee_code"]} - {emp["full_name"]} ({emp["section"]})')
    return '\n'.join(lines)


def query_absent_employees(from_date, to_date, section=''):
    employee_where = ''
    employee_params = []
    log_where = 'scan_time >= ? AND scan_time <= ?'
    log_params = [f'{from_date.strftime("%Y-%m-%d")} 00:00:00', f'{to_date.strftime("%Y-%m-%d")} 23:59:59']

    if section:
        employee_where = 'WHERE section = ?'
        employee_params.append(section)
        log_where += ' AND section = ?'
        log_params.append(section)

    with get_db_cursor() as cursor:
        cursor.execute(
            f"SELECT employee_code, full_name, section FROM employees {employee_where} ORDER BY section, employee_code",
            tuple(employee_params)
        )
        employees = cursor.fetchall()

        cursor.execute(
            f"""
            SELECT employee_code, DATE(scan_time) AS scan_date
            FROM scan_logs
            WHERE {log_where}
            GROUP BY employee_code, DATE(scan_time)
            """,
            tuple(log_params)
        )
        scan_rows = cursor.fetchall()

    present = set()
    for row in scan_rows:
        scan_day = parse_iso_date(row['scan_date'], from_date)
        present.add((row['employee_code'], scan_day))

    workdays = get_workdays_between(from_date, to_date)
    absent_stats = []
    for emp in employees:
        missing_days = [day for day in workdays if (emp['employee_code'], day) not in present]
        if missing_days:
            absent_stats.append({
                'employee_code': emp['employee_code'],
                'full_name': emp['full_name'],
                'section': emp['section'],
                'absent_days': len(missing_days),
                'dates': [day.strftime('%d/%m') for day in missing_days[:10]]
            })

    absent_stats.sort(key=lambda x: (-x['absent_days'], x['section'], x['employee_code']))
    return {
        'employee_count': len(employees),
        'workday_count': len(workdays),
        'total_absent_person_days': sum(item['absent_days'] for item in absent_stats),
        'absent_employees': absent_stats
    }


def build_absent_answer(message):
    from_date, to_date, label = extract_chatbot_date_range(message, default_period='today')
    section = extract_section_filter(message)
    data = query_absent_employees(from_date, to_date, section)
    section_text = f' ở bộ phận {section}' if section else ''

    if data['workday_count'] == 0:
        return f'{label.capitalize()} không nằm trong ngày làm việc nên chưa tính vắng.'

    absent = data['absent_employees']
    if from_date == to_date:
        if not absent:
            return f'{label.capitalize()}{section_text}: không có nhân viên vắng. Tổng nhân viên theo phạm vi: {data["employee_count"]}.'
        lines = [f'{label.capitalize()}{section_text} có {len(absent)} nhân viên vắng / {data["employee_count"]} nhân viên:']
        for item in absent[:15]:
            lines.append(f'- {item["employee_code"]} - {item["full_name"]} ({item["section"]})')
        if len(absent) > 15:
            lines.append(f'... còn {len(absent) - 15} người nữa.')
        return '\n'.join(lines)

    if not absent:
        return f'{label.capitalize()}{section_text}: không có lượt vắng trong {data["workday_count"]} ngày làm việc.'

    lines = [
        f'{label.capitalize()}{section_text}: có {data["total_absent_person_days"]} lượt vắng trong {data["workday_count"]} ngày làm việc.',
        'Top nhân viên vắng nhiều:'
    ]
    for item in absent[:10]:
        lines.append(f'- {item["employee_code"]} - {item["full_name"]}: {item["absent_days"]} ngày ({", ".join(item["dates"])})')
    return '\n'.join(lines)


def query_metric_employees(metric, from_date, to_date, section=''):
    """Trả danh sách nhân viên theo metric: late/early_leave/full_day/on_time/present."""
    from_dt = f'{from_date.strftime("%Y-%m-%d")} 00:00:00'
    to_dt = f'{to_date.strftime("%Y-%m-%d")} 23:59:59'
    where = 'scan_time >= ? AND scan_time <= ?'
    params = [from_dt, to_dt]
    if section:
        where += ' AND section = ?'
        params.append(section)

    with get_db_cursor() as cursor:
        cursor.execute(
            f"""
            SELECT employee_code, full_name, section, DATE(scan_time) AS scan_date,
                   MIN(scan_time) AS first_scan,
                   MAX(scan_time) AS last_scan,
                   COUNT(*) AS scan_count
            FROM scan_logs
            WHERE {where}
            GROUP BY employee_code, full_name, section, DATE(scan_time)
            ORDER BY DATE(scan_time), section, employee_code
            """,
            tuple(params)
        )
        rows = cursor.fetchall()

    stats = {}
    for row in rows:
        first_scan_dt = parse_db_datetime(row['first_scan'])
        last_scan_dt = parse_db_datetime(row['last_scan'])
        scan_count = int(row['scan_count'] or 0)
        if not first_scan_dt or not last_scan_dt or scan_count <= 0:
            continue
        status = daily_status_from_scan(first_scan_dt, last_scan_dt, scan_count)
        ok = False
        if metric == 'late':
            ok = status['is_late']
        elif metric == 'early_leave':
            ok = status['is_early_leave']
        elif metric == 'full_day':
            ok = status['has_full_day']
        elif metric == 'on_time':
            ok = status['is_on_time']
        elif metric == 'present':
            ok = True
        if not ok:
            continue
        code = row['employee_code']
        item = stats.setdefault(code, {
            'employee_code': code,
            'full_name': row['full_name'],
            'section': row['section'],
            'days': 0,
            'dates': []
        })
        item['days'] += 1
        item['dates'].append(f"{parse_iso_date(row['scan_date'], from_date).strftime('%d/%m')} ({first_scan_dt.strftime('%H:%M')}-{last_scan_dt.strftime('%H:%M')})")

    result = list(stats.values())
    result.sort(key=lambda x: (-x['days'], x['section'], x['employee_code']))
    return result


def metric_label(metric):
    return {
        'late': 'đi trễ',
        'early_leave': 'về sớm',
        'full_day': 'đủ công',
        'on_time': 'đúng giờ',
        'present': 'có quét mặt'
    }.get(metric, metric)


def build_metric_list_answer(metric, message, from_date, to_date, label, section=''):
    section_text = f' - bộ phận {section}' if section else ''
    rows = query_metric_employees(metric, from_date, to_date, section)
    title = metric_label(metric)
    if not rows:
        return f'{label.capitalize()}{section_text}: không có nhân viên {title}.'

    total = sum(item['days'] for item in rows)
    if from_date == to_date:
        lines = [f'{label.capitalize()}{section_text}: có {len(rows)} nhân viên {title}:']
    else:
        lines = [f'{label.capitalize()}{section_text}: có {total} lượt/ngày {title}. Top nhân viên:']

    for item in rows[:12]:
        suffix = '' if from_date == to_date else f' - {item["days"]} ngày'
        date_hint = f' ({", ".join(item["dates"][:4])})' if from_date != to_date else f' ({item["dates"][0]})'
        lines.append(f'- {item["employee_code"]} - {item["full_name"]} ({item["section"]}){suffix}{date_hint}')
    if len(rows) > 12:
        lines.append(f'... còn {len(rows) - 12} người nữa.')
    return '\n'.join(lines)


def build_kpi_chat_answer(message):
    flags = extract_metric_flags(message)
    text = normalize_vi_text(message)
    default_period = 'today' if any(key in text for key in ('hom nay', 'ngay nay')) or re.search(r'\bnay\b', text) else 'month'
    from_date, to_date, label = extract_chatbot_date_range(message, default_period=default_period)
    section = extract_section_filter(message)

    # Nếu hỏi "ai/danh sách/top" theo một metric cụ thể, trả danh sách người thay vì chỉ tổng số.
    requested_metrics = []
    if flags['late']:
        requested_metrics.append('late')
    if flags['early_leave']:
        requested_metrics.append('early_leave')
    if flags['full_day']:
        requested_metrics.append('full_day')
    if flags['on_time']:
        requested_metrics.append('on_time')
    if flags['present'] and not requested_metrics:
        requested_metrics.append('present')

    if flags['top'] and len(requested_metrics) == 1:
        return build_metric_list_answer(requested_metrics[0], message, from_date, to_date, label, section)

    # Với câu hỏi trong ngày kiểu "hôm nay ai đi trễ", vẫn trả danh sách.
    if from_date == to_date and len(requested_metrics) == 1 and any(key in text for key in ('ai', 'danh sach', 'liet ke')):
        return build_metric_list_answer(requested_metrics[0], message, from_date, to_date, label, section)

    data = compute_kpi_data({
        'from_date': from_date.strftime('%Y-%m-%d'),
        'to_date': to_date.strftime('%Y-%m-%d'),
        'section': section,
        'period': 'day' if from_date == to_date else 'month'
    })
    summary = data['summary']
    section_text = f' - bộ phận {section}' if section else ''
    lines = [f'📊 KPI {label}{section_text}:']

    if flags['late'] and not flags['early_leave']:
        lines.append(f'- Số ngày/lượt đi trễ: {summary["late_days"]}')
    elif flags['early_leave'] and not flags['late']:
        lines.append(f'- Số ngày/lượt về sớm: {summary["early_leave_days"]}')
    else:
        lines.append(f'- Số ngày/lượt đi trễ: {summary["late_days"]}')
        lines.append(f'- Số ngày/lượt về sớm: {summary["early_leave_days"]}')

    lines.append(f'- Đủ công: {summary["attendance_days"]}')
    lines.append(f'- Tỷ lệ đúng giờ: {summary["on_time_rate"]}%')

    if flags['top'] or flags['late']:
        top_late = data['tables'].get('top_late_employees', [])[:5]
        if top_late:
            lines.append('Top đi trễ:')
            for item in top_late:
                lines.append(f'- {item["employee_code"]} - {item["full_name"]}: {item["late_days"]} ngày')

    if flags['top'] or flags['early_leave']:
        top_early = data['tables'].get('top_early_leave_employees', [])[:5]
        if top_early:
            lines.append('Top về sớm:')
            for item in top_early:
                lines.append(f'- {item["employee_code"]} - {item["full_name"]}: {item["early_leave_days"]} ngày')

    return '\n'.join(lines)


def build_help_answer():
    return (
        'Bạn có thể hỏi theo ngôn ngữ tự nhiên, ví dụ:\n'
        '- Hôm nay ai vắng?\n'
        '- Hôm nay ai đi trễ?\n'
        '- Tuần này bộ phận WH ai về sớm?\n'
        '- Tháng này đi trễ bao nhiêu, về sớm bao nhiêu?\n'
        '- Top đi trễ tháng này là ai?\n'
        '- Nguyễn Long Vinh có đi trễ không?\n'
        '- 0121002581 từ 01/06 đến 10/06 có vắng không?\n'
        '- Tháng 6/2026 bộ phận IT đủ công bao nhiêu?'
    )


def chatbot_meta(message, intent_info, employee_match=None):
    flags = intent_info.get('metrics', {})
    try:
        default_period = 'month' if intent_info.get('intent') in ('employee_detail', 'kpi_query') else 'today'
        from_date, to_date, label = extract_chatbot_date_range(message, default_period=default_period)
    except Exception:
        label = ''
    section = extract_section_filter(message)
    metrics = []
    for key, name in [('absent', 'vắng'), ('late', 'đi trễ'), ('early_leave', 'về sớm'), ('full_day', 'đủ công'), ('on_time', 'đúng giờ'), ('present', 'có mặt')]:
        if flags.get(key):
            metrics.append(name)
    return {
        'intent': intent_info.get('intent'),
        'confidence': round(float(intent_info.get('confidence', 0)), 2),
        'time': label,
        'section': section,
        'employee': employee_match.get('employee') if employee_match and employee_match.get('status') == 'found' else None,
        'metrics': metrics
    }


def build_general_chat_answer(message):
    employee_match = find_employee_in_message(message)
    intent_info = detect_chatbot_intent(message, employee_match)
    intent = intent_info['intent']

    if intent == 'help':
        return build_help_answer(), chatbot_meta(message, intent_info, employee_match)

    if employee_match['status'] == 'found':
        return build_employee_chat_answer(message, employee_match['employee']), chatbot_meta(message, intent_info, employee_match)
    if employee_match['status'] == 'ambiguous':
        return build_ambiguous_employee_answer(employee_match['matches']), chatbot_meta(message, intent_info, employee_match)

    if intent == 'absence_query':
        return build_absent_answer(message), chatbot_meta(message, intent_info, employee_match)
    if intent == 'kpi_query':
        return build_kpi_chat_answer(message), chatbot_meta(message, intent_info, employee_match)

    answer = (
        'Mình chưa hiểu câu hỏi này. Bạn thử hỏi theo dạng: "hôm nay ai vắng", '
        '"hôm nay ai đi trễ", "tháng này đi trễ bao nhiêu", hoặc '
        '"Nguyễn Long Vinh có đi trễ không".'
    )
    return answer, chatbot_meta(message, intent_info, employee_match)


@app.route('/api/chatbot', methods=['POST'])
def attendance_chatbot():
    try:
        payload = request.get_json(silent=True) or {}
        message = str(payload.get('message', '')).strip()
        if not message:
            return jsonify({'success': False, 'message': 'Bạn chưa nhập câu hỏi'}), 400
        answer, meta = build_general_chat_answer(message)
        return jsonify({'success': True, 'answer': answer, 'meta': meta})
    except ValueError as ve:
        return jsonify({'success': False, 'message': str(ve)}), 400
    except Exception as e:
        return jsonify({'success': False, 'message': f'Lỗi chatbot: {str(e)}'}), 500


@app.route('/api/kpi_summary', methods=['POST'])
def kpi_summary():
    try:
        payload = request.get_json(silent=True) or {}
        return jsonify(compute_kpi_data(payload))
    except ValueError as ve:
        return jsonify({'success': False, 'message': str(ve)}), 400
    except Exception as e:
        return jsonify({'success': False, 'message': f'Lỗi KPI: {str(e)}'})


@app.route('/api/kpi_export', methods=['POST'])
def kpi_export():
    try:
        payload = request.get_json(silent=True) or {}
        export_format = str(payload.get('format', 'xlsx')).strip().lower()
        kpi_data = compute_kpi_data(payload)

        rows = kpi_data['tables']['top_checkins_by_employee']
        if not rows:
            log_audit('EXPORT_KPI', 'failed', 'empty dataset')
            return jsonify({'success': False, 'message': 'Không có dữ liệu để export'}), 400

        df = pd.DataFrame(rows)
        if not df.empty:
            df = df.rename(columns={
                'employee_code': 'Emp.Code',
                'full_name': 'Full Name',
                'section': 'Section',
                'checkin_count': 'Check-in Count',
                'on_time_days': 'On-time Days',
                'late_days': 'Late Days',
                'early_leave_days': 'Early Leave Days'
            })
        file_stamp = datetime.now().strftime('%Y%m%d_%H%M%S')

        if export_format == 'csv':
            log_audit('EXPORT_KPI', 'success', 'format=csv')
            content = df.to_csv(index=False).encode('utf-8-sig')
            return Response(
                content,
                mimetype='text/csv',
                headers={'Content-Disposition': f'attachment; filename=kpi_report_{file_stamp}.csv'}
            )

        if export_format == 'xlsx':
            log_audit('EXPORT_KPI', 'success', 'format=xlsx')
            output = BytesIO()
            with pd.ExcelWriter(output, engine='openpyxl') as writer:
                df.to_excel(writer, index=False, sheet_name='TopCheckins')
                pd.DataFrame(kpi_data['tables']['checkins_by_section']).to_excel(writer, index=False, sheet_name='BySection')
                pd.DataFrame(kpi_data['tables']['top_late_employees']).to_excel(writer, index=False, sheet_name='TopLate')
                pd.DataFrame(kpi_data['tables']['top_early_leave_employees']).to_excel(writer, index=False, sheet_name='TopEarlyLeave')
            output.seek(0)
            return Response(
                output.getvalue(),
                mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                headers={'Content-Disposition': f'attachment; filename=kpi_report_{file_stamp}.xlsx'}
            )

        if export_format == 'pdf':
            if reportlab_canvas is None or A4 is None:
                log_audit('EXPORT_KPI', 'error', 'missing reportlab')
                return jsonify({'success': False, 'message': 'Thiếu thư viện reportlab để export PDF'}), 500

            output = BytesIO()
            pdf = reportlab_canvas.Canvas(output, pagesize=A4)
            width, height = A4
            y = height - 40

            pdf.setFont('Helvetica-Bold', 14)
            pdf.drawString(40, y, 'CamCheck KPI Report')
            y -= 24

            pdf.setFont('Helvetica', 10)
            pdf.drawString(40, y, f"Generated at: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
            y -= 20
            pdf.drawString(40, y, f"Total check-ins: {kpi_data['summary']['total_checkins']}")
            y -= 16
            pdf.drawString(40, y, f"On-time rate: {kpi_data['summary']['on_time_rate']}%")
            y -= 16
            pdf.drawString(40, y, f"Late days: {kpi_data['summary']['late_days']}")
            y -= 16
            pdf.drawString(40, y, f"Early leave days: {kpi_data['summary']['early_leave_days']}")
            y -= 24

            pdf.setFont('Helvetica-Bold', 11)
            pdf.drawString(40, y, 'Top Check-ins by Employee')
            y -= 18
            pdf.setFont('Helvetica', 9)

            for item in rows[:20]:
                line = (
                    f"{item['employee_code']} | {item['full_name']} | {item['section']} | {item['checkin_count']} | "
                    f"on:{item.get('on_time_days', 0)} late:{item.get('late_days', 0)} early:{item.get('early_leave_days', 0)}"
                )
                pdf.drawString(40, y, line[:120])
                y -= 14
                if y < 40:
                    pdf.showPage()
                    y = height - 40
                    pdf.setFont('Helvetica', 9)

            y -= 10
            pdf.setFont('Helvetica-Bold', 11)
            pdf.drawString(40, y, 'Top Early Leave by Employee')
            y -= 18
            pdf.setFont('Helvetica', 9)

            for item in kpi_data['tables']['top_early_leave_employees'][:20]:
                line = f"{item['employee_code']} | {item['full_name']} | {item['section']} | {item['early_leave_days']}"
                pdf.drawString(40, y, line[:120])
                y -= 14
                if y < 40:
                    pdf.showPage()
                    y = height - 40
                    pdf.setFont('Helvetica', 9)

            pdf.save()
            log_audit('EXPORT_KPI', 'success', 'format=pdf')
            output.seek(0)
            return Response(
                output.getvalue(),
                mimetype='application/pdf',
                headers={'Content-Disposition': f'attachment; filename=kpi_report_{file_stamp}.pdf'}
            )

        return jsonify({'success': False, 'message': 'Format không hỗ trợ. Dùng csv/xlsx/pdf'}), 400
    except ValueError as ve:
        log_audit('EXPORT_KPI', 'failed', str(ve))
        return jsonify({'success': False, 'message': str(ve)}), 400
    except Exception as e:
        log_audit('EXPORT_KPI', 'error', str(e))
        return jsonify({'success': False, 'message': f'Lỗi export KPI: {str(e)}'}), 500

@app.route('/api/delete_employees', methods=['POST'])
def delete_employees():
    try:
        emp_codes = request.json.get('emp_codes', [])
        if not emp_codes:
            return jsonify({'success': False, 'message': 'Vui lòng chọn nhân viên để xóa'})

        normalized_codes = [str(code).strip() for code in emp_codes if str(code).strip()]
        if not normalized_codes:
            return jsonify({'success': False, 'message': 'Danh sách mã nhân viên không hợp lệ'})
            
        with get_db_cursor(commit=True) as cursor:
            placeholders = ','.join(['?' for _ in normalized_codes])
            cursor.execute(f"DELETE FROM scan_logs WHERE employee_code IN ({placeholders})", normalized_codes)
            # Create placeholders for IN clause
            cursor.execute(f"DELETE FROM employees WHERE employee_code IN ({placeholders})", normalized_codes)
            deleted_count = cursor.rowcount

        with last_scan_times_lock:
            for code in normalized_codes:
                last_scan_times.pop(code, None)
                
        load_known_faces()
        log_audit('DELETE_EMPLOYEES', 'success', f'deleted={deleted_count}; codes={"|".join(normalized_codes)}')
        return jsonify({'success': True, 'message': f'Đã xóa {deleted_count} nhân viên. với mã: {", ".join(normalized_codes)} '})
    except Exception as e:
        log_audit('DELETE_EMPLOYEES', 'error', str(e))
        return jsonify({'success': False, 'message': f'Lỗi: {str(e)}'})

def update_result_latest(result):
    try:
        with get_db_cursor(commit=True) as cursor:
            cursor.execute("""
                UPDATE scan_logs
                SET ketqua_test = ?
                WHERE scan_time = (
                    SELECT scan_time
                    FROM scan_logs
                    ORDER BY scan_time DESC
                    LIMIT 1
                )
            """, (result,))
        return True
    except Exception as e:
        print(f"Lỗi DB: {e}")
        return False


def get_static_csv_path():
    today = datetime.now().strftime("%Y%m%d")
    return fr"\\192.168.145.7\ftpin\ITF\FG465_{today}.csv"


def get_static_file_signature(file_path):
    stat = os.stat(file_path)
    return int(stat.st_size), int(stat.st_mtime)


def parse_resistance(raw_value):
    return float(str(raw_value).replace(">", "").replace("M", "").strip())


def read_latest_static_metrics(file_path):
    df = pd.read_csv(
        file_path,
        usecols=["Left foot (Resistance)", "Right foot (Resistance)", "Comprehensive result"]
    )
    if df.empty:
        raise ValueError("Không có dữ liệu trong file tĩnh điện")

    last_row = df.iloc[-1]
    left = parse_resistance(last_row["Left foot (Resistance)"])
    right = parse_resistance(last_row["Right foot (Resistance)"])
    result = str(last_row["Comprehensive result"]).strip().upper()
    return left, right, result


def countdown_7s():
    for i in range(7, 0, -1):
        print(f"Đếm ngược: {i}", flush=True)
        time.sleep(1)
    print("Hết thời gian!", flush=True)


@app.route('/api/check_static')
def check_static():
    try:
        file_path = get_static_csv_path()
        signature_before = get_static_file_signature(file_path)
        countdown_7s()
        signature_after = get_static_file_signature(file_path)

        if signature_after != signature_before:
            _, _, result = read_latest_static_metrics(file_path)
            update_result_latest(result)
            return jsonify({'pass': result == 'PASS', 'message': result})
        else:
            return jsonify({'pass': None, 'message': 'Vui lòng kiểm tra lại độ tĩnh điện'})
    except Exception as e:
        return jsonify({'pass': None, 'message': f'Lỗi: {str(e)}'})

def print_startup_info():
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(('10.255.255.255', 1))
        IP = s.getsockname()[0]
    except Exception:
        IP = '127.0.0.1'
    finally:
        s.close()
        
    print("\n" + "="*50)
    print(" 🚀 SERVER IS RUNNING (OPTIMIZED)!")
    print(f" 📍 Local: http://127.0.0.1:5000")
    print(f" 🌐 Network: http://{IP}:5000")
    print("="*50 + "\n")

if __name__ == '__main__':
    init_auth_table_and_default_user()
    load_known_faces()
    print_startup_info()
    app.run(host='0.0.0.0', port=5000, debug=False, threaded=True)