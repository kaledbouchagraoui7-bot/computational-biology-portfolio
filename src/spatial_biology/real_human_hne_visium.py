"""Real Human Tissue 10x Genomics Visium H&E-to-Spatial-Expression Pipeline (v1.4.0).

Loads a compact public 10x Genomics human tissue Visium dataset with real H&E histology
(`V1_Human_Lymph_Node`, fallback `V1_Breast_Cancer_Block_A_Section_1`, zero hires TIFF,
zero PHI), runs deterministic spatial QC and Moran's I spatial autocorrelation, extracts
deterministic RGB/optical-density H&E stain/Sobel texture pathology features from real
cropped H&E tissue patches centered on every QC-passed spot, and fits K-fold
cross-validated regularized Ridge regression to predict real log-normalized expression
of top spatially variable human genes strictly from H&E patch features alongside a
shuffled-label negative control.

Implemented strictly with existing `.venv` scientific packages (NumPy, Pandas, Pillow,
Matplotlib — zero PyTorch/SciPy/Scanpy downloads).
"""

from __future__ import annotations

import gzip
import json
import tarfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from PIL import Image

from src.spatial_biology.spatial_qc_pipeline import (
    SpatialTissueDataset,
    build_spatial_neighbors,
    compute_morans_i,
    compute_spatial_qc,
)

HUMAN_VISIUM_SAMPLES: dict[str, dict[str, str]] = {
    "V1_Human_Lymph_Node": {
        "display_name": "10x Genomics Visium V1_Human_Lymph_Node (Human Lymph Node)",
        "attribution": (
            "Public 10x Genomics Visium dataset (V1_Human_Lymph_Node, "
            "https://www.10xgenomics.com/datasets/human-lymph-node-1-standard-1-1-0)"
        ),
        "matrix_url": (
            "https://cf.10xgenomics.com/samples/spatial-exp/1.1.0/"
            "V1_Human_Lymph_Node/V1_Human_Lymph_Node_filtered_feature_bc_matrix.tar.gz"
        ),
        "spatial_url": (
            "https://cf.10xgenomics.com/samples/spatial-exp/1.1.0/"
            "V1_Human_Lymph_Node/V1_Human_Lymph_Node_spatial.tar.gz"
        ),
    },
    "V1_Breast_Cancer_Block_A_Section_1": {
        "display_name": (
            "10x Genomics Visium V1_Breast_Cancer_Block_A_Section_1 "
            "(Human Breast Cancer Section 1)"
        ),
        "attribution": (
            "Public 10x Genomics Visium dataset (V1_Breast_Cancer_Block_A_Section_1, "
            "https://www.10xgenomics.com/datasets/"
            "human-breast-cancer-block-a-section-1-1-standard-1-1-0)"
        ),
        "matrix_url": (
            "https://cf.10xgenomics.com/samples/spatial-exp/1.1.0/"
            "V1_Breast_Cancer_Block_A_Section_1/"
            "V1_Breast_Cancer_Block_A_Section_1_filtered_feature_bc_matrix.tar.gz"
        ),
        "spatial_url": (
            "https://cf.10xgenomics.com/samples/spatial-exp/1.1.0/"
            "V1_Breast_Cancer_Block_A_Section_1/"
            "V1_Breast_Cancer_Block_A_Section_1_spatial.tar.gz"
        ),
    },
}

PRIMARY_SAMPLE_ID = "V1_Human_Lymph_Node"
FALLBACK_SAMPLE_ID = "V1_Breast_Cancer_Block_A_Section_1"

# Ruifrok & Johnston (2001) standard H&E optical-density stain matrix (rows: H, E, Residual)
_HE_STAIN_MATRIX = np.array(
    [
        [0.650, 0.704, 0.286],  # Hematoxylin
        [0.072, 0.990, 0.105],  # Eosin
        [0.268, 0.570, 0.776],  # Residual / background
    ],
    dtype=np.float64,
)
_HE_STAIN_MATRIX = _HE_STAIN_MATRIX / np.linalg.norm(
    _HE_STAIN_MATRIX, axis=1, keepdims=True
)
_HE_DECONV_INV = np.linalg.inv(_HE_STAIN_MATRIX)


@dataclass
class RealHumanVisiumBundle:
    """Loaded human Visium expression, spatial coordinates, and H&E hires image."""

    sample_id: str
    dataset: SpatialTissueDataset
    hires_image: np.ndarray  # (H, W, 3) uint8 RGB
    hires_scalef: float
    spot_diameter_fullres: float
    pixel_coords_fullres: np.ndarray  # (n_spots, 2) as (x=col_fullres, y=row_fullres)
    raw_stats: dict[str, int]


