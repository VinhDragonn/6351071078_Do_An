import argparse
import json
import math
import os
from dataclasses import dataclass
from itertools import combinations
from typing import Dict, List, Tuple

import cv2
import face_recognition
import numpy as np


SUPPORTED_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}


@dataclass
class PairDistances:
    genuine: np.ndarray
    impostor: np.ndarray


def find_image_files(folder: str) -> List[str]:
    files: List[str] = []
    for name in os.listdir(folder):
        path = os.path.join(folder, name)
        if not os.path.isfile(path):
            continue
        _, ext = os.path.splitext(name.lower())
        if ext in SUPPORTED_EXTS:
            files.append(path)
    files.sort()
    return files


def largest_face_location(face_locations: List[Tuple[int, int, int, int]]) -> Tuple[int, int, int, int]:
    # Use the largest detected face when multiple people appear in one image.
    def area(box: Tuple[int, int, int, int]) -> int:
        top, right, bottom, left = box
        return max(0, bottom - top) * max(0, right - left)

    return max(face_locations, key=area)


def extract_embedding(image_path: str) -> np.ndarray | None:
    image = cv2.imread(image_path)
    if image is None:
        return None

    rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
    face_locations = face_recognition.face_locations(rgb)
    if len(face_locations) == 0:
        return None

    face_box = largest_face_location(face_locations)
    encodings = face_recognition.face_encodings(rgb, [face_box])
    if len(encodings) == 0:
        return None
    return np.array(encodings[0], dtype=np.float64)


def load_embeddings(data_dir: str, min_images_per_person: int) -> Dict[str, List[np.ndarray]]:
    people_embeddings: Dict[str, List[np.ndarray]] = {}
    if not os.path.isdir(data_dir):
        raise FileNotFoundError(f"Data directory does not exist: {data_dir}")

    person_dirs = [
        name for name in os.listdir(data_dir)
        if os.path.isdir(os.path.join(data_dir, name))
    ]
    person_dirs.sort()

    for person in person_dirs:
        person_path = os.path.join(data_dir, person)
        images = find_image_files(person_path)
        if len(images) < min_images_per_person:
            continue

        embeddings: List[np.ndarray] = []
        for image_path in images:
            emb = extract_embedding(image_path)
            if emb is not None and emb.size == 128:
                embeddings.append(emb)

        if len(embeddings) >= min_images_per_person:
            people_embeddings[person] = embeddings

    return people_embeddings


def build_pair_distances(
    people_embeddings: Dict[str, List[np.ndarray]],
    max_impostor_pairs: int,
    rng: np.random.Generator,
) -> PairDistances:
    genuine: List[float] = []
    for person, embs in people_embeddings.items():
        if len(embs) < 2:
            continue
        for i, j in combinations(range(len(embs)), 2):
            d = np.linalg.norm(embs[i] - embs[j])
            genuine.append(float(d))

    impostor: List[float] = []
    people = sorted(people_embeddings.keys())
    candidate_pairs: List[Tuple[str, str]] = []
    for i in range(len(people)):
        for j in range(i + 1, len(people)):
            candidate_pairs.append((people[i], people[j]))

    if len(candidate_pairs) == 0:
        return PairDistances(np.array(genuine, dtype=np.float64), np.array([], dtype=np.float64))

    rng.shuffle(candidate_pairs)

    for p1, p2 in candidate_pairs:
        for emb1 in people_embeddings[p1]:
            for emb2 in people_embeddings[p2]:
                impostor.append(float(np.linalg.norm(emb1 - emb2)))
                if len(impostor) >= max_impostor_pairs:
                    return PairDistances(
                        np.array(genuine, dtype=np.float64),
                        np.array(impostor, dtype=np.float64),
                    )

    return PairDistances(np.array(genuine, dtype=np.float64), np.array(impostor, dtype=np.float64))


