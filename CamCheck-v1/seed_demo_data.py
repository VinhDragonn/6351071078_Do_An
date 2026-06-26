#!/usr/bin/env python3
"""Seed demo employees and attendance history for KPI/dashboard demos.

Usage examples:
  python seed_demo_data.py
  python seed_demo_data.py --employees 40 --days 240
  python seed_demo_data.py --employees 30 --days 180 --seed 2026
"""

import argparse
import json
import random
from datetime import datetime, timedelta

import numpy as np
import psycopg2
from psycopg2.extras import RealDictCursor

POSTGRES_DSN = "postgresql://postgres:123456@localhost:5432/postgres"

FIRST_NAMES = [
    "An", "Binh", "Cuong", "Duc", "Hai", "Hung", "Khanh", "Lam", "Long", "Minh",
    "Nam", "Phu", "Quang", "Son", "Thai", "Tuan", "Viet", "Vy", "Yen", "Trang",
]

LAST_NAMES = [
    "Le", "Nguyen", "Tran", "Pham", "Hoang", "Vo", "Dang", "Do", "Bui", "Duong",
]

SECTIONS = ["FA", "SMT", "QA", "HR", "IT", "WH", "PROD-A", "PROD-B"]

ATTENDANCE_PROFILES = [
    ("on_time", 0.25),
    ("late", 0.30),
    ("early_leave", 0.25),
    ("mixed", 0.20),
]


def random_full_name(rng: random.Random) -> str:
    return f"{rng.choice(LAST_NAMES)} {rng.choice(FIRST_NAMES)} {rng.choice(FIRST_NAMES)}"


def random_face_encoding(np_rng: np.random.Generator) -> str:
    # Keep a valid 128-length float vector; this is demo data, not a real face template.
    vec = np_rng.normal(0.0, 1.0, 128)
    vec = vec / np.linalg.norm(vec)
    return json.dumps(vec.astype(float).tolist())


def build_employee_code(base: int, index: int) -> str:
    return f"{base + index:010d}"


def choose_profile(rng: random.Random) -> str:
    pick = rng.random()
    cumulative = 0.0
    for profile, weight in ATTENDANCE_PROFILES:
        cumulative += weight
        if pick <= cumulative:
            return profile
    return ATTENDANCE_PROFILES[-1][0]