def download_human_visium_sample(
    cache_root: Path,
    sample_id: str = PRIMARY_SAMPLE_ID,
    fallback_sample_id: str = FALLBACK_SAMPLE_ID,
) -> tuple[str, Path, Path]:
    """Download and extract compact 10x Genomics human Visium Matrix Market + spatial files.

    Never downloads full-resolution TIFFs (`include_hires_tiff=False` equivalent); uses
    `tissue_hires_image.png` and `scalefactors_json.json` from `spatial.tar.gz`.
    """
    candidates = [sample_id]
    if fallback_sample_id and fallback_sample_id != sample_id:
        candidates.append(fallback_sample_id)

    last_error: Exception | None = None
    for sid in candidates:
        meta = HUMAN_VISIUM_SAMPLES[sid]
        sample_dir = cache_root / sid
        sample_dir.mkdir(parents=True, exist_ok=True)
        matrix_dir = sample_dir / "filtered_feature_bc_matrix"
        spatial_dir = sample_dir / "spatial"
        try:
            if not (matrix_dir / "matrix.mtx.gz").exists():
                tgz_path = sample_dir / "filtered_feature_bc_matrix.tar.gz"
                if not tgz_path.exists():
                    req = urllib.request.Request(
                        meta["matrix_url"], headers={"User-Agent": "Mozilla/5.0"}
                    )
                    with (
                        urllib.request.urlopen(req, timeout=180) as resp,
                        tgz_path.open("wb") as out,
                    ):
                        out.write(resp.read())
                with tarfile.open(tgz_path, "r:gz") as tar:
                    tar.extractall(sample_dir)

            if not (
                (spatial_dir / "tissue_positions_list.csv").exists()
                and (spatial_dir / "tissue_hires_image.png").exists()
                and (spatial_dir / "scalefactors_json.json").exists()
            ):
                tgz_path = sample_dir / "spatial.tar.gz"
                if not tgz_path.exists():
                    req = urllib.request.Request(
                        meta["spatial_url"], headers={"User-Agent": "Mozilla/5.0"}
                    )
                    with (
                        urllib.request.urlopen(req, timeout=180) as resp,
                        tgz_path.open("wb") as out,
                    ):
                        out.write(resp.read())
                with tarfile.open(tgz_path, "r:gz") as tar:
                    tar.extractall(sample_dir)

            return sid, matrix_dir, spatial_dir
        except Exception as exc:  # pragma: no cover - network fallback path
            last_error = exc
            continue

    raise RuntimeError(
        f"Failed to download human Visium dataset ({candidates}): {last_error}"
    )


def _read_mtx_gz(path: Path, n_genes: int, n_spots: int) -> np.ndarray:
    """Read a gzipped Matrix Market coordinate file into a dense (n_genes, n_spots) float32 array."""
    mat = np.zeros((n_genes, n_spots), dtype=np.float32)
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        header_parsed = False
        for line in fh:
            if not line or line.startswith("%"):
                continue
            parts = line.split()
            if not header_parsed:
                header_parsed = True
                continue
            r, c, v = int(parts[0]) - 1, int(parts[1]) - 1, float(parts[2])
            mat[r, c] = v
    return mat


