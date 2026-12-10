"""Synthetic Benchmark: Virtual Spatial Transcriptomics from H&E Morphology.

Implements a deterministic synthetic H&E tissue patch feature generator paired with
6 spatial oncology/stromal markers (COL1A1, EPCAM, CD3D, VEGFA, MKI67, ACTA2) and a
K-fold cross-validated regularized Ridge regression model implemented purely in NumPy
(zero SciPy/scikit-learn dependencies).

NOTE: All H&E patch morphology features and paired spatial expression matrices generated
by this module represent a deterministic synthetic benchmark for pipeline validation and
demonstration—not patient clinical histology.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

VIRTUAL_HISTOLOGY_GENES: tuple[str, ...] = (
    "COL1A1",
    "EPCAM",
    "CD3D",
    "VEGFA",
    "MKI67",
    "ACTA2",
)

HE_FEATURE_COLUMNS: tuple[str, ...] = (
    "hematoxylin_nuclear_density",
    "eosin_cytoplasmic_intensity",
    "he_stain_ratio",
    "texture_gradient_variance",
    "spatial_neighborhood_context",
    "neighborhood_nuclear_context",
    "neighborhood_stromal_context",
    "neighborhood_gradient_context",
)

BENCHMARK_LABEL = (
    "Synthetic Benchmark: H&E Morphology to Spatial Gene Expression (Simulated)"
)


@dataclass
class VirtualHistologyDataset:
    """Container for synthetic benchmark H&E morphology features and spatial expression."""

    features: pd.DataFrame
    expression: pd.DataFrame
    coords: np.ndarray
    domains: pd.Series
    benchmark_label: str = BENCHMARK_LABEL
    is_synthetic_benchmark: bool = True


@dataclass
class VirtualHistologyResult:
    """Results from K-fold cross-validated Ridge regression on H&E features."""

    oof_predictions: pd.DataFrame
    per_gene_metrics: pd.DataFrame
    summary: dict[str, Any]
    coefficients: pd.DataFrame
    benchmark_label: str = BENCHMARK_LABEL
    is_synthetic_benchmark: bool = True


def _knn_spatial_weights(coords: np.ndarray, k: int = 6) -> np.ndarray:
    """Build a row-normalized Gaussian distance-weighted k-NN spatial matrix."""
    n = coords.shape[0]
    if n <= 1:
        return np.zeros((n, n), dtype=float)
    diff = coords[:, None, :] - coords[None, :, :]
    dists = np.hypot(diff[:, :, 0], diff[:, :, 1])
    np.fill_diagonal(dists, np.inf)
    k_eff = min(k, n - 1)
    nn_idx = np.argsort(dists, axis=1)[:, :k_eff]

    weights = np.zeros((n, n), dtype=float)
    row_idx = np.arange(n)[:, None]
    nn_dists = dists[row_idx, nn_idx]
    sigma = max(float(np.median(nn_dists)), 1e-6)
    w_vals = np.exp(-0.5 * (nn_dists / sigma) ** 2)
    weights[row_idx, nn_idx] = w_vals
    row_sums = weights.sum(axis=1, keepdims=True)
    return np.divide(weights, np.where(row_sums > 0, row_sums, 1.0))


def _pearson_r(y_true: np.ndarray, y_pred: np.ndarray) -> float:
    """Compute Pearson correlation coefficient in pure NumPy."""
    yt = y_true - float(np.mean(y_true))
    yp = y_pred - float(np.mean(y_pred))
    denom = float(np.sqrt(np.dot(yt, yt) * np.dot(yp, yp)))
    if denom <= 1e-12:
        return 0.0
    return float(np.clip(np.dot(yt, yp) / denom, -1.0, 1.0))


def _rankdata_avg(x: np.ndarray) -> np.ndarray:
    """Assign 1-based average ranks using mergesort argsort (tie-safe)."""
    n = len(x)
    order = np.argsort(x, kind="mergesort")
    sorted_x = x[order]
    ranks = np.empty(n, dtype=float)
    i = 0
    while i < n:
        j = i + 1
        while j < n and sorted_x[j] == sorted_x[i]:
            j += 1
        avg_rank = 0.5 * (i + j - 1) + 1.0
        ranks[order[i:j]] = avg_rank
        i = j
    return ranks


def _spearman_rho(y_true: np.ndarray, y_pred: np.ndarray) -> float:
    """Compute Spearman rank correlation in pure NumPy via average ranks."""
    return _pearson_r(_rankdata_avg(y_true), _rankdata_avg(y_pred))


def _r2_score(y_true: np.ndarray, y_pred: np.ndarray) -> float:
    """Compute coefficient of determination R^2."""
    ss_res = float(np.sum((y_true - y_pred) ** 2))
    ss_tot = float(np.sum((y_true - float(np.mean(y_true))) ** 2))
    if ss_tot <= 1e-12:
        return 0.0
    return float(1.0 - ss_res / ss_tot)


def _binary_auroc(y_binary: np.ndarray, y_score: np.ndarray) -> float:
    """Compute exact AUROC via Mann-Whitney U rank statistic (trapezoidal equivalent)."""
    pos = y_binary.astype(bool)
    n_pos = int(pos.sum())
    n_neg = int((~pos).sum())
    if n_pos == 0 or n_neg == 0:
        return 0.5
    ranks = _rankdata_avg(y_score)
    u_pos = float(ranks[pos].sum()) - 0.5 * n_pos * (n_pos + 1)
    return float(np.clip(u_pos / (n_pos * n_neg), 0.0, 1.0))


def generate_synthetic_he_benchmark(
    n_spots: int = 324,
    seed: int = 42,
) -> VirtualHistologyDataset:
    """Generate deterministic synthetic H&E tissue patch features and spatial expression.

    Features represent hematoxylin nuclear optical density, eosin cytoplasmic/ECM
    intensity, H/E stain ratio, tissue texture/gradient variance, and k-NN spatial
    neighborhood context across 4 spatial domains (Tumor_Core, Invasive_Margin,
    Stroma, TLS_Immune). Target expression is log1p-normalized for 6 markers:
    COL1A1, EPCAM, CD3D, VEGFA, MKI67, ACTA2.
    """
    rng = np.random.default_rng(seed)
    side = int(np.ceil(np.sqrt(n_spots)))
    xs, ys = np.meshgrid(np.linspace(4.0, 96.0, side), np.linspace(4.0, 96.0, side))
    coords = np.column_stack([xs.ravel(), ys.ravel()])[:n_spots]
    coords += rng.normal(0.0, 0.55, size=coords.shape)

    cx, cy = coords[:, 0] - 48.0, coords[:, 1] - 48.0
    dist = np.hypot(cx, cy)
    domains = np.where(
        dist < 22.0,
        "Tumor_Core",
        np.where(
            dist < 35.0,
            "Invasive_Margin",
            np.where((coords[:, 0] > 60.0) & (coords[:, 1] > 60.0), "TLS_Immune", "Stroma"),
        ),
    )

    is_tumor = (domains == "Tumor_Core").astype(float)
    is_margin = (domains == "Invasive_Margin").astype(float)
    is_stroma = (domains == "Stroma").astype(float)
    is_tls = (domains == "TLS_Immune").astype(float)

    # Smooth micro-environmental fields (hypoxic core, angiogenic band, fibroblast wave)
    hypoxia_field = np.exp(-((coords[:, 0] - 42.0) ** 2 + (coords[:, 1] - 54.0) ** 2) / (2.0 * 14.0**2))
    angio_ring = np.exp(-((dist - 27.0) ** 2) / (2.0 * 5.5**2))
    stromal_wave = 0.5 + 0.5 * np.sin(coords[:, 0] * 0.08) * np.cos(coords[:, 1] * 0.07)

    # Core H&E histological patch morphology features
    hematoxylin = np.clip(
        0.26
        + 0.44 * is_tumor
        + 0.24 * is_margin
        + 0.56 * is_tls
        + 0.06 * hypoxia_field
        + rng.normal(0.0, 0.055, size=n_spots),
        0.08,
        1.10,
    )
    eosin = np.clip(
        0.28
        + 0.48 * is_stroma
        + 0.30 * is_margin
        + 0.14 * stromal_wave * is_stroma
        - 0.12 * is_tls
        + rng.normal(0.0, 0.055, size=n_spots),
        0.08,
        1.10,
    )
    stain_ratio = np.clip(hematoxylin / (eosin + 0.15), 0.15, 3.80)
    texture_var = np.clip(
        0.16
        + 0.34 * is_tumor
        + 0.54 * is_margin
        + 0.26 * angio_ring
        + 0.12 * is_tls
        + rng.normal(0.0, 0.055, size=n_spots),
        0.05,
        1.20,
    )

    w_knn = _knn_spatial_weights(coords, k=6)
    nbr_nuclear = w_knn @ hematoxylin
    nbr_stromal = w_knn @ eosin
    nbr_gradient = w_knn @ texture_var
    spatial_context = np.clip(
        0.45 * (nbr_nuclear - nbr_stromal) + 0.35 * nbr_gradient + 0.50,
        0.0,
        1.5,
    )

    spot_ids = [f"patch_{i:04d}" for i in range(n_spots)]
    features = pd.DataFrame(
        {
            "hematoxylin_nuclear_density": np.round(hematoxylin, 5),
            "eosin_cytoplasmic_intensity": np.round(eosin, 5),
            "he_stain_ratio": np.round(stain_ratio, 5),
            "texture_gradient_variance": np.round(texture_var, 5),
            "spatial_neighborhood_context": np.round(spatial_context, 5),
            "neighborhood_nuclear_context": np.round(nbr_nuclear, 5),
            "neighborhood_stromal_context": np.round(nbr_stromal, 5),
            "neighborhood_gradient_context": np.round(nbr_gradient, 5),
        },
        index=spot_ids,
    )

    # Synthetic benchmark spatial expression (log1p-scale) driven by H&E morphology
    # plus domain biology and realistic biological/measurement noise.
    col1a1 = (
        0.45
        + 2.45 * eosin
        + 1.15 * nbr_stromal
        - 0.65 * stain_ratio
        - 0.55 * hematoxylin
        + rng.normal(0.0, 0.62, size=n_spots)
    )
    epcam = (
        0.35
        + 2.15 * hematoxylin
        + 1.25 * nbr_nuclear
        - 1.15 * eosin
        + 0.55 * texture_var
        - 1.00 * is_tls
        + rng.normal(0.0, 0.64, size=n_spots)
    )
    cd3d = (
        0.25
        + 1.20 * stain_ratio
        + 1.45 * hematoxylin
        - 1.25 * eosin
        + 0.65 * spatial_context
        - 1.05 * is_tumor
        + rng.normal(0.0, 0.64, size=n_spots)
    )
    vegfa = (
        0.35
        + 2.05 * texture_var
        + 1.20 * nbr_gradient
        + 0.80 * hematoxylin
        + 0.55 * hypoxia_field
        - 0.50 * is_tls
        + rng.normal(0.0, 0.62, size=n_spots)
    )
    mki67 = (
        0.30
        + 1.95 * hematoxylin
        + 1.45 * texture_var
        + 0.85 * nbr_nuclear
        - 0.75 * eosin
        + rng.normal(0.0, 0.64, size=n_spots)
    )
    acta2 = (
        0.35
        + 1.85 * eosin
        + 1.75 * texture_var
        + 0.95 * nbr_gradient
        + 0.55 * nbr_stromal
        - 0.55 * is_tls
        + rng.normal(0.0, 0.60, size=n_spots)
    )

    expr_mat = np.column_stack([col1a1, epcam, cd3d, vegfa, mki67, acta2])
    expr_mat = np.clip(expr_mat, 0.0, None)
    expression = pd.DataFrame(
        np.round(expr_mat, 5),
        index=spot_ids,
        columns=list(VIRTUAL_HISTOLOGY_GENES),
    )

    return VirtualHistologyDataset(
        features=features,
        expression=expression,
        coords=coords,
        domains=pd.Series(domains, index=spot_ids, name="domain"),
    )


def _solve_ridge(
    x_train: np.ndarray,
    y_train: np.ndarray,
    alpha: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Fit standardized multi-output Ridge regression using np.linalg.solve."""
    mean_x = x_train.mean(axis=0)
    std_x = x_train.std(axis=0)
    std_x = np.where(std_x > 1e-9, std_x, 1.0)
    x_s = (x_train - mean_x) / std_x

    mean_y = y_train.mean(axis=0)
    y_c = y_train - mean_y

    n_feat = x_s.shape[1]
    gram = x_s.T @ x_s + float(alpha) * np.eye(n_feat, dtype=float)
    weights = np.linalg.solve(gram, x_s.T @ y_c)
    return weights, mean_x, std_x, mean_y