def generate_attendance_rows(
    employee_code: str,
    full_name: str,
    section: str,
    days: int,
    rng: random.Random,
) -> list[tuple]:
    today = datetime.now().date()
    start_date = today - timedelta(days=days)

    profile = choose_profile(rng)
    attendance_probability = {
        "on_time": rng.uniform(0.88, 0.97),
        "late": rng.uniform(0.82, 0.94),
        "early_leave": rng.uniform(0.80, 0.93),
        "mixed": rng.uniform(0.84, 0.96),
    }[profile]

    rows: list[tuple] = []
    day = start_date
    while day <= today:
        # Monday-Friday only.
        if day.weekday() < 5 and rng.random() <= attendance_probability:
            if profile == "on_time":
                first_minutes = 6 * 60 + rng.randint(45, 59)
                last_minutes = 17 * 60 + rng.randint(0, 25)
            elif profile == "late":
                first_minutes = 7 * 60 + rng.randint(5, 55)
                last_minutes = 17 * 60 + rng.randint(0, 35)
            elif profile == "early_leave":
                first_minutes = 6 * 60 + rng.randint(50, 59)
                last_minutes = 16 * 60 + rng.randint(0, 45)
            else:
                if rng.random() < 0.5:
                    first_minutes = 6 * 60 + rng.randint(45, 59)
                    last_minutes = 16 * 60 + rng.randint(15, 55)
                else:
                    first_minutes = 7 * 60 + rng.randint(5, 50)
                    last_minutes = 17 * 60 + rng.randint(0, 25)

            first_scan = datetime(day.year, day.month, day.day, first_minutes // 60, first_minutes % 60, rng.randint(0, 59))
            rows.append((employee_code, full_name, section, first_scan))

            # Optional additional scans to mimic lunch/out-in or final pass.
            extra_count = rng.choices([0, 1, 2], weights=[0.20, 0.50, 0.30], k=1)[0]
            for _ in range(extra_count):
                if extra_count == 1:
                    scan_time = datetime(day.year, day.month, day.day, last_minutes // 60, last_minutes % 60, rng.randint(0, 59))
                    rows.append((employee_code, full_name, section, scan_time))
                else:
                    lunch_out = first_scan + timedelta(hours=3, minutes=rng.randint(0, 35))
                    lunch_back = lunch_out + timedelta(minutes=rng.randint(35, 80))
                    if lunch_out.date() == day:
                        rows.append((employee_code, full_name, section, lunch_out))
                    if lunch_back.date() == day:
                        rows.append((employee_code, full_name, section, lunch_back))
                    final_scan = datetime(day.year, day.month, day.day, last_minutes // 60, last_minutes % 60, rng.randint(0, 59))
                    rows.append((employee_code, full_name, section, final_scan))
        day += timedelta(days=1)

    return rows


def create_schema(cur) -> None:
    cur.execute(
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
    cur.execute(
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
    cur.execute(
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
    cur.execute(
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


def reset_demo_tables(cur, clear_users: bool = False) -> None:
    if clear_users:
        cur.execute("TRUNCATE TABLE scan_logs, employees, app_audit_logs, app_users RESTART IDENTITY CASCADE")
    else:
        cur.execute("TRUNCATE TABLE scan_logs, employees, app_audit_logs RESTART IDENTITY CASCADE")


def seed_demo_data(employee_count: int, days: int, seed: int, reset: bool, clear_users: bool) -> None:
    rng = random.Random(seed)
    np_rng = np.random.default_rng(seed)

    conn = psycopg2.connect(POSTGRES_DSN, cursor_factory=RealDictCursor)
    cur = conn.cursor()

    create_schema(cur)

    if reset:
        reset_demo_tables(cur, clear_users=clear_users)

    cur.execute("SELECT COUNT(*) AS total FROM employees")
    existing_employees = int(cur.fetchone()["total"])

    cur.execute("SELECT employee_code FROM employees")
    used_codes = {row["employee_code"] for row in cur.fetchall()}

    cur.execute("SELECT MAX(CAST(employee_code AS INTEGER)) AS max_code FROM employees")
    row = cur.fetchone()
    max_code = int(row["max_code"]) if row and row["max_code"] else 121002581
    next_code = max(max_code + 1, 121003000)

    employees_to_add = []
    idx = 0
    while len(employees_to_add) < employee_count:
        code = build_employee_code(next_code, idx)
        idx += 1
        if code in used_codes:
            continue
        employees_to_add.append((
            code,
            random_full_name(rng),
            rng.choice(SECTIONS),
            random_face_encoding(np_rng),
            None,
            datetime.now() - timedelta(days=rng.randint(1, max(days, 30))),
        ))

    cur.executemany(
        """
        INSERT INTO employees (employee_code, full_name, section, face_encoding, photo_data, created_at)
        VALUES (%s, %s, %s, %s, %s, %s)
        """,
        employees_to_add,
    )

    attendance_rows: list[tuple] = []
    for code, full_name, section, *_ in employees_to_add:
        attendance_rows.extend(generate_attendance_rows(code, full_name, section, days, rng))

    cur.executemany(
        """
        INSERT INTO scan_logs (employee_code, full_name, section, scan_time)
        VALUES (%s, %s, %s, %s)
        """,
        attendance_rows,
    )

    conn.commit()

    cur.execute("SELECT COUNT(*) AS total FROM employees")
    total_employees = int(cur.fetchone()["total"])
    cur.execute("SELECT COUNT(*) AS total FROM scan_logs")
    total_logs = int(cur.fetchone()["total"])

    conn.close()

    print(
        json.dumps(
            {
                "added_employees": len(employees_to_add),
                "added_scan_logs": len(attendance_rows),
                "employees_before": existing_employees,
                "employees_after": total_employees,
                "scan_logs_after": total_logs,
                "reset": reset,
            },
            ensure_ascii=True,
        )
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed CamCheck demo data for KPI presentation")
    parser.add_argument("--employees", type=int, default=39, help="How many new demo employees to create")
    parser.add_argument("--days", type=int, default=210, help="How many historical days of attendance to generate")
    parser.add_argument("--seed", type=int, default=20260427, help="Random seed for repeatable datasets")
    parser.add_argument("--reset", action="store_true", help="Delete existing employees, scan logs, and audit logs before seeding")
    parser.add_argument("--clear-users", action="store_true", help="Also delete app_users before seeding")
    args = parser.parse_args()

    if args.employees <= 0:
        raise SystemExit("--employees must be > 0")
    if args.days < 30:
        raise SystemExit("--days must be >= 30")

    seed_demo_data(
        employee_count=args.employees,
        days=args.days,
        seed=args.seed,
        reset=args.reset,
        clear_users=args.clear_users,
    )


if __name__ == "__main__":
    main()