def load_human_visium_bundle(
    matrix_dir: Path,
    spatial_dir: Path,
    sample_id: str = PRIMARY_SAMPLE_ID,
    n_top_genes: int = 300,
) -> RealHumanVisiumBundle:
    """Load 10x Genomics human Visium Matrix Market, spatial positions, and hires H&E PNG."""
    with gzip.open(matrix_dir / "barcodes.tsv.gz", "rt", encoding="utf-8") as fh:
        barcodes = [line.strip() for line in fh if line.strip()]

    with gzip.open(matrix_dir / "features.tsv.gz", "rt", encoding="utf-8") as fh:
        features = [line.strip().split("\t") for line in fh if line.strip()]
    gene_names = [row[1] if len(row) > 1 else row[0] for row in features]

    n_genes_raw = len(gene_names)
    n_spots_raw = len(barcodes)
    mat_gxs = _read_mtx_gz(matrix_dir / "matrix.mtx.gz", n_genes_raw, n_spots_raw)

    pos_df = pd.read_csv(
        spatial_dir / "tissue_positions_list.csv",
        header=None,
        names=[
            "barcode",
            "in_tissue",
            "array_row",
            "array_col",
            "pxl_row_in_fullres",
            "pxl_col_in_fullres",
        ],
    ).set_index("barcode")
    pos_aligned = pos_df.loc[barcodes]
    in_tissue_mask = pos_aligned["in_tissue"].to_numpy() == 1

    barcodes_in = [b for b, keep in zip(barcodes, in_tissue_mask, strict=True) if keep]
    mat_in = mat_gxs[:, in_tissue_mask]  # (n_genes_raw, n_spots_in)
    pos_in = pos_aligned.loc[barcodes_in]

    # Preserve human mitochondrial genes (MT-) + top variable genes
    is_mt = np.array([g.upper().startswith("MT-") for g in gene_names], dtype=bool)
    gene_totals = mat_in.sum(axis=1)
    gene_vars = mat_in.var(axis=1)
    expressed_non_mt = np.where((gene_totals >= 10) & (~is_mt))[0]
    top_order = expressed_non_mt[np.argsort(gene_vars[expressed_non_mt])[::-1]][
        :n_top_genes
    ]
    mt_idx = np.where(is_mt & (gene_totals > 0))[0]
    keep_idx = np.unique(np.concatenate([top_order, mt_idx]))

    seen: dict[str, int] = {}
    selected_genes: list[str] = []
    for idx in keep_idx:
        g = gene_names[int(idx)]
        if g in seen:
            seen[g] += 1
            selected_genes.append(f"{g}_{seen[g]}")
        else:
            seen[g] = 0
            selected_genes.append(g)

    counts_df = pd.DataFrame(
        mat_in[keep_idx, :].T.astype(np.float64),
        index=barcodes_in,
        columns=selected_genes,
    )

    pixel_coords_fullres = pos_in[
        ["pxl_col_in_fullres", "pxl_row_in_fullres"]
    ].to_numpy(dtype=np.float64)

    scalefactors = json.loads(
        (spatial_dir / "scalefactors_json.json").read_text(encoding="utf-8")
    )
    hires_scalef = float(scalefactors["tissue_hires_scalef"])
    spot_diameter_fullres = float(scalefactors.get("spot_diameter_fullres", 89.0))

    with Image.open(spatial_dir / "tissue_hires_image.png") as img:
        hires_image = np.asarray(img.convert("RGB"), dtype=np.uint8)

    domains = pd.Series("Tissue", index=barcodes_in, name="domain")
    dataset = SpatialTissueDataset(
        counts=counts_df,
        coords=pixel_coords_fullres.copy(),
        domains=domains,
        platform=f"10x_Visium_{sample_id}",
    )
    raw_stats = {
        "n_spots_raw": n_spots_raw,
        "n_spots_in_tissue": len(barcodes_in),
        "n_genes_raw": n_genes_raw,
        "n_genes_selected": len(selected_genes),
        "hires_image_height": int(hires_image.shape[0]),
        "hires_image_width": int(hires_image.shape[1]),
    }
    return RealHumanVisiumBundle(
        sample_id=sample_id,
        dataset=dataset,
        hires_image=hires_image,
        hires_scalef=hires_scalef,
        spot_diameter_fullres=spot_diameter_fullres,
        pixel_coords_fullres=pixel_coords_fullres,
        raw_stats=raw_stats,
    )


def _sobel_gradient_magnitude(gray: np.ndarray) -> np.ndarray:
    """Compute 3x3 Sobel gradient magnitude on a 2D float64 patch in pure NumPy."""
    if gray.shape[0] < 3 or gray.shape[1] < 3:
        return np.zeros_like(gray, dtype=np.float64)
    p = np.pad(gray, 1, mode="edge")
    gx = (
        -p[:-2, :-2]
        + p[:-2, 2:]
        - 2.0 * p[1:-1, :-2]
        + 2.0 * p[1:-1, 2:]
        - p[2:, :-2]
        + p[2:, 2:]
    )
    gy = (
        -p[:-2, :-2]
        - 2.0 * p[:-2, 1:-1]
        - p[:-2, 2:]
        + p[2:, :-2]
        + 2.0 * p[2:, 1:-1]
        + p[2:, 2:]
    )
    return np.hypot(gx, gy)


