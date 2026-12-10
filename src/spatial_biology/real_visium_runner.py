"""Real 10x Genomics Visium Tissue Spatial Transcriptomics Pipeline (v1.3.0)."""

from __future__ import annotations

import gzip
import json
import tarfile
import urllib.request
from pathlib import Path
from typing import Any

import matplotlib
import numpy as np
import pandas as pd

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from src.spatial_biology.spatial_qc_pipeline import (
    SpatialTissueDataset,
    build_spatial_neighbors,
    compute_morans_i,
    compute_neighborhood_enrichment,
    compute_spatial_qc,
)

VISIUM_DATASET_NAME = "10x Genomics Visium V1_Adult_Mouse_Brain (Mouse Brain Coronal Section)"
VISIUM_ATTRIBUTION = (
    "Public 10x Genomics Visium dataset (V1_Adult_Mouse_Brain, "
    "https://www.10xgenomics.com/datasets/mouse-brain-section-coronal-1-standard-1-1-0)"
)
VISIUM_URLS = {
    "matrix": (
        "https://cf.10xgenomics.com/samples/spatial-exp/1.1.0/"
        "V1_Adult_Mouse_Brain/V1_Adult_Mouse_Brain_filtered_feature_bc_matrix.tar.gz"
    ),
    "spatial": (
        "https://cf.10xgenomics.com/samples/spatial-exp/1.1.0/"
        "V1_Adult_Mouse_Brain/V1_Adult_Mouse_Brain_spatial.tar.gz"
    ),
}


