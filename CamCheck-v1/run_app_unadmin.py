# -*- coding: utf-8 -*-
import subprocess
import time
import threading
import os
import sys
import socket
import webbrowser
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
APP_PY = os.path.join(BASE_DIR, "app.py")
HAKKO_PATH  = r"C:\Program Files (x86)\HAKKO Electrostatic Management System\HAKKOElectrostaticManagementSystem.exe"
CHROME_PATH = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
WEB_URL     = "http://192.168.100.219:5000"
LOG_PATH    = os.path.join(BASE_DIR, "startup.log")
LOCK_PORT   = 53991


def log(msg):
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(f"[{stamp}] {msg}\n")
    except Exception:
        pass


def is_port_open(host, port):
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(1.0)
    try:
        return sock.connect_ex((host, port)) == 0
    finally:
        sock.close()


def wait_for_port(host, port, timeout_seconds=8.0):
    start = time.time()
    while time.time() - start < timeout_seconds:
        if is_port_open(host, port):
            return True
        time.sleep(0.2)
    return is_port_open(host, port)


# Khóa singleton: chỉ cho 1 instance run_app_unadmin.py chạy
singleton = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
try:
    singleton.bind(("127.0.0.1", LOCK_PORT))
except OSError:
    log("Another launcher instance is already running. Exit.")
    sys.exit(0)

# -------------------
# 1. Chờ máy khởi động ổn định
# -------------------
time.sleep(2)

# -------------------
# 2. Khởi động Flask web server (chạy ngầm, không hiện cửa sổ)
# -------------------
python_exe = sys.executable
flask_proc = None

if not is_port_open("127.0.0.1", 5000):
    flask_proc = subprocess.Popen(
        [python_exe, APP_PY],
        cwd=BASE_DIR,
        creationflags=subprocess.CREATE_NO_WINDOW
    )
    log(f"Flask server starting (PID: {flask_proc.pid})")
else:
    log("Port 5000 is already listening. Skip starting new Flask process.")

# Chờ Flask sẵn sàng trước khi mở browser
if wait_for_port("127.0.0.1", 5000, timeout_seconds=8.0):
    log("Web port 5000 is ready.")
else:
    log("Web port 5000 is not ready yet. Continue startup.")

# -------------------
# 3. Mở HAKKO app
# -------------------
if os.path.exists(HAKKO_PATH):
    try:
        subprocess.Popen(HAKKO_PATH)
        log("HAKKO started.")
        time.sleep(1)
    except Exception as e:
        log(f"HAKKO start failed: {e}")
else:
    log("HAKKO executable not found. Skip start.")

# -------------------
# 4. Luôn giữ HAKKO chạy ngầm — không cho hiện lên đè web
# -------------------
try:
    import pygetwindow as gw
except Exception:
    gw = None

def keep_hakko_minimized():
    while True:
        if gw is None:
            time.sleep(5)
            continue
        try:
            for w in gw.getWindowsWithTitle("HAKKO"):
                if not w.isMinimized:
                    w.minimize()
        except Exception:
            pass
        time.sleep(2)

threading.Thread(target=keep_hakko_minimized, daemon=True).start()

# -------------------
# 5. Mở Chrome Kiosk — chỉ nhân viên thấy web, không có thanh điều hướng
# -------------------
try:
    if os.path.exists(CHROME_PATH):
        subprocess.Popen([
            CHROME_PATH,
            "--kiosk",
            "--new-window",
            "--no-first-run",
            "--disable-infobars",
            "--disable-session-crashed-bubble",
            "--disable-translate",
            WEB_URL
        ])
        log("Chrome kiosk launched.")
    else:
        webbrowser.open(WEB_URL)
        log("Chrome path not found. Opened default browser.")
except Exception as e:
    log(f"Open browser failed: {e}")

# -------------------
# 6. Giữ script chạy, tự restart Flask nếu bị crash
# -------------------
while True:
    time.sleep(5)
    if flask_proc is not None and flask_proc.poll() is not None:
        log("Flask process stopped. Restarting...")
        flask_proc = None

    if flask_proc is None and not is_port_open("127.0.0.1", 5000):
        flask_proc = subprocess.Popen(
            [python_exe, APP_PY],
            cwd=BASE_DIR,
            creationflags=subprocess.CREATE_NO_WINDOW
        )
        log(f"Flask server restarted (PID: {flask_proc.pid})")