def extract_hne_patch_features(
    hires_image: np.ndarray,
    pixel_coords_fullres: np.ndarray,
    hires_scalef: float,
    spot_barcodes: list[str] | pd.Index,
    patch_radius_px: int = 8,
) -> pd.DataFrame:
    """Crop fixed-radius real RGB H&E patches per spot and compute deterministic pathology features.

    Features per spot (strictly derived from real H&E RGB pixels — zero expression leakage):
    - RGB mean, std, q10, q50, q90 per channel (15 features)
    - Optical-density Hematoxylin & Eosin stain proxy channels: H mean/std/q90,
      E mean/std/q90, H/E ratio mean (7 features)
    - Local Sobel gradient texture magnitude: mean, std, q90 (3 features)
    - Grayscale intensity mean, variance, and RGB color saturation mean (3 features)
    Total: 28 deterministic H&E pathology features.
    """
    h, w, _ = hires_image.shape
    rows: list[dict[str, float]] = []

    for idx in range(pixel_coords_fullres.shape[0]):
        cx = round(float(pixel_coords_fullres[idx, 0]) * hires_scalef)
        cy = round(float(pixel_coords_fullres[idx, 1]) * hires_scalef)
        y0 = max(0, cy - patch_radius_px)
        y1 = min(h, cy + patch_radius_px + 1)
        x0 = max(0, cx - patch_radius_px)
        x1 = min(w, cx + patch_radius_px + 1)

        if y1 <= y0 or x1 <= x0:
            patch = hires_image[
                max(0, min(cy, h - 1)) : max(1, min(cy + 1, h)),
                max(0, min(cx, w - 1)) : max(1, min(cx + 1, w)),
                :,
            ]
        else:
            patch = hires_image[y0:y1, x0:x1, :]

        rgb = patch.astype(np.float64) / 255.0
        feat: dict[str, float] = {}

        for ch_i, ch_name in enumerate(("r", "g", "b")):
            vals = rgb[:, :, ch_i].ravel()
            feat[f"rgb_{ch_name}_mean"] = float(np.mean(vals))
            feat[f"rgb_{ch_name}_std"] = float(np.std(vals))
            q10, q50, q90 = np.quantile(vals, [0.10, 0.50, 0.90])
            feat[f"rgb_{ch_name}_q10"] = float(q10)
            feat[f"rgb_{ch_name}_q50"] = float(q50)
            feat[f"rgb_{ch_name}_q90"] = float(q90)

        # Optical-density Hematoxylin / Eosin stain proxy channels
        od = -np.log10(np.clip(rgb.reshape(-1, 3), 1e-4, 1.0))
        stains = od @ _HE_DECONV_INV
        h_ch = stains[:, 0]
        e_ch = stains[:, 1]
        feat["od_hematoxylin_mean"] = float(np.mean(h_ch))
        feat["od_hematoxylin_std"] = float(np.std(h_ch))
        feat["od_hematoxylin_q90"] = float(np.quantile(h_ch, 0.90))
        feat["od_eosin_mean"] = float(np.mean(e_ch))
        feat["od_eosin_std"] = float(np.std(e_ch))
        feat["od_eosin_q90"] = float(np.quantile(e_ch, 0.90))
        feat["od_he_ratio"] = float(
            np.mean(h_ch) / (abs(float(np.mean(e_ch))) + 1e-4)
        )

        # Local Sobel gradient texture magnitude & intensity variance
        gray = 0.299 * rgb[:, :, 0] + 0.587 * rgb[:, :, 1] + 0.114 * rgb[:, :, 2]
        grad = _sobel_gradient_magnitude(gray).ravel()
        feat["sobel_grad_mean"] = float(np.mean(grad))
        feat["sobel_grad_std"] = float(np.std(grad))
        feat["sobel_grad_q90"] = float(np.quantile(grad, 0.90))
        feat["gray_intensity_mean"] = float(np.mean(gray))
        feat["gray_intensity_var"] = float(np.var(gray))

        # Color saturation proxy (max - min) / (max + eps)
        c_max = np.max(rgb, axis=2)
        c_min = np.min(rgb, axis=2)
        sat = (c_max - c_min) / (c_max + 1e-6)
        feat["color_saturation_mean"] = float(np.mean(sat))

        rows.append(feat)

    return pd.DataFrame(rows, index=list(spot_barcodes))


def _pearson_r(y_true: np.ndarray, y_pred: np.ndarray) -> float:
    yt = y_true - float(np.mean(y_true))
    yp = y_pred - float(np.mean(y_pred))
    denom = float(np.sqrt(np.sum(yt**2) * np.sum(yp**2)))
    return float(np.sum(yt * yp) / denom) if denom > 1e-12 else 0.0