def predict_expression_from_he(
    features: pd.DataFrame,
    expression: pd.DataFrame,
    n_folds: int = 5,
    alpha: float = 5.0,
    biomarker_quantile: float = 0.75,
    seed: int = 42,
) -> VirtualHistologyResult:
    """Predict spatial gene expression from H&E features via K-fold CV Ridge regression.

    Feature standardization and intercept centering are performed strictly inside each
    training fold to prevent data leakage.
    """
    if len(features) != len(expression):
        raise ValueError("features and expression must have the same number of rows.")
    if n_folds < 2 or n_folds > len(features):
        raise ValueError(f"n_folds must be in [2, {len(features)}], got {n_folds}.")
    if alpha < 0.0:
        raise ValueError("alpha must be non-negative.")

    x_all = features.to_numpy(dtype=float)
    y_all = expression.to_numpy(dtype=float)
    n_samples, n_features = x_all.shape
    n_genes = y_all.shape[1]

    rng = np.random.default_rng(seed)
    perm_indices = rng.permutation(n_samples)
    folds = np.array_split(perm_indices, n_folds)

    oof_pred = np.zeros_like(y_all, dtype=float)
    fold_weights = np.zeros((n_folds, n_features, n_genes), dtype=float)

    for fold_idx, val_idx in enumerate(folds):
        train_mask = np.ones(n_samples, dtype=bool)
        train_mask[val_idx] = False
        x_train, y_train = x_all[train_mask], y_all[train_mask]
        x_val = x_all[val_idx]

        weights, mean_x, std_x, mean_y = _solve_ridge(x_train, y_train, alpha=alpha)
        x_val_s = (x_val - mean_x) / std_x
        oof_pred[val_idx] = x_val_s @ weights + mean_y
        fold_weights[fold_idx] = weights

    oof_df = pd.DataFrame(
        np.round(oof_pred, 5),
        index=expression.index,
        columns=expression.columns,
    )

    metric_rows: list[dict[str, Any]] = []
    for col_idx, gene in enumerate(expression.columns):
        y_true = y_all[:, col_idx]
        y_pred = oof_pred[:, col_idx]
        thresh = float(np.quantile(y_true, biomarker_quantile))
        y_high = (y_true >= thresh).astype(int)
        # Fallback if a constant or skewed vector places all items on one side
        if int(y_high.sum()) == len(y_high) or int(y_high.sum()) == 0:
            auroc = 0.5
        else:
            auroc = _binary_auroc(y_high, y_pred)

        metric_rows.append(
            {
                "gene": str(gene),
                "pearson_r": round(_pearson_r(y_true, y_pred), 4),
                "spearman_rho": round(_spearman_rho(y_true, y_pred), 4),
                "r2": round(_r2_score(y_true, y_pred), 4),
                "biomarker_auroc": round(auroc, 4),
                "high_region_fraction": round(float(np.mean(y_high)), 4),
            }
        )

    metrics_df = pd.DataFrame(metric_rows).sort_values("pearson_r", ascending=False).reset_index(drop=True)
    mean_weights = fold_weights.mean(axis=0)
    coef_df = pd.DataFrame(
        np.round(mean_weights, 5),
        index=features.columns,
        columns=expression.columns,
    )

    top_row = metrics_df.iloc[0].to_dict() if not metrics_df.empty else {}
    summary: dict[str, Any] = {
        "benchmark_label": BENCHMARK_LABEL,
        "is_synthetic_benchmark": True,
        "model": f"{n_folds}-Fold CV Regularized Ridge Regression (Pure NumPy)",
        "n_spots": int(n_samples),
        "n_features": int(n_features),
        "n_genes": int(n_genes),
        "n_folds": int(n_folds),
        "ridge_alpha": float(alpha),
        "biomarker_quantile": float(biomarker_quantile),
        "feature_names": list(features.columns),
        "target_genes": list(expression.columns),
        "mean_pearson_r": round(float(metrics_df["pearson_r"].mean()), 4),
        "mean_spearman_rho": round(float(metrics_df["spearman_rho"].mean()), 4),
        "mean_r2": round(float(metrics_df["r2"].mean()), 4),
        "mean_biomarker_auroc": round(float(metrics_df["biomarker_auroc"].mean()), 4),
        "top_predicted_gene": top_row,
    }

    return VirtualHistologyResult(
        oof_predictions=oof_df,
        per_gene_metrics=metrics_df,
        summary=summary,
        coefficients=coef_df,
    )


