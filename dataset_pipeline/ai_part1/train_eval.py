"""Official FoodSpot AI Part 1 training & 5-table evaluation suite.

Protocol:
- Fixed 65/15/20 Train/Val/Test split by video_id loaded from splits.json.
- Models are trained ONLY on Train.
- Hyperparameter selection, best model selection, and UNKNOWN threshold tuning use ONLY Validation.
- Locked Test set is evaluated once for final reporting.

Models compared:
1. LogisticRegression (Structured 20 features)
2. RandomForest (Structured 20 features, 200 trees)
3. LightGBM (Structured 20 features, gradient boosting + early stopping on Val)
4. Hybrid: E5 Semantic + MLP (25 features, neural network with early stopping)
5. Hybrid: E5 Semantic + LightGBM (25 features, gradient boosting + early stopping)
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import json
from pathlib import Path
from time import perf_counter

import joblib
from lightgbm import LGBMClassifier, early_stopping
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import confusion_matrix, f1_score, precision_score, recall_score
from sklearn.neural_network import MLPClassifier
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from features import (
    ALL_FEATURE_NAMES,
    CandidateSample,
    STRUCTURED_FEATURE_NAMES,
    extract_semantic_features,
    extract_structured_features,
    load_dataset_from_excel,
)


def compute_metrics(
    samples: list[CandidateSample],
    probs: np.ndarray,
    threshold: float = 0.5,
) -> dict:
    y_true = np.array([s.label for s in samples], dtype=int)
    y_pred = (probs >= threshold).astype(int)

    tn, fp, fn, tp = confusion_matrix(y_true, y_pred, labels=[0, 1]).ravel()
    precision = float(precision_score(y_true, y_pred, zero_division=0))
    recall = float(recall_score(y_true, y_pred, zero_division=0))
    f1 = float(f1_score(y_true, y_pred, zero_division=0))

    # Video-level Top-1 Accuracy & Exact Video Match (multi-target aware)
    by_video: dict[str, list[tuple[float, int, int]]] = defaultdict(list)
    for s, prob, pred in zip(samples, probs, y_pred):
        by_video[s.video_id].append((float(prob), s.label, int(pred)))

    top1_hits = 0
    exact_video_hits = 0
    videos_with_target = 0
    for vid, items in by_video.items():
        if any(lbl == 1 for _, lbl, _ in items):
            videos_with_target += 1
            best_prob, best_lbl, _ = max(items, key=lambda t: t[0])
            if best_lbl == 1 and best_prob >= threshold:
                top1_hits += 1
        if all(lbl == pred for _, lbl, pred in items):
            exact_video_hits += 1

    n_videos = len(by_video)
    return {
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "video_top1_accuracy": round(top1_hits / videos_with_target, 4) if videos_with_target else 0.0,
        "video_exact_match": round(exact_video_hits / n_videos, 4) if n_videos else 0.0,
        "confusion_matrix": {"tn": int(tn), "fp": int(fp), "fn": int(fn), "tp": int(tp)},
    }


def tune_threshold_on_val(
    val_samples: list[CandidateSample],
    val_probs: np.ndarray,
) -> tuple[float, list[dict]]:
    sweep: list[dict] = []
    best_th = 0.5
    best_f1 = -1.0
    for th in [0.30, 0.35, 0.40, 0.45, 0.50, 0.55, 0.60, 0.65, 0.70, 0.75, 0.80]:
        m = compute_metrics(val_samples, val_probs, threshold=th)
        sweep.append({
            "threshold": th,
            "precision": m["precision"],
            "recall": m["recall"],
            "f1": m["f1"],
            "video_top1_accuracy": m["video_top1_accuracy"],
        })
        if m["f1"] > best_f1:
            best_f1 = m["f1"]
            best_th = th
    return best_th, sweep


def error_analysis_by_role(
    samples: list[CandidateSample],
    probs: np.ndarray,
    threshold: float,
) -> tuple[dict, list[dict]]:
    by_role: dict[str, list[tuple[int, int]]] = defaultdict(list)
    mistakes: list[dict] = []
    for s, prob in zip(samples, probs):
        pred = 1 if prob >= threshold else 0
        by_role[s.role].append((s.label, pred))
        if pred != s.label:
            mistakes.append({
                "video_id": s.video_id,
                "place_name": s.place_name,
                "address": s.address,
                "role": s.role,
                "true_label": "YES" if s.label == 1 else "NO",
                "pred_label": "YES" if pred == 1 else "NO",
                "pred_prob": round(float(prob), 4),
            })

    summary = {}
    for role, pairs in sorted(by_role.items()):
        correct = sum(1 for yt, yp in pairs if yt == yp)
        summary[role] = {
            "total": len(pairs),
            "correct": correct,
            "accuracy": round(correct / len(pairs), 4),
        }
    return summary, mistakes


def _fit_and_score_model(
    name: str,
    X_tr: np.ndarray,
    y_tr: np.ndarray,
    X_va: np.ndarray,
    y_va: np.ndarray,
    X_te: np.ndarray,
):
    t0 = perf_counter()
    if name == "LogisticRegression":
        clf = make_pipeline(
            StandardScaler(),
            LogisticRegression(max_iter=1000, class_weight="balanced", C=0.5, random_state=42),
        )
        clf.fit(X_tr, y_tr)
    elif name == "RandomForest":
        clf = RandomForestClassifier(
            n_estimators=200,
            max_depth=6,
            min_samples_leaf=2,
            class_weight="balanced",
            random_state=42,
        )
        clf.fit(X_tr, y_tr)
    elif name in {"LightGBM", "Hybrid: E5 + LightGBM"}:
        clf = LGBMClassifier(
            n_estimators=200,
            max_depth=4,
            num_leaves=10,
            learning_rate=0.05,
            min_child_samples=5,
            class_weight="balanced",
            random_state=42,
            verbose=-1,
        )
        clf.fit(
            X_tr,
            y_tr,
            eval_X=X_va,
            eval_y=y_va,
            callbacks=[early_stopping(stopping_rounds=25, verbose=False)],
        )
    elif name == "Hybrid: E5 + MLP":
        clf = make_pipeline(
            StandardScaler(),
            MLPClassifier(
                hidden_layer_sizes=(64, 32),
                activation="relu",
                alpha=0.01,
                learning_rate_init=0.005,
                max_iter=200,
                early_stopping=True,
                validation_fraction=0.15,
                n_iter_no_change=20,
                random_state=42,
            ),
        )
        clf.fit(X_tr, y_tr)
    else:
        raise ValueError(f"Unknown model: {name}")

    train_sec = round(perf_counter() - t0, 3)
    val_probs = clf.predict_proba(X_va)[:, 1]
    test_probs = clf.predict_proba(X_te)[:, 1]
    return clf, val_probs, test_probs, train_sec


def _extract_feature_importance(clf, feature_names: list[str]) -> list[dict]:
    if hasattr(clf, "feature_importances_"):
        raw = np.asarray(clf.feature_importances_, dtype=float)
    elif hasattr(clf, "named_steps") and "logisticregression" in clf.named_steps:
        raw = np.abs(clf.named_steps["logisticregression"].coef_[0])
    else:
        return []
    total = float(raw.sum()) or 1.0
    pairs = sorted(
        zip(feature_names, raw / total),
        key=lambda t: t[1],
        reverse=True,
    )
    return [{"feature": f, "importance": round(float(v), 4)} for f, v in pairs[:12]]


def generate_charts(report: dict, charts_dir: Path) -> list[Path]:
    """Generate 5 publication-ready 300-DPI PNG charts for the PBL report."""
    charts_dir.mkdir(parents=True, exist_ok=True)
    plt.rcParams["font.family"] = "DejaVu Sans"
    plt.rcParams["axes.edgecolor"] = "#cbd5e1"
    plt.rcParams["axes.linewidth"] = 0.8
    saved: list[Path] = []

    # 1. Model Comparison (Locked Test)
    comp = report["model_comparison"]
    names = list(comp.keys())
    short_names = [n.replace("Hybrid: ", "Hybrid:\n") for n in names]
    metrics_cfg = [
        ("precision", "Precision", "#3b82f6"),
        ("recall", "Recall", "#10b981"),
        ("f1", "F1-Score", "#f59e0b"),
        ("video_top1_accuracy", "Video Top-1", "#8b5cf6"),
    ]
    x = np.arange(len(names))
    w = 0.19
    fig, ax = plt.subplots(figsize=(10.5, 5.2))
    for i, (key, label, color) in enumerate(metrics_cfg):
        vals = [comp[n]["test"][key] * 100 for n in names]
        bars = ax.bar(x + (i - 1.5) * w, vals, width=w, label=label, color=color, zorder=3)
        for b in bars:
            h = b.get_height()
            ax.text(b.get_x() + b.get_width() / 2, h + 1.0, f"{h:.1f}", ha="center", va="bottom", fontsize=7.5)
    ax.set_xticks(x)
    ax.set_xticklabels(short_names, fontsize=9)
    ax.set_ylim(0, 112)
    ax.set_ylabel("Score (%)")
    ax.set_title("Model Comparison on Locked Test Set (141 Verified Videos)", fontsize=12, fontweight="bold")
    ax.grid(axis="y", linestyle="--", alpha=0.45, zorder=0)
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.14), ncol=4, frameon=False)
    p1 = charts_dir / "1_model_comparison.png"
    fig.tight_layout()
    fig.savefig(p1, dpi=300, bbox_inches="tight")
    plt.close(fig)
    saved.append(p1)

    # 2. Modality Ablation Study (Locked Test)
    abl = report["ablation_study"]
    a_labels = list(abl.keys())
    a_short = [lbl.replace(" (", "\n(") for lbl in a_labels]
    a_f1 = [abl[k]["f1"] * 100 for k in a_labels]
    a_top1 = [abl[k]["video_top1_accuracy"] * 100 for k in a_labels]
    xa = np.arange(len(a_labels))
    fig, ax = plt.subplots(figsize=(9.5, 4.8))
    b1 = ax.bar(xa - 0.19, a_f1, width=0.36, label="Test F1-Score (%)", color="#0ea5e9", zorder=3)
    b2 = ax.bar(xa + 0.19, a_top1, width=0.36, label="Video Top-1 Accuracy (%)", color="#6366f1", zorder=3)
    for b in list(b1) + list(b2):
        h = b.get_height()
        ax.text(b.get_x() + b.get_width() / 2, h + 1.1, f"{h:.1f}%", ha="center", va="bottom", fontsize=8.5, fontweight="bold")
    ax.set_xticks(xa)
    ax.set_xticklabels(a_short, fontsize=9)
    ax.set_ylim(0, 112)
    ax.set_ylabel("Score (%)")
    ax.set_title("Modality Ablation Study on Locked Test Set", fontsize=12, fontweight="bold")
    ax.grid(axis="y", linestyle="--", alpha=0.45, zorder=0)
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.15), ncol=2, frameon=False)
    p2 = charts_dir / "2_ablation_study.png"
    fig.tight_layout()
    fig.savefig(p2, dpi=300, bbox_inches="tight")
    plt.close(fig)
    saved.append(p2)

    # 3. Feature Importance (Top 12)
    fi = report.get("feature_importance") or []
    if fi:
        fi_rev = list(reversed(fi))
        f_names = [item["feature"] for item in fi_rev]
        f_vals = [item["importance"] * 100 for item in fi_rev]
        colors = ["#f97316" if fn.startswith("e5_") else "#14b8a6" for fn in f_names]
        fig, ax = plt.subplots(figsize=(9.2, 5.4))
        bars = ax.barh(f_names, f_vals, color=colors, zorder=3)
        max_v = max(f_vals) if f_vals else 10.0
        for b in bars:
            w_val = b.get_width()
            ax.text(w_val + max_v * 0.015, b.get_y() + b.get_height() / 2, f"{w_val:.1f}%", va="center", fontsize=8.5)
        ax.set_xlim(0, max_v * 1.18)
        ax.set_xlabel("Relative Importance (%)")
        ax.set_title("Top 12 Most Important Features (Teal = Structured, Orange = E5 Semantic)", fontsize=11, fontweight="bold")
        ax.grid(axis="x", linestyle="--", alpha=0.45, zorder=0)
        p3 = charts_dir / "3_feature_importance.png"
        fig.tight_layout()
        fig.savefig(p3, dpi=300, bbox_inches="tight")
        plt.close(fig)
        saved.append(p3)

    # 4. Confusion Matrix (Best Model on Locked Test)
    best_name = report["best_model"]
    cm_dict = comp[best_name]["test"]["confusion_matrix"]
    cm = np.array([[cm_dict["tn"], cm_dict["fp"]], [cm_dict["fn"], cm_dict["tp"]]])
    fig, ax = plt.subplots(figsize=(5.4, 4.6))
    im = ax.imshow(cm, cmap="Blues")
    ax.set_xticks([0, 1])
    ax.set_yticks([0, 1])
    ax.set_xticklabels(["Pred: NON-TARGET", "Pred: TARGET"], fontsize=9.5)
    ax.set_yticklabels(["True: NON-TARGET", "True: TARGET"], fontsize=9.5)
    thresh_color = cm.max() / 2.0 if cm.max() else 0.5
    tag_map = [["TN", "FP"], ["FN", "TP"]]
    total_cm = cm.sum() or 1
    for i in range(2):
        for j in range(2):
            color = "white" if cm[i, j] > thresh_color else "#0f172a"
            ax.text(
                j,
                i,
                f"{tag_map[i][j]} = {cm[i, j]}\n({cm[i, j] / total_cm * 100:.1f}%)",
                ha="center",
                va="center",
                color=color,
                fontsize=11,
                fontweight="bold",
            )
    ax.set_title(f"Confusion Matrix — {best_name}\n(Locked Test, threshold={report['best_threshold']:.2f})", fontsize=10.5, fontweight="bold")
    fig.colorbar(im, ax=ax, fraction=0.046, pad=0.04)
    p4 = charts_dir / "4_confusion_matrix.png"
    fig.tight_layout()
    fig.savefig(p4, dpi=300, bbox_inches="tight")
    plt.close(fig)
    saved.append(p4)

    # 5. Threshold Sweep (Validation)
    sweep = report["threshold_sweep_val"]
    ths = [row["threshold"] for row in sweep]
    precs = [row["precision"] * 100 for row in sweep]
    recs = [row["recall"] * 100 for row in sweep]
    f1s = [row["f1"] * 100 for row in sweep]
    best_th = report["best_threshold"]
    fig, ax = plt.subplots(figsize=(8.8, 4.8))
    ax.plot(ths, precs, marker="o", linewidth=2, label="Precision (%)", color="#3b82f6")
    ax.plot(ths, recs, marker="s", linewidth=2, label="Recall (%)", color="#10b981")
    ax.plot(ths, f1s, marker="^", linewidth=2.4, label="F1-Score (%)", color="#f59e0b")
    ax.axvline(best_th, color="#ef4444", linestyle="--", linewidth=1.6, label=f"Selected Threshold = {best_th:.2f}")
    ax.set_xticks(ths)
    ax.set_ylim(0, 108)
    ax.set_xlabel("Confidence Threshold (below = reject / UNKNOWN)")
    ax.set_ylabel("Validation Score (%)")
    ax.set_title(f"Threshold Sweep on Validation Set — {best_name}", fontsize=11.5, fontweight="bold")
    ax.grid(True, linestyle="--", alpha=0.45)
    ax.legend(frameon=False, loc="lower left")
    p5 = charts_dir / "5_threshold_sweep.png"
    fig.tight_layout()
    fig.savefig(p5, dpi=300, bbox_inches="tight")
    plt.close(fig)
    saved.append(p5)

    return saved


def write_markdown_report(report: dict, md_path: Path) -> None:
    ds = report["dataset_summary"]
    lines = [
        "# FoodSpot AI Part 1 — Báo cáo Đánh giá & So sánh Mô hình",
        "",
        f"> **Trạng thái dữ liệu:** `include_draft={ds['include_draft']}` | "
        f"Tổng: **{ds['total_videos']} video ({ds['total_candidates']} ứng viên)** | "
        f"Train: `{ds['splits']['train']['videos']} video ({ds['splits']['train']['candidates']} ứng viên)` | "
        f"Val: `{ds['splits']['val']['videos']} video ({ds['splits']['val']['candidates']} ứng viên)` | "
        f"Test (khóa kín): `{ds['splits']['test']['videos']} video ({ds['splits']['test']['candidates']} ứng viên)`",
        "",
        "## Bảng 1: So sánh các mô hình tự train (trên tập Test khóa kín)",
        "",
        "| Mô hình | Train (s) | Val F1 | Threshold | Test Prec | Test Rec | **Test F1** | Test VidTop1 | Exact Video |",
        "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    for name, res in report["model_comparison"].items():
        t = res["test"]
        v = res["val"]
        star = " ⭐" if name == report["best_model"] else ""
        lines.append(
            f"| {name}{star} | {res['train_seconds']}s | {v['f1']:.3f} | {res['threshold']:.2f} | "
            f"{t['precision']:.3f} | {t['recall']:.3f} | **{t['f1']:.3f}** | "
            f"{t['video_top1_accuracy']*100:.1f}% | {t['video_exact_match']*100:.1f}% |"
        )

    lines.extend([
        "",
        "## Bảng 2: Ablation Study theo nguồn dữ liệu (trên tập Test)",
        "",
        "| Tổ hợp nguồn dữ liệu | Precision | Recall | **F1-score** | VidTop1 |",
        "| :--- | :---: | :---: | :---: | :---: |",
    ])
    for cfg, m in report["ablation_study"].items():
        lines.append(
            f"| {cfg} | {m['precision']:.3f} | {m['recall']:.3f} | **{m['f1']:.3f}** | {m['video_top1_accuracy']*100:.1f}% |"
        )

    lines.extend([
        "",
        "## Bảng 3: Top đặc trưng quan trọng nhất (Feature Importance — LightGBM)",
        "",
        "| Hạng | Đặc trưng | Mức đóng góp |",
        "| :---: | :--- | :---: |",
    ])
    for idx, item in enumerate(report["feature_importance"][:10], start=1):
        lines.append(f"| {idx} | `{item['feature']}` | {item['importance']*100:.1f}% |")

    lines.extend([
        "",
        f"## Bảng 4: Phân tích lỗi theo 6 vai trò (`role`) trên Test — Model tốt nhất: `{report['best_model']}`",
        "",
        "| Vai trò (`role`) | Đúng / Tổng | Độ chính xác |",
        "| :--- | :---: | :---: |",
    ])
    for role, st in report["error_analysis_by_role"].items():
        lines.append(f"| `{role}` | {st['correct']} / {st['total']} | {st['accuracy']*100:.1f}% |")

    if report["test_mistakes"]:
        lines.extend(["", "### Các ca dự đoán nhầm trên tập Test:"])
        for mk in report["test_mistakes"]:
            lines.append(
                f"- `{mk['video_id']}` — **{mk['place_name']}** (`role={mk['role']}`): "
                f"thật=`{mk['true_label']}`, dự đoán=`{mk['pred_label']}` (`prob={mk['pred_prob']}`)"
            )

    lines.extend([
        "",
        f"## Bảng 5: Quét ngưỡng `UNKNOWN` (`threshold`) trên tập Validation — `{report['best_model']}`",
        "",
        "| Threshold | Precision | Recall | F1-score | VidTop1 |",
        "| :---: | :---: | :---: | :---: | :---: |",
    ])
    for row in report["threshold_sweep_val"]:
        lines.append(
            f"| {row['threshold']:.2f} | {row['precision']:.3f} | {row['recall']:.3f} | "
            f"{row['f1']:.3f} | {row['video_top1_accuracy']*100:.1f}% |"
        )

    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Train & evaluate FoodSpot AI Part 1 models")
    parser.add_argument("--input", type=Path, required=True, help="Path to dataset_part1.xlsx")
    parser.add_argument(
        "--splits",
        type=Path,
        default=Path(__file__).resolve().parent / "splits.json",
    )
    parser.add_argument("--include-draft", action="store_true", help="Allow DRAFT rows for dry-run")
    parser.add_argument("--skip-semantic", action="store_true", help="Skip E5 semantic encoder")
    parser.add_argument(
        "--results-dir",
        type=Path,
        default=Path(__file__).resolve().parent / "results",
    )
    parser.add_argument(
        "--artifacts-dir",
        type=Path,
        default=Path(__file__).resolve().parent / "artifacts",
    )
    args = parser.parse_args()

    split_data = json.loads(args.splits.read_text(encoding="utf-8"))
    split_sets = {k: set(v) for k, v in split_data["splits"].items()}

    all_samples = load_dataset_from_excel(args.input, include_draft=args.include_draft)
    if not all_samples:
        raise SystemExit("No samples loaded. Verify Place_Candidates rows or pass --include-draft.")

    tr_samples = [s for s in all_samples if s.video_id in split_sets["train"]]
    va_samples = [s for s in all_samples if s.video_id in split_sets["val"]]
    te_samples = [s for s in all_samples if s.video_id in split_sets["test"]]

    y_tr = np.array([s.label for s in tr_samples], dtype=int)
    y_va = np.array([s.label for s in va_samples], dtype=int)

    print(
        f"Split candidates -> Train: {len(tr_samples)} | Val: {len(va_samples)} | Test: {len(te_samples)}"
    )

    X_tr_s = extract_structured_features(tr_samples)
    X_va_s = extract_structured_features(va_samples)
    X_te_s = extract_structured_features(te_samples)

    model_specs: list[tuple[str, np.ndarray, np.ndarray, np.ndarray, bool]] = [
        ("LogisticRegression", X_tr_s, X_va_s, X_te_s, False),
        ("RandomForest", X_tr_s, X_va_s, X_te_s, False),
        ("LightGBM", X_tr_s, X_va_s, X_te_s, False),
    ]

    if not args.skip_semantic:
        print("Computing intfloat/multilingual-e5-small semantic features...")
        X_tr_e = extract_semantic_features(tr_samples)
        X_va_e = extract_semantic_features(va_samples)
        X_te_e = extract_semantic_features(te_samples)
        X_tr_h = np.hstack([X_tr_s, X_tr_e])
        X_va_h = np.hstack([X_va_s, X_va_e])
        X_te_h = np.hstack([X_te_s, X_te_e])
        model_specs.extend([
            ("Hybrid: E5 + MLP", X_tr_h, X_va_h, X_te_h, True),
            ("Hybrid: E5 + LightGBM", X_tr_h, X_va_h, X_te_h, True),
        ])

    comparison = {}
    best_name = ""
    best_val_f1 = -1.0
    best_bundle = None
    best_test_probs = np.zeros(len(te_samples))
    best_threshold = 0.5
    best_sweep: list[dict] = []
    lgbm_importance: list[dict] = []

    print("\n=== TABLE 1: MODEL COMPARISON (Val selection -> Locked Test) ===")
    print(f"{'Model':<26} | {'Time':>5} | {'ValF1':>5} | {'Th':>4} | {'TPrec':>5} | {'TRec':>5} | {'TF1':>5} | {'VidTop1':>7}")
    print("-" * 82)

    for name, X_tr, X_va, X_te, uses_sem in model_specs:
        clf, va_probs, te_probs, train_sec = _fit_and_score_model(name, X_tr, y_tr, X_va, y_va, X_te)
        th, sweep = tune_threshold_on_val(va_samples, va_probs)
        val_m = compute_metrics(va_samples, va_probs, threshold=th)
        test_m = compute_metrics(te_samples, te_probs, threshold=th)

        comparison[name] = {
            "train_seconds": train_sec,
            "uses_semantic": uses_sem,
            "threshold": th,
            "val": val_m,
            "test": test_m,
        }
        print(
            f"{name:<26} | {train_sec:4.2f}s | {val_m['f1']:5.3f} | {th:4.2f} | "
            f"{test_m['precision']:5.3f} | {test_m['recall']:5.3f} | {test_m['f1']:5.3f} | "
            f"{test_m['video_top1_accuracy']*100:6.1f}%"
        )

        if name == "Hybrid: E5 + LightGBM":
            lgbm_importance = _extract_feature_importance(clf, ALL_FEATURE_NAMES)
        elif name == "LightGBM" and not lgbm_importance:
            lgbm_importance = _extract_feature_importance(clf, STRUCTURED_FEATURE_NAMES)

        best_val_prev = comparison.get(best_name, {}).get("val", {})
        cur_val_key = (val_m["f1"], val_m["video_top1_accuracy"], val_m["video_exact_match"])
        prev_val_key = (
            best_val_f1,
            best_val_prev.get("video_top1_accuracy", -1.0),
            best_val_prev.get("video_exact_match", -1.0),
        )
        if cur_val_key > prev_val_key:
            best_val_f1 = val_m["f1"]
            best_name = name
            best_threshold = th
            best_test_probs = te_probs
            best_sweep = sweep
            best_bundle = {
                "model_name": name,
                "model": clf,
                "threshold": th,
                "uses_semantic": uses_sem,
                "feature_names": ALL_FEATURE_NAMES if uses_sem else STRUCTURED_FEATURE_NAMES,
            }

    # Table 2: Modality Ablation Study (using RandomForest structured on exact same Train/Val/Test split)
    print("\n=== TABLE 2: MODALITY ABLATION STUDY (Locked Test) ===")
    ablation_cfgs = {
        "Caption + POI only": dict(use_caption=True, use_stt=False, use_ocr=False, use_comments=False),
        "Caption + OCR (No STT)": dict(use_caption=True, use_stt=False, use_ocr=True, use_comments=False),
        "Caption + OCR + Comments (No STT)": dict(use_caption=True, use_stt=False, use_ocr=True, use_comments=True),
        "Full (Caption + OCR + Comments + STT)": dict(use_caption=True, use_stt=True, use_ocr=True, use_comments=True),
    }
    ablation_results = {}
    for cfg_name, flags in ablation_cfgs.items():
        X_tr_a = extract_structured_features(tr_samples, **flags)
        X_va_a = extract_structured_features(va_samples, **flags)
        X_te_a = extract_structured_features(te_samples, **flags)
        _, va_p, te_p, _ = _fit_and_score_model("RandomForest", X_tr_a, y_tr, X_va_a, y_va, X_te_a)
        th_a, _ = tune_threshold_on_val(va_samples, va_p)
        m_a = compute_metrics(te_samples, te_p, threshold=th_a)
        ablation_results[cfg_name] = m_a
        print(
            f"  {cfg_name:<40} | Prec={m_a['precision']:.3f} | Rec={m_a['recall']:.3f} | "
            f"F1={m_a['f1']:.3f} | VidTop1={m_a['video_top1_accuracy']*100:.1f}%"
        )

    role_summary, test_mistakes = error_analysis_by_role(te_samples, best_test_probs, best_threshold)

    report = {
        "dataset_summary": {
            "include_draft": args.include_draft,
            "total_videos": len({s.video_id for s in all_samples}),
            "total_candidates": len(all_samples),
            "splits": {
                "train": {"videos": len({s.video_id for s in tr_samples}), "candidates": len(tr_samples)},
                "val": {"videos": len({s.video_id for s in va_samples}), "candidates": len(va_samples)},
                "test": {"videos": len({s.video_id for s in te_samples}), "candidates": len(te_samples)},
            },
        },
        "best_model": best_name,
        "best_threshold": best_threshold,
        "model_comparison": comparison,
        "ablation_study": ablation_results,
        "feature_importance": lgbm_importance,
        "error_analysis_by_role": role_summary,
        "test_mistakes": test_mistakes,
        "threshold_sweep_val": best_sweep,
    }

    args.results_dir.mkdir(parents=True, exist_ok=True)
    args.artifacts_dir.mkdir(parents=True, exist_ok=True)

    json_path = args.results_dir / "evaluation_report.json"
    md_path = args.results_dir / "evaluation_report.md"
    model_path = args.artifacts_dir / "best_model.joblib"

    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    write_markdown_report(report, md_path)
    chart_paths = generate_charts(report, args.results_dir / "charts")
    if best_bundle is not None:
        joblib.dump(best_bundle, model_path)

    print(f"\nBest model selected on Val: {best_name} (threshold={best_threshold:.2f})")
    print(f"Saved report -> {md_path}")
    print(f"Saved charts -> {args.results_dir / 'charts'} ({len(chart_paths)} PNG files)")
    print(f"Saved model  -> {model_path}")


if __name__ == "__main__":
    main()