def _average_ranks(x: np.ndarray) -> np.ndarray:
    order = np.argsort(x, kind="mergesort")
    ranks = np.empty_like(order, dtype=np.float64)
    sorted_x = x[order]
    n = len(x)
    i = 0
    while i < n:
        j = i
        while j + 1 < n and sorted_x[j + 1] == sorted_x[i]:
            j += 1
        avg_rank = 0.5 * (i + j) + 1.0
        ranks[order[i : j + 1]] = avg_rank
        i = j + 1
    return ranks


def _spearman_rho(y_true: np.ndarray, y_pred: np.ndarray) -> float:
    return _pearson_r(_average_ranks(y_true), _average_ranks(y_pred))


def _r2_score(y_true: np.ndarray, y_pred: np.ndarray) -> float:
    ss_res = float(np.sum((y_true - y_pred) ** 2))
    ss_tot = float(np.sum((y_true - float(np.mean(y_true))) ** 2))
    return float(1.0 - ss_res / ss_tot) if ss_tot > 1e-12 else 0.0


def _top_quartile_auroc(y_true: np.ndarray, y_score: np.ndarray) -> float:
    """Compute ROC-AUC for classifying top-quartile expression spots."""
    threshold = float(np.quantile(y_true, 0.75))
    y_bin = (y_true >= threshold).astype(int)
    n_pos = int(np.sum(y_bin == 1))
    n_neg = int(np.sum(y_bin == 0))
    if n_pos == 0 or n_neg == 0:
        return 0.5
    ranks = _average_ranks(y_score)
    rank_sum_pos = float(np.sum(ranks[y_bin == 1]))
    auc = (rank_sum_pos - n_pos * (n_pos + 1) / 2.0) / (n_pos * n_neg)
    return float(np.clip(auc, 0.0, 1.0))


def _kfold_ridge_oof(
    x_mat: np.ndarray,
    y_mat: np.ndarray,
    n_splits: int = 5,
    alpha: float = 10.0,
    seed: int = 42,
) -> np.ndarray:
    """K-fold CV regularized Ridge regression in pure NumPy with per-fold standardization."""
    n_samples, n_features = x_mat.shape
    n_targets = y_mat.shape[1]
    rng = np.random.default_rng(seed)
    perm = rng.permutation(n_samples)
    folds = np.array_split(perm, n_splits)
    oof_pred = np.zeros((n_samples, n_targets), dtype=np.float64)

    reg = alpha * np.eye(n_features + 1, dtype=np.float64)
    reg[0, 0] = 0.0  # Do not penalize intercept

    for val_idx in folds:
        train_mask = np.ones(n_samples, dtype=bool)
        train_mask[val_idx] = False
        x_tr = x_mat[train_mask]
        y_tr = y_mat[train_mask]
        x_va = x_mat[val_idx]

        mean = x_tr.mean(axis=0, keepdims=True)
        std = x_tr.std(axis=0, keepdims=True)
        std = np.where(std > 1e-8, std, 1.0)

        x_tr_s = (x_tr - mean) / std
        x_va_s = (x_va - mean) / std

        x_tr_aug = np.hstack([np.ones((x_tr_s.shape[0], 1)), x_tr_s])
        x_va_aug = np.hstack([np.ones((x_va_s.shape[0], 1)), x_va_s])

        w = np.linalg.solve(x_tr_aug.T @ x_tr_aug + reg, x_tr_aug.T @ y_tr)
        oof_pred[val_idx] = x_va_aug @ w

    return oof_pred