def _pseudo_he_rgb(features: pd.DataFrame) -> np.ndarray:
    """Map hematoxylin and eosin stain features to an H&E-inspired RGB color array."""
    h = features["hematoxylin_nuclear_density"].to_numpy(dtype=float)
    e = features["eosin_cytoplasmic_intensity"].to_numpy(dtype=float)
    h_norm = np.clip((h - h.min()) / max(float(h.max() - h.min()), 1e-6), 0.0, 1.0)
    e_norm = np.clip((e - e.min()) / max(float(e.max() - e.min()), 1e-6), 0.0, 1.0)

    # Hematoxylin shifts toward deep violet-blue; Eosin shifts toward bright rose-pink
    r = np.clip(0.88 - 0.52 * h_norm + 0.10 * e_norm, 0.12, 0.96)
    g = np.clip(0.82 - 0.56 * h_norm - 0.36 * e_norm, 0.10, 0.90)
    b = np.clip(0.90 - 0.16 * h_norm - 0.24 * e_norm, 0.20, 0.96)
    return np.column_stack([r, g, b])


def render_virtual_histology_figure(
    dataset: VirtualHistologyDataset,
    result: VirtualHistologyResult,
    output_dir: Path,
    stem: str = "virtual_histology_predictions",
) -> list[str]:
    """Render 300-DPI PNG and SVG comparing H&E morphology, ground truth, and predicted expression."""
    output_dir.mkdir(parents=True, exist_ok=True)

    fig, axes = plt.subplots(2, 2, figsize=(12.2, 9.6), facecolor="#0b1220")
    fig.suptitle(
        "Synthetic Benchmark: Virtual Spatial Transcriptomics from H&E Morphology",
        color="#f8fafc",
        fontsize=13.5,
        fontweight="bold",
        y=0.98,
    )
    for ax in axes.ravel():
        ax.set_facecolor("#111a2e")
        ax.tick_params(colors="#cbd5e1", labelsize=8.5)
        for sp in ax.spines.values():
            sp.set_color("#334155")

    coords = dataset.coords
    top_gene = str(result.per_gene_metrics.iloc[0]["gene"])
    top_r = float(result.per_gene_metrics.iloc[0]["pearson_r"])
    top_auc = float(result.per_gene_metrics.iloc[0]["biomarker_auroc"])

    y_true = dataset.expression[top_gene].to_numpy(dtype=float)
    y_pred = result.oof_predictions[top_gene].to_numpy(dtype=float)
    vmin = float(min(y_true.min(), y_pred.min()))
    vmax = float(max(y_true.max(), y_pred.max()))

    # Panel A: H&E Morphology Map (pseudo-H&E stain composite)
    ax_he = axes[0, 0]
    he_rgb = _pseudo_he_rgb(dataset.features)
    ax_he.scatter(coords[:, 0], coords[:, 1], c=he_rgb, s=34, edgecolors="#1e293b", linewidths=0.3)
    ax_he.set_title("A. Synthetic H&E Stain Composite (Violet: Nuclear | Rose: ECM)", color="#e2e8f0", fontsize=10.5)
    ax_he.set_xlabel("X (µm)", color="#94a3b8", fontsize=9)
    ax_he.set_ylabel("Y (µm)", color="#94a3b8", fontsize=9)

    # Panel B: Ground-Truth Spatial Expression
    ax_gt = axes[0, 1]
    sc_gt = ax_gt.scatter(coords[:, 0], coords[:, 1], c=y_true, cmap="magma", vmin=vmin, vmax=vmax, s=34)
    cbar_gt = fig.colorbar(sc_gt, ax=ax_gt, fraction=0.046, pad=0.04)
    cbar_gt.ax.tick_params(colors="#cbd5e1", labelsize=8)
    ax_gt.set_title(f"B. Ground-Truth Spatial Expression: {top_gene}", color="#e2e8f0", fontsize=11)
    ax_gt.set_xlabel("X (µm)", color="#94a3b8", fontsize=9)
    ax_gt.set_ylabel("Y (µm)", color="#94a3b8", fontsize=9)

    # Panel C: H&E-Predicted Out-of-Fold Expression
    ax_pred = axes[1, 0]
    sc_pred = ax_pred.scatter(coords[:, 0], coords[:, 1], c=y_pred, cmap="magma", vmin=vmin, vmax=vmax, s=34)
    cbar_pred = fig.colorbar(sc_pred, ax=ax_pred, fraction=0.046, pad=0.04)
    cbar_pred.ax.tick_params(colors="#cbd5e1", labelsize=8)
    ax_pred.set_title(
        f"C. H&E-Predicted {top_gene} (5-Fold CV r={top_r:.3f}, AUROC={top_auc:.3f})",
        color="#e2e8f0",
        fontsize=11,
    )
    ax_pred.set_xlabel("X (µm)", color="#94a3b8", fontsize=9)
    ax_pred.set_ylabel("Y (µm)", color="#94a3b8", fontsize=9)

    # Panel D: Per-Gene Pearson r & Biomarker AUROC Bar Chart
    ax_bar = axes[1, 1]
    ordered = result.per_gene_metrics.iloc[::-1].reset_index(drop=True)
    y_pos = np.arange(len(ordered))
    bar_h = 0.36
    ax_bar.barh(y_pos + bar_h / 2, ordered["pearson_r"], height=bar_h, color="#38bdf8", label="Pearson r")
    ax_bar.barh(y_pos - bar_h / 2, ordered["biomarker_auroc"], height=bar_h, color="#34d399", label="Biomarker AUROC")
    ax_bar.set_yticks(y_pos)
    ax_bar.set_yticklabels(ordered["gene"], color="#e2e8f0", fontsize=9)
    ax_bar.set_xlim(0.0, 1.10)
    ax_bar.axvline(0.6, color="#64748b", linestyle="--", linewidth=0.9, alpha=0.8)
    ax_bar.set_title("D. 5-Fold CV Accuracy Across Target Panel", color="#e2e8f0", fontsize=11, pad=22)
    ax_bar.set_xlabel("Score (r / AUROC)", color="#94a3b8", fontsize=9)
    ax_bar.legend(
        frameon=False,
        labelcolor="#e2e8f0",
        fontsize=8.5,
        loc="lower center",
        bbox_to_anchor=(0.5, 1.005),
        ncol=2,
    )
    for idx, row in ordered.iterrows():
        ax_bar.text(min(row["pearson_r"] + 0.015, 1.02), idx + bar_h / 2, f"{row['pearson_r']:.2f}", va="center", color="#bae6fd", fontsize=7.8)
        ax_bar.text(min(row["biomarker_auroc"] + 0.015, 1.02), idx - bar_h / 2, f"{row['biomarker_auroc']:.2f}", va="center", color="#a7f3d0", fontsize=7.8)

    fig.tight_layout(rect=[0.0, 0.0, 1.0, 0.95])
    png_path = output_dir / f"{stem}.png"
    svg_path = output_dir / f"{stem}.svg"
    fig.savefig(png_path, dpi=300, bbox_inches="tight", facecolor=fig.get_facecolor())
    fig.savefig(svg_path, bbox_inches="tight", facecolor=fig.get_facecolor())
    plt.close(fig)
    return [str(png_path), str(svg_path)]


def run_virtual_histology_benchmark(
    output_dir: Path,
    n_spots: int = 324,
    n_folds: int = 5,
    alpha: float = 5.0,
    seed: int = 42,
    render_plots: bool = True,
) -> dict[str, Any]:
    """Run the end-to-end synthetic H&E virtual spatial transcriptomics benchmark."""
    output_dir.mkdir(parents=True, exist_ok=True)
    dataset = generate_synthetic_he_benchmark(n_spots=n_spots, seed=seed)
    result = predict_expression_from_he(
        features=dataset.features,
        expression=dataset.expression,
        n_folds=n_folds,
        alpha=alpha,
        seed=seed,
    )

    figures: list[str] = []
    if render_plots:
        figures = render_virtual_histology_figure(dataset, result, output_dir)

    payload: dict[str, Any] = {
        **result.summary,
        "per_gene_metrics": result.per_gene_metrics.to_dict(orient="records"),
        "figures": figures,
    }
    metrics_path = output_dir / "virtual_histology_metrics.json"
    metrics_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    payload["metrics_path"] = str(metrics_path)
    return payload


if __name__ == "__main__":
    summary = run_virtual_histology_benchmark(Path("output/spatial_biology_run"))
    print(json.dumps(summary, indent=2))
