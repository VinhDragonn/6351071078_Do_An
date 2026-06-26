import argparse
import os
import sqlite3
from pathlib import Path

import cv2
import numpy as np
import psycopg2


def ensure_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


def largest_box(boxes):
    return max(boxes, key=lambda b: b[2] * b[3])


def crop_with_margin(image: np.ndarray, box, margin_ratio: float = 0.35) -> np.ndarray:
    x, y, w, h = box
    ih, iw = image.shape[:2]

    mx = int(w * margin_ratio)
    my = int(h * margin_ratio)

    x1 = max(0, x - mx)
    y1 = max(0, y - my)
    x2 = min(iw, x + w + mx)
    y2 = min(ih, y + h + my)

    return image[y1:y2, x1:x2]


def augment_variants(face_bgr: np.ndarray):
    variants = [
        ("base", face_bgr),
        ("bright", cv2.convertScaleAbs(face_bgr, alpha=1.05, beta=10)),
        ("dark", cv2.convertScaleAbs(face_bgr, alpha=0.95, beta=-10)),
    ]

    h, w = face_bgr.shape[:2]
    center = (w / 2.0, h / 2.0)
    for angle_name, angle in [("rotm4", -4), ("rotp4", 4)]:
        m = cv2.getRotationMatrix2D(center, angle, 1.0)
        rot = cv2.warpAffine(
            face_bgr,
            m,
            (w, h),
            flags=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_REFLECT,
        )
        variants.append((angle_name, rot))

    return variants


def parse_args():
    parser = argparse.ArgumentParser(description="Build face evaluation dataset from employees.photo_data")
    parser.add_argument("--backend", choices=["sqlite", "postgres"], default="sqlite")
    parser.add_argument("--db", default="camcheck.db", help="Path to SQLite database (when backend=sqlite)")
    parser.add_argument(
        "--postgres-dsn",
        default=os.environ.get("POSTGRES_DSN", "postgresql://postgres:123456@localhost:5432/postgres"),
        help="PostgreSQL DSN (when backend=postgres)",
    )
    parser.add_argument("--out", default="tests/face_eval_data", help="Output labeled dataset folder")
    parser.add_argument("--size", type=int, default=256, help="Output face crop size")
    return parser.parse_args()


def load_rows_from_sqlite(db_path: str):
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    cur.execute("SELECT employee_code, photo_data FROM employees WHERE photo_data IS NOT NULL")
    rows = cur.fetchall()
    conn.close()
    return rows


def load_rows_from_postgres(dsn: str):
    conn = psycopg2.connect(dsn)
    cur = conn.cursor()
    cur.execute("SELECT employee_code, photo_data FROM employees WHERE photo_data IS NOT NULL")
    rows = cur.fetchall()
    conn.close()
    return rows


def main() -> int:
    args = parse_args()
    out_dir = Path(args.out)
    ensure_dir(out_dir)

    cascade = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    if cascade.empty():
        print("ERROR: could not load OpenCV Haar cascade")
        return 1

    if args.backend == "sqlite":
        rows = load_rows_from_sqlite(args.db)
    else:
        rows = load_rows_from_postgres(args.postgres_dsn)

    total = 0
    exported_people = 0
    failed_decode = 0
    failed_detect = 0

    for emp_code, photo_data in rows:
        total += 1
        if not photo_data:
            continue

        nparr = np.frombuffer(photo_data, np.uint8)
        image = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
        if image is None:
            failed_decode += 1
            continue

        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        faces = cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=4, minSize=(50, 50))
        if len(faces) == 0:
            failed_detect += 1
            continue

        face_box = largest_box(faces)
        crop = crop_with_margin(image, face_box, margin_ratio=0.35)
        if crop.size == 0:
            failed_detect += 1
            continue

        crop = cv2.resize(crop, (args.size, args.size), interpolation=cv2.INTER_LINEAR)
        person_dir = out_dir / str(emp_code)
        ensure_dir(person_dir)

        for name, var_img in augment_variants(crop):
            cv2.imwrite(str(person_dir / f"{name}.jpg"), var_img)

        exported_people += 1

    print("=== Dataset Build Summary ===")
    print(f"backend: {args.backend}")
    print(f"rows_with_photo_data: {len(rows)}")
    print(f"exported_people: {exported_people}")
    print(f"failed_decode: {failed_decode}")
    print(f"failed_face_detect: {failed_detect}")
    print(f"output_dir: {out_dir}")

    return 0 if exported_people >= 2 else 1


if __name__ == "__main__":
    raise SystemExit(main())