def evaluate_hne_to_expression_cv(
    hne_features: pd.DataFrame,
    log_expr: pd.DataFrame,
    target_genes: list[str],
    n_splits: int = 5,
    alpha: float = 10.0,
    seed: int = 42,
) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, Any]]:
    """Run K-fold CV Ridge regression predicting target genes from H&E features + shuffled control."""
    x_mat = hne_features.to_numpy(dtype=np.float64)
    y_mat = log_expr[target_genes].to_numpy(dtype=np.float64)

    oof_real = _kfold_ridge_oof(
        x_mat, y_mat, n_splits=n_splits, alpha=alpha, seed=seed
    )

    # Shuffled-label negative control (permute rows of Y)
    rng = np.random.default_rng(seed + 1000)
    shuf_idx = rng.permutation(y_mat.shape[0])
    y_shuf = y_mat[shuf_idx]
    oof_shuf = _kfold_ridge_oof(
        x_mat, y_shuf, n_splits=n_splits, alpha=alpha, seed=seed
    )

    records: list[dict[str, Any]] = []
    for i, gene in enumerate(target_genes):
        yt = y_mat[:, i]
        yp = oof_real[:, i]
        ys = y_shuf[:, i]
        yps = oof_shuf[:, i]
        records.append(
            {
                "gene": gene,
                "pearson_r": round(_pearson_r(yt, yp), 4),
                "spearman_rho": round(_spearman_rho(yt, yp), 4),
                "r2": round(_r2_score(yt, yp), 4),
                "auroc": round(_top_quartile_auroc(yt, yp), 4),
                "shuffled_pearson_r": round(_pearson_r(ys, yps), 4),
                "shuffled_auroc": round(_top_quartile_auroc(ys, yps), 4),
            }
        )

    metrics_df = (
        pd.DataFrame(records)
        .sort_values("pearson_r", ascending=False)
        .reset_index(drop=True)
    )
    oof_df = pd.DataFrame(oof_real, index=log_expr.index, columns=target_genes)

    summary = {
        "n_spots_evaluated": int(x_mat.shape[0]),
        "n_hne_features": int(x_mat.shape[1]),
        "n_target_genes": len(target_genes),
        "n_cv_folds": n_splits,
        "ridge_alpha": alpha,
        "mean_pearson_r": round(float(metrics_df["pearson_r"].mean()), 4),
        "mean_spearman_rho": round(float(metrics_df["spearman_rho"].mean()), 4),
        "mean_r2": round(float(metrics_df["r2"].mean()), 4),
        "mean_auroc": round(float(metrics_df["auroc"].mean()), 4),
        "shuffled_mean_pearson_r": round(
            float(metrics_df["shuffled_pearson_r"].mean()), 4
        ),
        "shuffled_mean_auroc": round(float(metrics_df["shuffled_auroc"].mean()), 4),
        "top_predicted_gene": str(metrics_df.iloc[0]["gene"]),
        "top_predicted_pearson_r": float(metrics_df.iloc[0]["pearson_r"]),
        "top_predicted_auroc": float(metrics_df.iloc[0]["auroc"]),
    }
    return oof_df, metrics_df, summary