def download_visium_dataset(cache_dir: Path) -> tuple[Path, Path]:
    """Download and extract 10x Genomics Visium Matrix Market and spatial files into cache_dir."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    matrix_dir = cache_dir / "filtered_feature_bc_matrix"
    spatial_dir = cache_dir / "spatial"

    if not (matrix_dir / "matrix.mtx.gz").exists():
        tgz_path = cache_dir / "filtered_feature_bc_matrix.tar.gz"
        if not tgz_path.exists():
            req = urllib.request.Request(VISIUM_URLS["matrix"], headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=120) as resp, tgz_path.open("wb") as out:
                out.write(resp.read())
        with tarfile.open(tgz_path, "r:gz") as tar:
            tar.extractall(cache_dir)

    if not (spatial_dir / "tissue_positions_list.csv").exists():
        tgz_path = cache_dir / "spatial.tar.gz"
        if not tgz_path.exists():
            req = urllib.request.Request(VISIUM_URLS["spatial"], headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=120) as resp, tgz_path.open("wb") as out:
                out.write(resp.read())
        with tarfile.open(tgz_path, "r:gz") as tar:
            tar.extractall(cache_dir)

    return matrix_dir, spatial_dir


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


def _kmeans_numpy(x: np.ndarray, k: int, seed: int = 42, n_iter: int = 25) -> np.ndarray:
    """Simple deterministic Lloyd k-means clustering in pure NumPy."""
    rng = np.random.default_rng(seed)
    idx = rng.choice(len(x), size=k, replace=False)
    centroids = x[idx].copy()
    labels = np.zeros(len(x), dtype=int)
    for _ in range(n_iter):
        dists = np.linalg.norm(x[:, None, :] - centroids[None, :, :], axis=2)
        new_labels = np.argmin(dists, axis=1)
        if np.array_equal(new_labels, labels):
            break
        labels = new_labels
        for j in range(k):
            mask = labels == j
            if np.any(mask):
                centroids[j] = x[mask].mean(axis=0)
    return labels


def load_visium_matrix_market(
    matrix_dir: Path,
    spatial_dir: Path,
    n_top_genes: int = 400,
    n_clusters: int = 6,
    seed: int = 42,
) -> tuple[SpatialTissueDataset, dict[str, int]]:
    """Load 10x Genomics Matrix Market + tissue_positions_list.csv into SpatialTissueDataset."""
    with gzip.open(matrix_dir / "barcodes.tsv.gz", "rt", encoding="utf-8") as fh:
        barcodes = [line.strip() for line in fh if line.strip()]

    with gzip.open(matrix_dir / "features.tsv.gz", "rt", encoding="utf-8") as fh:
        features = [line.strip().split("\t") for line in fh if line.strip()]
    gene_names = [row[1] if len(row) > 1 else row[0] for row in features]

    # Deduplicate gene symbols if needed
    seen: dict[str, int] = {}
    unique_genes: list[str] = []
    for g in gene_names:
        if g in seen:
            seen[g] += 1
            unique_genes.append(f"{g}_{seen[g]}")
        else:
            seen[g] = 0
            unique_genes.append(g)

    mat_dense = _read_mtx_gz(matrix_dir / "matrix.mtx.gz", len(unique_genes), len(barcodes))

    pos_df = pd.read_csv(
        spatial_dir / "tissue_positions_list.csv",
        header=None,
        names=["barcode", "in_tissue", "array_row", "array_col", "pxl_row", "pxl_col"],
    )
    pos_df = pos_df[pos_df["in_tissue"] == 1].set_index("barcode")

    common_barcodes = [b for b in barcodes if b in pos_df.index]
    barcode_idx = [barcodes.index(b) for b in common_barcodes]
    dense_all = mat_dense[:, barcode_idx].T  # spots x genes
    lib_size = np.maximum(dense_all.sum(axis=1, keepdims=True), 1.0)
    log_norm = np.log1p((dense_all / lib_size) * 1e4)
    gene_var = log_norm.var(axis=0)

    # Always retain mitochondrial genes if present for QC
    mt_indices = [i for i, g in enumerate(unique_genes) if g.upper().startswith(("MT-", "MT_"))]
    top_idx = list(np.argsort(gene_var)[::-1][:n_top_genes])
    selected_idx = sorted(set(top_idx) | set(mt_indices))

    counts_df = pd.DataFrame(
        dense_all[:, selected_idx],
        index=common_barcodes,
        columns=[unique_genes[i] for i in selected_idx],
    )

    coords = pos_df.loc[common_barcodes, ["pxl_col", "pxl_row"]].to_numpy(dtype=float)
    # Flip y-axis so dorsal is up in standard plot orientation
    coords[:, 1] = -coords[:, 1]

    # PCA + k-means clustering on log1p-normalized selected genes
    x_sel = log_norm[:, top_idx]
    x_centered = x_sel - x_sel.mean(axis=0, keepdims=True)
    n_pcs = min(15, x_centered.shape[0] - 1, x_centered.shape[1])
    u, s, _ = np.linalg.svd(x_centered, full_matrices=False)
    pcs = u[:, :n_pcs] * s[:n_pcs]
    labels = _kmeans_numpy(pcs, n_clusters, seed=seed)
    domains = pd.Series([f"Cluster_{lbl}" for lbl in labels], index=common_barcodes, name="domain")

    dataset = SpatialTissueDataset(
        counts=counts_df,
        coords=coords,
        domains=domains,
        platform=VISIUM_DATASET_NAME,
    )
    raw_stats = {
        "n_spots_raw": len(common_barcodes),
        "n_genes_total": len(unique_genes),
        "n_genes_analyzed": len(selected_idx),
    }
    return dataset, raw_stats


def render_real_visium_figure(
    dataset: SpatialTissueDataset,
    morans_df: pd.DataFrame,
    out_png: Path,
    out_svg: Path,
) -> None:
    """Render 300-DPI 3-panel real Visium tissue analysis figure (PNG + SVG)."""
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig, axes = plt.subplots(1, 3, figsize=(16.5, 5.2), dpi=300)

    # Panel A: Spatial clusters
    ax0 = axes[0]
    unique_clusters = sorted(dataset.domains.unique())
    cmap = plt.get_cmap("tab10")
    for idx, cl in enumerate(unique_clusters):
        mask = (dataset.domains == cl).to_numpy()
        ax0.scatter(
            dataset.coords[mask, 0],
            dataset.coords[mask, 1],
            s=8,
            color=cmap(idx % 10),
            label=cl,
            alpha=0.88,
            edgecolors="none",
        )
    ax0.set_title("A. Spatial Transcriptomic Clusters", fontsize=11, fontweight="bold")
    ax0.set_xlabel("Spatial X (px)")
    ax0.set_ylabel("Spatial Y (px)")
    ax0.legend(loc="upper right", fontsize=7, frameon=True, markerscale=1.4)
    ax0.set_aspect("equal", adjustable="datalim")

    # Panel B: Top Spatially Variable Gene expression
    ax1 = axes[1]
    top_gene = str(morans_df.iloc[0]["gene"])
    expr = np.log1p(dataset.counts[top_gene].to_numpy(dtype=float))
    sc = ax1.scatter(
        dataset.coords[:, 0],
        dataset.coords[:, 1],
        c=expr,
        cmap="viridis",
        s=8,
        alpha=0.9,
        edgecolors="none",
    )
    fig.colorbar(sc, ax=ax1, fraction=0.046, pad=0.04, label="log1p(counts)")
    top_i = float(morans_df.iloc[0]["morans_i"])
    ax1.set_title(f"B. Top SVG: {top_gene} (I = {top_i:.3f})", fontsize=11, fontweight="bold")
    ax1.set_xlabel("Spatial X (px)")
    ax1.set_ylabel("Spatial Y (px)")
    ax1.set_aspect("equal", adjustable="datalim")

    # Panel C: Top 12 SVGs by Moran's I
    ax2 = axes[2]
    top12 = morans_df.head(12).iloc[::-1]
    ax2.barh(top12["gene"], top12["morans_i"], color="#2b6cb0", edgecolor="none")
    ax2.set_title("C. Top 12 Spatially Variable Genes", fontsize=11, fontweight="bold")
    ax2.set_xlabel("Moran's I")
    ax2.grid(axis="x", linestyle="--", alpha=0.4)

    fig.suptitle(
        "Real 10x Genomics Visium Tissue Analysis — Mouse Brain Coronal Section",
        fontsize=13,
        fontweight="bold",
        y=0.98,
    )
    fig.text(0.5, 0.01, VISIUM_ATTRIBUTION, ha="center", fontsize=8, color="#4a5568")
    fig.tight_layout(rect=[0, 0.03, 1, 0.94])

    fig.savefig(out_png, dpi=300)
    fig.savefig(out_svg, dpi=300)
    plt.close(fig)


def run_real_visium_pipeline(
    cache_dir: Path | None = None,
    output_dir: Path | None = None,
    matrix_dir: Path | None = None,
    spatial_dir: Path | None = None,
    n_top_genes: int = 400,
    n_clusters: int = 6,
    k_neighbors: int = 6,
    seed: int = 42,
) -> dict[str, Any]:
    """Execute end-to-end real 10x Visium QC, spatial graph, Moran's I, and enrichment."""
    if cache_dir is None:
        cache_dir = Path("data/cache/V1_Adult_Mouse_Brain")
    if output_dir is None:
        output_dir = Path("output/spatial_biology_run")
    output_dir.mkdir(parents=True, exist_ok=True)

    if matrix_dir is None or spatial_dir is None:
        matrix_dir, spatial_dir = download_visium_dataset(cache_dir)

    dataset, raw_stats = load_visium_matrix_market(
        matrix_dir=matrix_dir,
        spatial_dir=spatial_dir,
        n_top_genes=n_top_genes,
        n_clusters=n_clusters,
        seed=seed,
    )

    filtered_ds, qc_df = compute_spatial_qc(
        dataset,
        min_counts=50.0,
        min_genes=10,
        max_pct_mt=35.0,
    )
    weights = build_spatial_neighbors(filtered_ds.coords, n_neighbors=k_neighbors)
    morans_df = compute_morans_i(filtered_ds.counts, weights)
    enrich_df = compute_neighborhood_enrichment(filtered_ds.domains, weights, n_perms=100, seed=seed)

    out_png = output_dir / "real_visium_tissue_analysis.png"
    out_svg = output_dir / "real_visium_tissue_analysis.svg"
    render_real_visium_figure(filtered_ds, morans_df, out_png, out_svg)

    metrics: dict[str, Any] = {
        "dataset": VISIUM_DATASET_NAME,
        "attribution": VISIUM_ATTRIBUTION,
        "n_spots_raw": raw_stats["n_spots_raw"],
        "n_spots_qc": len(filtered_ds.counts),
        "n_genes_total": raw_stats["n_genes_total"],
        "n_genes_analyzed": raw_stats["n_genes_analyzed"],
        "n_clusters": int(filtered_ds.domains.nunique()),
        "k_neighbors": k_neighbors,
        "qc_summary": {
            "median_total_counts": round(float(qc_df["total_counts"].median()), 2),
            "median_genes_per_spot": round(float(qc_df["n_genes_by_counts"].median()), 2),
            "median_pct_mt": round(float(qc_df["pct_counts_mt"].median()), 2),
        },
        "top_svgs": [
            {
                "gene": str(row["gene"]),
                "morans_i": round(float(row["morans_i"]), 4),
                "pval_perm": float(row["pval_perm"]),
                "fdr_bh": float(row["fdr_bh"]),
            }
            for _, row in morans_df.head(15).iterrows()
        ],
        "neighborhood_enrichment_max_z": round(float(enrich_df.to_numpy().max()), 3)
        if not enrich_df.empty
        else 0.0,
        "outputs": {
            "metrics_json": str(output_dir / "real_visium_metrics.json"),
            "figure_png": str(out_png),
            "figure_svg": str(out_svg),
        },
    }

    metrics_path = output_dir / "real_visium_metrics.json"
    metrics_path.write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    return metrics


if __name__ == "__main__":
    result = run_real_visium_pipeline()
    print(json.dumps(result, indent=2))
