"""Create a deterministic, leak-free 65/15/20 Train/Val/Test split grouped by video_id.

Stratifies videos by complexity bucket:
- 'multi_target': foodtour videos with >= 2 TARGET places
- 'with_distractors': single-target videos that also contain >= 1 NON-TARGET distractor
- 'single_clean': single-target videos with no distractors
- 'no_target': videos without a confirmed target
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import json
from pathlib import Path
import random

import openpyxl


def build_video_splits(
    xlsx_path: Path,
    *,
    train_ratio: float = 0.65,
    val_ratio: float = 0.15,
    seed: int = 42,
) -> dict:
    wb = openpyxl.load_workbook(xlsx_path, read_only=True, data_only=True)
    ws_p = wb["Place_Candidates"]

    per_video: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for i, row in enumerate(ws_p.iter_rows(values_only=True)):
        if i == 0 or not row or not row[0]:
            continue
        vid = str(row[0]).strip()
        role = str(row[3] or "OTHER").strip().upper()
        is_primary = str(row[4] or "").strip().upper()
        if is_primary in {"YES", "NO"}:
            per_video[vid].append((role, is_primary))

    buckets: dict[str, list[str]] = defaultdict(list)
    for vid, items in sorted(per_video.items()):
        n_pos = sum(1 for _, p in items if p == "YES")
        n_neg = sum(1 for _, p in items if p == "NO")
        if n_pos == 0:
            buckets["no_target"].append(vid)
        elif n_pos >= 2:
            buckets["multi_target"].append(vid)
        elif n_neg >= 1:
            buckets["with_distractors"].append(vid)
        else:
            buckets["single_clean"].append(vid)

    rng = random.Random(seed)
    splits: dict[str, list[str]] = {"train": [], "val": [], "test": []}
    bucket_counts: dict[str, dict[str, int]] = {}

    for bname, vids in sorted(buckets.items()):
        vids = list(vids)
        rng.shuffle(vids)
        n = len(vids)
        n_test = max(1, round(n * (1.0 - train_ratio - val_ratio))) if n >= 3 else 0
        n_val = max(1, round(n * val_ratio)) if n >= 5 else 0
        n_train = n - n_val - n_test

        b_train = sorted(vids[:n_train])
        b_val = sorted(vids[n_train : n_train + n_val])
        b_test = sorted(vids[n_train + n_val :])

        splits["train"].extend(b_train)
        splits["val"].extend(b_val)
        splits["test"].extend(b_test)
        bucket_counts[bname] = {
            "total": n,
            "train": len(b_train),
            "val": len(b_val),
            "test": len(b_test),
        }

    for k in splits:
        splits[k] = sorted(splits[k])

    # Sanity check: zero overlap between splits
    assert set(splits["train"]).isdisjoint(splits["val"])
    assert set(splits["train"]).isdisjoint(splits["test"])
    assert set(splits["val"]).isdisjoint(splits["test"])

    return {
        "seed": seed,
        "ratios": {
            "train": train_ratio,
            "val": val_ratio,
            "test": round(1.0 - train_ratio - val_ratio, 2),
        },
        "counts": {k: len(v) for k, v in splits.items()},
        "bucket_distribution": bucket_counts,
        "splits": splits,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate fixed 65/15/20 video_id splits")
    parser.add_argument(
        "--input",
        type=Path,
        default=Path("/app/dataset_pipeline/outputs/_exports/_dataset_active.xlsx"),
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(__file__).resolve().parent / "splits.json",
    )
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    result = build_video_splits(args.input, seed=args.seed)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Saved splits -> {args.output}")
    print("Video counts:", result["counts"])
    print("Bucket distribution:", json.dumps(result["bucket_distribution"], indent=2))


if __name__ == "__main__":
    main()