def render_real_human_hne_figure(
    hires_image: np.ndarray,
    pixel_coords_fullres: np.ndarray,
    hires_scalef: float,
    log_expr: pd.DataFrame,
    oof_preds: pd.DataFrame,
    metrics_df: pd.DataFrame,
    sample_id: str,
    out_dir: Path,
) -> dict[str, str]:
    """Render 300-DPI 3-panel real human H&E-to-spatial-expression figure (PNG & SVG)."""
    top_gene = str(metrics_df.iloc[0]["gene"])
    top_r = float(metrics_df.iloc[0]["pearson_r"])
    top_auc = float(metrics_df.iloc[0]["auroc"])

    coords_hires = pixel_coords_fullres * hires_scalef
    fig = plt.figure(figsize=(16.5, 5.4), dpi=300)
    gs = fig.add_gridspec(1, 4, width_ratios=[1.15, 1.0, 1.0, 1.35], wspace=0.28)

    # Panel A: Real Human H&E Tissue Section
    ax0 = fig.add_subplot(gs[0, 0])
    ax0.imshow(hires_image)
    ax0.scatter(
        coords_hires[:, 0],
        coords_hires[:, 1],
        s=1.8,
        c="#00e5ff",
        alpha=0.28,
        linewidths=0,
    )
    ax0.set_title(
        f"A. Real Human H&E Tissue ({sample_id})\n{len(coords_hires):,} QC-passed Visium spots",
        fontsize=9.5,
        fontweight="bold",
    )
    ax0.set_axis_off()

    # Panel B1 & B2: Ground-Truth vs H&E-Predicted Spatial Expression of Top-Predicted Marker
    y_true = log_expr[top_gene].to_numpy(dtype=np.float64)
    y_pred = oof_preds[top_gene].to_numpy(dtype=np.float64)
    vmin = float(np.quantile(y_true, 0.02))
    vmax = float(np.quantile(y_true, 0.98))

    ax1 = fig.add_subplot(gs[0, 1])
    sc1 = ax1.scatter(
        coords_hires[:, 0],
        coords_hires[:, 1],
        c=y_true,
        cmap="viridis",
        s=5.5,
        vmin=vmin,
        vmax=vmax,
        edgecolors="none",
    )
    ax1.invert_yaxis()
    ax1.set_aspect("equal")
    ax1.set_title(
        f"B1. Ground-Truth {top_gene}\n(log1p normalized)",
        fontsize=9.5,
        fontweight="bold",
    )
    ax1.set_xticks([])
    ax1.set_yticks([])
    plt.colorbar(sc1, ax=ax1, fraction=0.046, pad=0.04)

    ax2 = fig.add_subplot(gs[0, 2])
    sc2 = ax2.scatter(
        coords_hires[:, 0],
        coords_hires[:, 1],
        c=y_pred,
        cmap="viridis",
        s=5.5,
        vmin=vmin,
        vmax=vmax,
        edgecolors="none",
    )
    ax2.invert_yaxis()
    ax2.set_aspect("equal")
    ax2.set_title(
        f"B2. H&E-Predicted {top_gene}\n(5-fold CV r={top_r:.3f}, AUROC={top_auc:.3f})",
        fontsize=9.5,
        fontweight="bold",
    )
    ax2.set_xticks([])
    ax2.set_yticks([])
    plt.colorbar(sc2, ax=ax2, fraction=0.046, pad=0.04)

    # Panel C: Per-Gene Pearson r + AUROC vs Shuffled Negative Control
    ax3 = fig.add_subplot(gs[0, 3])
    plot_df = metrics_df.head(10).iloc[::-1]
    y_pos = np.arange(len(plot_df))
    h_bar = 0.28
    ax3.barh(
        y_pos + h_bar,
        plot_df["pearson_r"],
        height=h_bar,
        color="#1f77b4",
        label="H&E Pearson r",
    )
    ax3.barh(
        y_pos,
        plot_df["auroc"],
        height=h_bar,
        color="#2ca02c",
        label="H&E Top-Q AUROC",
    )
    ax3.barh(
        y_pos - h_bar,
        plot_df["shuffled_pearson_r"],
        height=h_bar,
        color="#7f7f7f",
        label="Shuffled Ctrl r",
    )
    ax3.axvline(0.0, color="black", linewidth=0.7)
    ax3.set_yticks(y_pos)
    ax3.set_yticklabels(plot_df["gene"], fontsize=8.5)
    ax3.set_xlabel("Score (5-fold CV)", fontsize=9)
    ax3.set_title(
        "C. Per-Gene H&E Prediction vs Shuffled Control",
        fontsize=9.5,
        fontweight="bold",
    )
    ax3.legend(fontsize=7.5, loc="lower right", frameon=True)
    ax3.grid(axis="x", linestyle="--", alpha=0.35)

    fig.suptitle(
        "Real Human 10x Genomics Visium H&E Histology-to-Spatial-Expression Pathology Pipeline",
        fontsize=11.5,
        fontweight="bold",
        y=0.99,
    )
    plt.tight_layout(rect=(0, 0, 1, 0.94))

    out_dir.mkdir(parents=True, exist_ok=True)
    png_path = out_dir / "real_human_hne_visium_pathology.png"
    svg_path = out_dir / "real_human_hne_visium_pathology.svg"
    fig.savefig(png_path, dpi=300)
    fig.savefig(svg_path)
    plt.close(fig)
    return {"png": str(png_path), "svg": str(svg_path)}