def evaluate_thresholds(
    distances: PairDistances,
    t_start: float,
    t_end: float,
    t_step: float,
) -> List[dict]:
    rows: List[dict] = []
    genuine = distances.genuine
    impostor = distances.impostor

    t = t_start
    while t <= t_end + 1e-12:
        far = float(np.mean(impostor < t)) if impostor.size else math.nan
        frr = float(np.mean(genuine >= t)) if genuine.size else math.nan

        # Pair-classification accuracy: same-person is positive, different-person is negative.
        if genuine.size and impostor.size:
            tp = float(np.sum(genuine < t))
            tn = float(np.sum(impostor >= t))
            acc = (tp + tn) / float(genuine.size + impostor.size)
            balanced_acc = (1.0 - frr + (1.0 - far)) / 2.0
        else:
            acc = math.nan
            balanced_acc = math.nan

        rows.append(
            {
                "threshold": round(t, 4),
                "far": far,
                "frr": frr,
                "accuracy": acc,
                "balanced_accuracy": balanced_acc,
            }
        )
        t += t_step

    return rows


def estimate_eer(rows: List[dict]) -> Tuple[float, float]:
    valid = [r for r in rows if not (math.isnan(r["far"]) or math.isnan(r["frr"]))]
    if not valid:
        return math.nan, math.nan

    best = min(valid, key=lambda r: abs(r["far"] - r["frr"]))
    eer = (best["far"] + best["frr"]) / 2.0
    return float(best["threshold"]), float(eer)


def summarize(rows: List[dict]) -> dict:
    valid_bal = [r for r in rows if not math.isnan(r["balanced_accuracy"])]
    best_bal = max(valid_bal, key=lambda r: r["balanced_accuracy"]) if valid_bal else None
    eer_t, eer = estimate_eer(rows)
    return {
        "best_balanced_threshold": best_bal["threshold"] if best_bal else math.nan,
        "best_balanced_accuracy": best_bal["balanced_accuracy"] if best_bal else math.nan,
        "eer_threshold": eer_t,
        "eer": eer,
    }


def print_report(people_embeddings: Dict[str, List[np.ndarray]], distances: PairDistances, summary: dict) -> None:
    print("=== Face Recognition Internal Evaluation ===")
    print(f"people_used: {len(people_embeddings)}")
    print(f"genuine_pairs: {distances.genuine.size}")
    print(f"impostor_pairs: {distances.impostor.size}")
    print(f"best_balanced_threshold: {summary['best_balanced_threshold']}")
    print(f"best_balanced_accuracy: {summary['best_balanced_accuracy']:.6f}")
    print(f"eer_threshold: {summary['eer_threshold']}")
    print(f"eer: {summary['eer']:.6f}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Evaluate internal face-recognition accuracy from labeled folders")
    parser.add_argument(
        "--data-dir",
        default="tests/face_eval_data",
        help="Directory with one subfolder per person containing images",
    )
    parser.add_argument("--min-images-per-person", type=int, default=2)
    parser.add_argument("--max-impostor-pairs", type=int, default=50000)
    parser.add_argument("--threshold-start", type=float, default=0.20)
    parser.add_argument("--threshold-end", type=float, default=1.20)
    parser.add_argument("--threshold-step", type=float, default=0.01)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--output-json", default="")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    rng = np.random.default_rng(args.seed)

    people_embeddings = load_embeddings(args.data_dir, args.min_images_per_person)
    if len(people_embeddings) < 2:
        print("Need at least 2 people with valid embeddings and >= min images per person.")
        return 1

    distances = build_pair_distances(people_embeddings, args.max_impostor_pairs, rng)
    if distances.genuine.size == 0 or distances.impostor.size == 0:
        print("Not enough pair distances. Add more people/images to the evaluation dataset.")
        return 1

    rows = evaluate_thresholds(
        distances,
        args.threshold_start,
        args.threshold_end,
        args.threshold_step,
    )
    summary = summarize(rows)
    print_report(people_embeddings, distances, summary)

    if args.output_json:
        payload = {
            "summary": summary,
            "rows": rows,
            "people_used": len(people_embeddings),
            "genuine_pairs": int(distances.genuine.size),
            "impostor_pairs": int(distances.impostor.size),
        }
        with open(args.output_json, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
        print(f"Saved report: {args.output_json}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