def run_real_human_hne_visium_pipeline(
    cache_dir: Path = Path("data/cache"),
    out_dir: Path = Path("output/spatial_biology_run"),
    sample_id: str = PRIMARY_SAMPLE_ID,
    n_top_genes: int = 120,
    n_target_svgs: int = 10,
    patch_radius_px: int = 8,
    n_cv_folds: int = 5,
    ridge_alpha: float = 10.0,
    seed: int = 42,
    bundle: RealHumanVisiumBundle | None = None,
) -> dict[str, Any]:
    """Execute the full real human Visium H&E-to-spatial-expression pipeline."""
    if bundle is None:
        resolved_id, matrix_dir, spatial_dir = download_human_visium_sample(
            cache_dir, sample_id=sample_id
        )
        bundle = load_human_visium_bundle(
            matrix_dir, spatial_dir, sample_id=resolved_id, n_top_genes=n_top_genes
        )

    # 1. Deterministic Spatial QC (counts/spot, genes/spot, mitochondrial %)
    qc_dataset, qc_df = compute_spatial_qc(
        bundle.dataset,
        min_counts=100,
        min_genes=20,
        max_pct_mt=35.0,
    )
    qc_barcodes = list(qc_dataset.counts.index)
    qc_pixel_coords = qc_dataset.coords.copy()
    qc_passed_df = qc_df.loc[qc_df["qc_pass"]]
    qc_summary: dict[str, Any] = {
        "n_spots_before_qc": len(qc_df),
        "n_spots_passed": len(qc_passed_df),
        "n_spots_filtered": len(qc_df) - len(qc_passed_df),
        "median_counts_per_spot": round(float(qc_passed_df["total_counts"].median()), 2),
        "median_genes_per_spot": round(
            float(qc_passed_df["n_genes_by_counts"].median()), 2
        ),
        "median_pct_mt": round(float(qc_passed_df["pct_counts_mt"].median()), 2),
    }

    # Log-normalize counts (log1p CPM-10k)
    totals = qc_dataset.counts.sum(axis=1).to_numpy(dtype=np.float64)[:, None]
    log_norm = pd.DataFrame(
        np.log1p(qc_dataset.counts.to_numpy(dtype=np.float64) / np.maximum(totals, 1.0) * 1e4),
        index=qc_dataset.counts.index,
        columns=qc_dataset.counts.columns,
    )

    # 2. Spatial k-NN graph & Moran's I spatial autocorrelation
    weights = build_spatial_neighbors(qc_dataset.coords, n_neighbors=6)
    # Exclude mitochondrial genes from SVG prediction targets
    non_mt_genes = [
        g for g in qc_dataset.counts.columns if not g.upper().startswith("MT-")
    ]
    morans_df = compute_morans_i(
        qc_dataset.counts[non_mt_genes],
        weights,
        n_perms=49,
        seed=seed,
    )
    top_svgs = morans_df.head(n_target_svgs)["gene"].tolist()

    # 3. Real H&E Histology Patch Feature Extraction
    hne_features = extract_hne_patch_features(
        hires_image=bundle.hires_image,
        pixel_coords_fullres=qc_pixel_coords,
        hires_scalef=bundle.hires_scalef,
        spot_barcodes=qc_barcodes,
        patch_radius_px=patch_radius_px,
    )

    # 4. K-fold CV Ridge Regression predicting top spatially variable human genes from H&E
    oof_preds, per_gene_metrics, cv_summary = evaluate_hne_to_expression_cv(
        hne_features=hne_features,
        log_expr=log_norm,
        target_genes=top_svgs,
        n_splits=n_cv_folds,
        alpha=ridge_alpha,
        seed=seed,
    )

    # 5. Export 300-DPI figure & metrics JSON
    fig_paths = render_real_human_hne_figure(
        hires_image=bundle.hires_image,
        pixel_coords_fullres=qc_pixel_coords,
        hires_scalef=bundle.hires_scalef,
        log_expr=log_norm,
        oof_preds=oof_preds,
        metrics_df=per_gene_metrics,
        sample_id=bundle.sample_id,
        out_dir=out_dir,
    )

    sample_meta = HUMAN_VISIUM_SAMPLES.get(
        bundle.sample_id,
        {
            "display_name": bundle.sample_id,
            "attribution": "In-memory / custom Visium dataset",
        },
    )
    metrics_payload: dict[str, Any] = {
        "pipeline_version": "1.4.0",
        "is_real_human_tissue": True,
        "include_hires_tiff": False,
        "sample_id": bundle.sample_id,
        "dataset_name": sample_meta["display_name"],
        "attribution": sample_meta["attribution"],
        "raw_stats": bundle.raw_stats,
        "qc_summary": qc_summary,
        "patch_extraction": {
            "patch_radius_px": patch_radius_px,
            "hires_scalef": bundle.hires_scalef,
            "n_hne_features": int(hne_features.shape[1]),
            "feature_names": list(hne_features.columns),
        },
        "top_morans_i_svgs": morans_df.head(n_target_svgs).to_dict(orient="records"),
        "hne_prediction_summary": cv_summary,
        "per_gene_hne_metrics": per_gene_metrics.to_dict(orient="records"),
        "figures": fig_paths,
    }

    out_dir.mkdir(parents=True, exist_ok=True)
    metrics_path = out_dir / "real_human_hne_visium_metrics.json"
    metrics_path.write_text(json.dumps(metrics_payload, indent=2), encoding="utf-8")
    metrics_payload["metrics_json"] = str(metrics_path)
    return metrics_payload


if __name__ == "__main__":  # pragma: no cover
    res = run_real_human_hne_visium_pipeline()
    print(
        json.dumps(
            {
                "sample_id": res["sample_id"],
                "raw_stats": res["raw_stats"],
                "qc_summary": res["qc_summary"],
                "top_3_morans_i": res["top_morans_i_svgs"][:3],
                "hne_prediction_summary": res["hne_prediction_summary"],
                "metrics_json": res["metrics_json"],
                "figures": res["figures"],
            },
            indent=2,
        )
    )
