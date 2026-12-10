"""Real Human Tissue Spatial GRN Inference & In-Silico Perturbation Pipeline (v1.5.0).

Runs directly on the cached public 10x Genomics Visium `V1_Human_Lymph_Node` dataset
(4,030 QC-passed human spots, zero PHI):
1. Selects top spatially variable human immune & stromal genes (prioritizing canonical
   lymph node markers such as CCL21, IGHG1, IGHG4, TMSB4X, CXCL13, MS4A1, CD74 when
   present).
2. Infers an empirical, L2-regularized gene-to-gene predictor matrix (Ridge) paired with
   regularized partial correlations across all QC-passed human spots.
3. Performs real-matrix in-silico pathway perturbations (e.g., CCL21 paracortex
   knockdown, IGHG1/B-cell axis attenuation) via damped empirical linear response
   propagation with spot-level bootstrap 95% CIs and permuted-graph negative-control
   validation.
4. Exports `real_human_grn_metrics.json` and 300-DPI `real_human_lymph_node_grn.{png,svg}`.

Disclaimer: Computational in-silico perturbation on public 10x Genomics Visium data;
not wet-lab experimental validation. Pure NumPy/Pandas/Matplotlib (zero extra installs).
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

from src.spatial_biology.real_human_hne_visium import (
    HUMAN_VISIUM_SAMPLES,
    PRIMARY_SAMPLE_ID,
    RealHumanVisiumBundle,
    download_human_visium_sample,
    load_human_visium_bundle,
)
from src.spatial_biology.spatial_qc_pipeline import (
    build_spatial_neighbors,
    compute_morans_i,
    compute_spatial_qc,
)

CANONICAL_IMMUNE_STROMAL_GENES: tuple[str, ...] = (
    "CCL21",
    "IGHG1",
    "IGHG4",
    "TMSB4X",
    "CXCL13",
    "MS4A1",
    "CD74",
    "HLA-DRA",
    "IGKC",
    "IGHM",
    "IGLC2",
    "CCL19",
    "COL1A1",
    "COL1A2",
    "VIM",
    "B2M",
)

PERTURBATION_DISCLAIMER = (
    "Computational in-silico linear response perturbation on public 10x Genomics "
    "Visium human lymph node data (zero PHI); not wet-lab experimental validation."
)


@dataclass
class EmpiricalGRNResult:
    """Empirical regularized human spatial GRN matrices and edge table."""

    genes: list[str]
    morans_i: dict[str, float]
    predictor_matrix: np.ndarray  # (G, G): B[target, source]
    partial_corr_matrix: np.ndarray  # (G, G): symmetric partial correlations
    propagation_matrix: np.ndarray  # (G, G): spectral-normalized sparse B
    edges: list[dict[str, Any]]
    spectral_radius_raw: float
    ridge_lambda: float


def _log1p_normalize(counts_df: pd.DataFrame, target_sum: float = 1e4) -> pd.DataFrame:
    """Library-size normalize counts to `target_sum` per spot and apply log1p."""
    mat = counts_df.to_numpy(dtype=np.float64)
    totals = np.maximum(mat.sum(axis=1, keepdims=True), 1.0)
    normed = np.log1p((mat / totals) * target_sum)
    return pd.DataFrame(normed, index=counts_df.index, columns=counts_df.columns)


def _standardize_matrix(mat: np.ndarray) -> np.ndarray:
    """Zero-mean, unit-variance standardization per column (gene)."""
    mean = mat.mean(axis=0, keepdims=True)
    std = mat.std(axis=0, keepdims=True)
    std = np.where(std < 1e-8, 1.0, std)
    return (mat - mean) / std


def select_human_grn_genes(
    log_expr: pd.DataFrame,
    moran_df: pd.DataFrame,
    n_genes: int = 20,
) -> tuple[list[str], dict[str, float]]:
    """Select top spatially variable human immune & stromal genes for GRN inference."""
    moran_map = dict(
        zip(moran_df["gene"].astype(str), moran_df["morans_i"].astype(float), strict=True)
    )
    available = set(log_expr.columns)
    selected: list[str] = []

    for g in CANONICAL_IMMUNE_STROMAL_GENES:
        if g in available and g not in selected and len(selected) < n_genes:
            selected.append(g)

    for g in moran_df["gene"].astype(str):
        if len(selected) >= n_genes:
            break
        if g.upper().startswith("MT-") or g not in available or g in selected:
            continue
        selected.append(g)

    morans_selected = {g: float(moran_map.get(g, 0.0)) for g in selected}
    return selected, morans_selected


def _fit_ridge_predictor_matrix(
    z_mat: np.ndarray,
    ridge_alpha_ratio: float = 0.15,
) -> tuple[np.ndarray, float]:
    """Fit L2-regularized gene-to-gene predictor matrix B[target, source] with B[j, j]=0."""
    n_spots, n_genes = z_mat.shape
    ridge_lambda = float(ridge_alpha_ratio * n_spots)
    gram = z_mat.T @ z_mat
    b_mat = np.zeros((n_genes, n_genes), dtype=np.float64)
    eye_sub = np.eye(n_genes - 1, dtype=np.float64)

    for target in range(n_genes):
        idx = np.delete(np.arange(n_genes), target)
        xtx = gram[np.ix_(idx, idx)] + ridge_lambda * eye_sub
        xty = gram[idx, target]
        beta = np.linalg.solve(xtx, xty)
        b_mat[target, idx] = beta

    return b_mat, ridge_lambda


def _compute_partial_correlation(
    z_mat: np.ndarray,
    shrinkage: float = 0.10,
) -> np.ndarray:
    """Compute regularized partial correlation matrix via shrunk precision matrix."""
    n_spots, n_genes = z_mat.shape
    cov = (z_mat.T @ z_mat) / max(n_spots - 1, 1)
    cov_reg = (1.0 - shrinkage) * cov + shrinkage * np.eye(n_genes, dtype=np.float64)
    prec = np.linalg.inv(cov_reg)
    diag = np.sqrt(np.maximum(np.diag(prec), 1e-12))
    pcorr = -prec / np.outer(diag, diag)
    np.fill_diagonal(pcorr, 0.0)
    return np.clip(pcorr, -1.0, 1.0)


def infer_empirical_spatial_grn(
    log_expr: pd.DataFrame,
    genes: list[str],
    morans_i: dict[str, float],
    ridge_alpha_ratio: float = 0.15,
    pcorr_shrinkage: float = 0.10,
    edge_weight_threshold: float = 0.04,
    pcorr_threshold: float = 0.02,
    max_spectral_radius: float = 0.80,
) -> EmpiricalGRNResult:
    """Infer empirical regularized human spatial GRN from spot-level log expression."""
    z_mat = _standardize_matrix(log_expr[genes].to_numpy(dtype=np.float64))
    b_mat, ridge_lambda = _fit_ridge_predictor_matrix(
        z_mat, ridge_alpha_ratio=ridge_alpha_ratio
    )
    pcorr = _compute_partial_correlation(z_mat, shrinkage=pcorr_shrinkage)

    # Sparse thresholded directed network
    mask = (np.abs(b_mat) >= edge_weight_threshold) & (np.abs(pcorr) >= pcorr_threshold)
    np.fill_diagonal(mask, False)
    b_sparse = np.where(mask, b_mat, 0.0)

    eigvals = np.linalg.eigvals(b_sparse)
    spectral_radius = float(np.max(np.abs(eigvals))) if eigvals.size else 0.0
    if spectral_radius > max_spectral_radius:
        prop_mat = b_sparse * (max_spectral_radius / spectral_radius)
    else:
        prop_mat = b_sparse.copy()

    edges: list[dict[str, Any]] = []
    n_genes = len(genes)
    for tgt in range(n_genes):
        for src in range(n_genes):
            if mask[tgt, src]:
                edges.append(
                    {
                        "source": genes[src],
                        "target": genes[tgt],
                        "ridge_weight": round(float(b_mat[tgt, src]), 4),
                        "partial_corr": round(float(pcorr[tgt, src]), 4),
                        "sign": "activating" if b_mat[tgt, src] > 0 else "repressive",
                    }
                )
    edges.sort(key=lambda e: abs(e["ridge_weight"]), reverse=True)

    return EmpiricalGRNResult(
        genes=list(genes),
        morans_i=dict(morans_i),
        predictor_matrix=b_mat,
        partial_corr_matrix=pcorr,
        propagation_matrix=prop_mat,
        edges=edges,
        spectral_radius_raw=spectral_radius,
        ridge_lambda=ridge_lambda,
    )


def propagate_linear_perturbation(
    prop_matrix: np.ndarray,
    perturbed_indices: list[int],
    magnitude: float = -2.0,
    damping: float = 0.65,
) -> np.ndarray:
    """Propagate an in-silico gene perturbation via damped linear response `(I - d*B)^-1 u`."""
    n_genes = prop_matrix.shape[0]
    u = np.zeros(n_genes, dtype=np.float64)
    for idx in perturbed_indices:
        u[idx] = magnitude
    op = np.eye(n_genes, dtype=np.float64) - damping * prop_matrix
    delta = np.linalg.solve(op, u)
    return delta


def evaluate_perturbations_with_controls(
    log_expr: pd.DataFrame,
    grn: EmpiricalGRNResult,
    perturbations: list[dict[str, Any]],
    ridge_alpha_ratio: float = 0.15,
    pcorr_shrinkage: float = 0.10,
    edge_weight_threshold: float = 0.04,
    pcorr_threshold: float = 0.02,
    damping: float = 0.65,
    n_bootstrap: int = 40,
    n_permutations: int = 40,
    seed: int = 42,
) -> dict[str, Any]:
    """Run in-silico perturbations with spot-level bootstrap CIs and permuted-graph control."""
    rng = np.random.default_rng(seed)
    genes = grn.genes
    gene_to_idx = {g: i for i, g in enumerate(genes)}
    raw_mat = log_expr[genes].to_numpy(dtype=np.float64)
    n_spots, n_genes = raw_mat.shape

    # Pre-compute bootstrap propagation matrices
    boot_props: list[np.ndarray] = []
    for _ in range(n_bootstrap):
        sample_idx = rng.integers(0, n_spots, size=n_spots)
        z_boot = _standardize_matrix(raw_mat[sample_idx])
        b_boot, _ = _fit_ridge_predictor_matrix(z_boot, ridge_alpha_ratio=ridge_alpha_ratio)
        p_boot = _compute_partial_correlation(z_boot, shrinkage=pcorr_shrinkage)
        mask_b = (np.abs(b_boot) >= edge_weight_threshold) & (
            np.abs(p_boot) >= pcorr_threshold
        )
        np.fill_diagonal(mask_b, False)
        bs = np.where(mask_b, b_boot, 0.0)
        sr = float(np.max(np.abs(np.linalg.eigvals(bs)))) if bs.size else 0.0
        if sr > 0.80:
            bs = bs * (0.80 / sr)
        boot_props.append(bs)

    # Pre-compute permuted-graph negative-control propagation matrices
    # Permute each gene column independently to destroy true co-expression while
    # preserving marginal spot distributions.
    perm_props: list[np.ndarray] = []
    for _ in range(n_permutations):
        perm_mat = np.empty_like(raw_mat)
        for j in range(n_genes):
            perm_mat[:, j] = raw_mat[rng.permutation(n_spots), j]
        z_perm = _standardize_matrix(perm_mat)
        b_perm, _ = _fit_ridge_predictor_matrix(z_perm, ridge_alpha_ratio=ridge_alpha_ratio)
        p_perm = _compute_partial_correlation(z_perm, shrinkage=pcorr_shrinkage)
        mask_p = (np.abs(b_perm) >= edge_weight_threshold) & (
            np.abs(p_perm) >= pcorr_threshold
        )
        np.fill_diagonal(mask_p, False)
        bp = np.where(mask_p, b_perm, 0.0)
        sr = float(np.max(np.abs(np.linalg.eigvals(bp)))) if bp.size else 0.0
        if sr > 0.80:
            bp = bp * (0.80 / sr)
        perm_props.append(bp)

    results: dict[str, Any] = {}
    for spec in perturbations:
        name = str(spec["name"])
        target_genes = [g for g in spec["targets"] if g in gene_to_idx]
        if not target_genes:
            continue
        mag = float(spec.get("magnitude", -2.0))
        t_idx = [gene_to_idx[g] for g in target_genes]
        downstream_mask = np.ones(n_genes, dtype=bool)
        downstream_mask[t_idx] = False

        real_delta = propagate_linear_perturbation(
            grn.propagation_matrix, t_idx, magnitude=mag, damping=damping
        )
        real_l2 = float(np.linalg.norm(real_delta[downstream_mask]))
        real_mean_abs = float(np.mean(np.abs(real_delta[downstream_mask])))

        boot_deltas = np.array(
            [
                propagate_linear_perturbation(bp, t_idx, magnitude=mag, damping=damping)
                for bp in boot_props
            ]
        )
        boot_l2 = np.linalg.norm(boot_deltas[:, downstream_mask], axis=1)
        ci_low, ci_high = (
            float(np.percentile(boot_l2, 2.5)),
            float(np.percentile(boot_l2, 97.5)),
        )

        perm_deltas = np.array(
            [
                propagate_linear_perturbation(pp, t_idx, magnitude=mag, damping=damping)
                for pp in perm_props
            ]
        )
        perm_l2 = np.linalg.norm(perm_deltas[:, downstream_mask], axis=1)
        perm_mean = float(np.mean(perm_l2))
        perm_std = float(np.std(perm_l2))
        perm_p = float((np.sum(perm_l2 >= real_l2) + 1) / (len(perm_l2) + 1))
        fold_enrichment = float(real_l2 / max(perm_mean, 1e-6))

        gene_shifts: dict[str, dict[str, float]] = {}
        for i, g in enumerate(genes):
            g_ci_lo = float(np.percentile(boot_deltas[:, i], 2.5))
            g_ci_hi = float(np.percentile(boot_deltas[:, i], 97.5))
            gene_shifts[g] = {
                "delta_z": round(float(real_delta[i]), 4),
                "ci_95_low": round(g_ci_lo, 4),
                "ci_95_high": round(g_ci_hi, 4),
            }

        top_responders = sorted(
            [
                {"gene": genes[i], "delta_z": round(float(real_delta[i]), 4)}
                for i in range(n_genes)
                if downstream_mask[i]
            ],
            key=lambda x: abs(x["delta_z"]),
            reverse=True,
        )[:6]

        results[name] = {
            "label": str(spec.get("label", name)),
            "targets": target_genes,
            "magnitude_sd": mag,
            "downstream_l2_shift": round(real_l2, 4),
            "downstream_l2_ci_95": [round(ci_low, 4), round(ci_high, 4)],
            "downstream_mean_abs_shift": round(real_mean_abs, 4),
            "permuted_control_l2_mean": round(perm_mean, 4),
            "permuted_control_l2_std": round(perm_std, 4),
            "permutation_p_value": round(perm_p, 4),
            "fold_enrichment_vs_control": round(fold_enrichment, 2),
            "top_downstream_responders": top_responders,
            "gene_shifts": gene_shifts,
        }

    return results


def plot_real_human_grn_figure(
    grn: EmpiricalGRNResult,
    perturbation_results: dict[str, Any],
    output_dir: Path,
    sample_id: str,
    n_spots_qc: int,
) -> tuple[Path, Path]:
    """Export 300-DPI 3-panel figure: GRN graph, perturbation heatmap, control validation."""
    fig, axes = plt.subplots(1, 3, figsize=(18.5, 6.2), dpi=300)
    fig.patch.set_facecolor("white")

    # --- Panel A: Spatial Immune-Niche GRN Graph ---
    ax_net = axes[0]
    genes = grn.genes
    n_g = len(genes)
    angles = np.linspace(0, 2 * np.pi, n_g, endpoint=False)
    pos_x = np.cos(angles)
    pos_y = np.sin(angles)
    gene_pos = {g: (pos_x[i], pos_y[i]) for i, g in enumerate(genes)}

    top_edges = grn.edges[:45]
    max_w = max((abs(e["ridge_weight"]) for e in top_edges), default=1.0)
    for edge in top_edges:
        x0, y0 = gene_pos[edge["source"]]
        x1, y1 = gene_pos[edge["target"]]
        w = abs(edge["ridge_weight"]) / max_w
        color = "#c0392b" if edge["ridge_weight"] > 0 else "#2980b9"
        ax_net.plot(
            [x0, x1],
            [y0, y1],
            color=color,
            alpha=0.25 + 0.65 * w,
            linewidth=0.8 + 2.4 * w,
            zorder=1,
        )

    moran_vals = np.array([max(grn.morans_i.get(g, 0.0), 0.05) for g in genes])
    node_sizes = 120 + 480 * (moran_vals / max(moran_vals.max(), 1e-6))
    ax_net.scatter(
        pos_x,
        pos_y,
        s=node_sizes,
        c=moran_vals,
        cmap="viridis",
        edgecolors="#1a1a1a",
        linewidths=1.0,
        zorder=3,
    )
    for i, g in enumerate(genes):
        lx, ly = 1.18 * pos_x[i], 1.18 * pos_y[i]
        ax_net.text(
            lx,
            ly,
            g,
            fontsize=7.5,
            fontweight="bold",
            ha="center",
            va="center",
            color="#111111",
        )
    ax_net.set_xlim(-1.42, 1.42)
    ax_net.set_ylim(-1.42, 1.42)
    ax_net.axis("off")
    ax_net.set_title(
        f"A. Empirical Human Spatial GRN\n({n_g} SVGs, {len(grn.edges)} directed edges; "
        "red=+, blue=-)",
        fontsize=10.5,
        fontweight="bold",
        pad=10,
    )

    # --- Panel B: Empirical Perturbation Shift Heatmap ---
    ax_hm = axes[1]
    p_names = list(perturbation_results.keys())
    p_labels = [perturbation_results[p]["label"] for p in p_names]
    # Select top 12 genes with largest max absolute shift across perturbations
    max_shift_per_gene = {
        g: max(
            abs(perturbation_results[p]["gene_shifts"][g]["delta_z"]) for p in p_names
        )
        for g in genes
    }
    top_hm_genes = sorted(genes, key=lambda g: max_shift_per_gene[g], reverse=True)[:12]
    hm_mat = np.array(
        [
            [perturbation_results[p]["gene_shifts"][g]["delta_z"] for g in top_hm_genes]
            for p in p_names
        ],
        dtype=np.float64,
    )
    vmax = max(float(np.max(np.abs(hm_mat))), 0.25)
    im = ax_hm.imshow(hm_mat, cmap="RdBu_r", vmin=-vmax, vmax=vmax, aspect="auto")
    ax_hm.set_xticks(np.arange(len(top_hm_genes)))
    ax_hm.set_xticklabels(top_hm_genes, rotation=45, ha="right", fontsize=8.5)
    ax_hm.set_yticks(np.arange(len(p_labels)))
    ax_hm.set_yticklabels(p_labels, fontsize=8.5)
    for r in range(hm_mat.shape[0]):
        for c in range(hm_mat.shape[1]):
            val = hm_mat[r, c]
            txt_color = "white" if abs(val) > 0.55 * vmax else "#111111"
            ax_hm.text(
                c,
                r,
                f"{val:+.2f}",
                ha="center",
                va="center",
                fontsize=7.0,
                color=txt_color,
            )
    cbar = fig.colorbar(im, ax=ax_hm, fraction=0.046, pad=0.04)
    cbar.set_label("In-Silico Shift (Δz)", fontsize=8.5)
    ax_hm.set_title(
        "B. In-Silico Pathway Perturbation Shifts\n(Damped Linear Response Propagation)",
        fontsize=10.5,
        fontweight="bold",
        pad=10,
    )

    # --- Panel C: Real vs Permuted-Graph Negative Control ---
    ax_bar = axes[2]
    x = np.arange(len(p_names))
    width = 0.36
    real_vals = [perturbation_results[p]["downstream_l2_shift"] for p in p_names]
    real_err_lo = [
        max(0.0, perturbation_results[p]["downstream_l2_shift"]
            - perturbation_results[p]["downstream_l2_ci_95"][0])
        for p in p_names
    ]
    real_err_hi = [
        max(0.0, perturbation_results[p]["downstream_l2_ci_95"][1]
            - perturbation_results[p]["downstream_l2_shift"])
        for p in p_names
    ]
    ctrl_vals = [perturbation_results[p]["permuted_control_l2_mean"] for p in p_names]
    ctrl_stds = [perturbation_results[p]["permuted_control_l2_std"] for p in p_names]

    ax_bar.bar(
        x - width / 2,
        real_vals,
        width,
        yerr=[real_err_lo, real_err_hi],
        capsize=4,
        color="#1f77b4",
        edgecolor="#111111",
        label="Real Human GRN (95% boot CI)",
    )
    ax_bar.bar(
        x + width / 2,
        ctrl_vals,
        width,
        yerr=ctrl_stds,
        capsize=4,
        color="#95a5a6",
        edgecolor="#111111",
        label="Permuted-Graph Control (±1 SD)",
    )
    for i, p in enumerate(p_names):
        p_val = perturbation_results[p]["permutation_p_value"]
        fold = perturbation_results[p]["fold_enrichment_vs_control"]
        top_y = real_vals[i] + real_err_hi[i] + 0.04 * max(real_vals + [0.5])
        ax_bar.text(
            x[i],
            top_y,
            f"{fold:.1f}x\np={p_val:.3f}",
            ha="center",
            va="bottom",
            fontsize=8.0,
            fontweight="bold",
        )
    ax_bar.set_xticks(x)
    ax_bar.set_xticklabels(p_labels, rotation=15, ha="right", fontsize=8.5)
    ax_bar.set_ylabel("Downstream Network L2 Shift", fontsize=9.5)
    ax_bar.set_ylim(0, max(real_vals + [0.5]) * 1.32)
    ax_bar.legend(loc="upper right", fontsize=8.0, frameon=True)
    ax_bar.grid(axis="y", linestyle="--", alpha=0.4)
    ax_bar.set_title(
        "C. Real GRN vs. Permuted-Graph Control\n(Bootstrap 95% CI & Permutation Test)",
        fontsize=10.5,
        fontweight="bold",
        pad=10,
    )

    fig.suptitle(
        f"Real Human Tissue Spatial GRN & In-Silico Perturbation — {sample_id} "
        f"({n_spots_qc:,} QC-passed spots)\n{PERTURBATION_DISCLAIMER}",
        fontsize=11.5,
        fontweight="bold",
        y=0.99,
    )
    fig.tight_layout(rect=(0, 0, 1, 0.91))

    png_path = output_dir / "real_human_lymph_node_grn.png"
    svg_path = output_dir / "real_human_lymph_node_grn.svg"
    fig.savefig(png_path, dpi=300)
    fig.savefig(svg_path)
    plt.close(fig)
    return png_path, svg_path


def _build_default_perturbations(selected_genes: list[str]) -> list[dict[str, Any]]:
    """Construct biologically grounded human lymph node in-silico perturbations."""
    specs: list[dict[str, Any]] = []
    if "CCL21" in selected_genes:
        specs.append(
            {
                "name": "CCL21_PARACORTEX_KD",
                "label": "CCL21 KD\n(Paracortex T-zone)",
                "targets": ["CCL21"],
                "magnitude": -2.0,
            }
        )
    if "IGHG1" in selected_genes:
        specs.append(
            {
                "name": "IGHG1_BCELL_ATTENUATION",
                "label": "IGHG1 KD\n(B-cell / Plasma axis)",
                "targets": ["IGHG1"],
                "magnitude": -2.0,
            }
        )
    if "CD74" in selected_genes:
        specs.append(
            {
                "name": "CD74_ANTIGEN_PRESENTATION_KD",
                "label": "CD74 KD\n(MHC-II / APC axis)",
                "targets": ["CD74"],
                "magnitude": -2.0,
            }
        )
    elif "TMSB4X" in selected_genes:
        specs.append(
            {
                "name": "TMSB4X_STROMAL_IMMUNE_KD",
                "label": "TMSB4X KD\n(Stromal / Immune)",
                "targets": ["TMSB4X"],
                "magnitude": -2.0,
            }
        )
    # Fallback for synthetic/offline tests with generic gene names
    if not specs and len(selected_genes) >= 2:
        specs = [
            {
                "name": f"{selected_genes[0]}_KD",
                "label": f"{selected_genes[0]} KD",
                "targets": [selected_genes[0]],
                "magnitude": -2.0,
            },
            {
                "name": f"{selected_genes[1]}_KD",
                "label": f"{selected_genes[1]} KD",
                "targets": [selected_genes[1]],
                "magnitude": -2.0,
            },
        ]
    return specs


def run_real_human_grn_perturbation_pipeline(
    cache_root: Path = Path("data/cache"),
    output_dir: Path = Path("output/spatial_biology_run"),
    sample_id: str = PRIMARY_SAMPLE_ID,
    n_grn_genes: int = 20,
    n_moran_permutations: int = 49,
    n_bootstrap: int = 40,
    n_control_permutations: int = 40,
    seed: int = 42,
    preloaded_bundle: RealHumanVisiumBundle | None = None,
) -> dict[str, Any]:
    """Run the end-to-end real human spatial GRN & in-silico perturbation pipeline."""
    output_dir.mkdir(parents=True, exist_ok=True)

    if preloaded_bundle is not None:
        bundle = preloaded_bundle
    else:
        resolved_id, matrix_dir, spatial_dir = download_human_visium_sample(
            cache_root=cache_root, sample_id=sample_id
        )
        bundle = load_human_visium_bundle(
            matrix_dir=matrix_dir, spatial_dir=spatial_dir, sample_id=resolved_id
        )

    qc_dataset, _ = compute_spatial_qc(
        bundle.dataset,
        min_counts=50,
        min_genes=10,
        max_pct_mt=35.0,
    )
    n_spots_qc = int(qc_dataset.counts.shape[0])

    log_expr = _log1p_normalize(qc_dataset.counts)
    weights = build_spatial_neighbors(qc_dataset.coords, n_neighbors=6)
    non_mt_genes = [
        g for g in qc_dataset.counts.columns if not g.upper().startswith("MT-")
    ]
    moran_df = compute_morans_i(
        qc_dataset.counts[non_mt_genes],
        weights,
        n_perms=n_moran_permutations,
        seed=seed,
    )

    selected_genes, morans_selected = select_human_grn_genes(
        log_expr=log_expr, moran_df=moran_df, n_genes=n_grn_genes
    )
    grn = infer_empirical_spatial_grn(
        log_expr=log_expr, genes=selected_genes, morans_i=morans_selected
    )

    perturbation_specs = _build_default_perturbations(selected_genes)
    perturbation_results = evaluate_perturbations_with_controls(
        log_expr=log_expr,
        grn=grn,
        perturbations=perturbation_specs,
        n_bootstrap=n_bootstrap,
        n_permutations=n_control_permutations,
        seed=seed,
    )

    png_path, svg_path = plot_real_human_grn_figure(
        grn=grn,
        perturbation_results=perturbation_results,
        output_dir=output_dir,
        sample_id=bundle.sample_id,
        n_spots_qc=n_spots_qc,
    )

    sample_meta = HUMAN_VISIUM_SAMPLES.get(bundle.sample_id, {})
    metrics: dict[str, Any] = {
        "pipeline_version": "1.5.0",
        "sample_id": bundle.sample_id,
        "dataset_display_name": sample_meta.get("display_name", bundle.sample_id),
        "attribution": sample_meta.get("attribution", "Offline test dataset"),
        "phi_status": "zero_phi_public_visium",
        "disclaimer": PERTURBATION_DISCLAIMER,
        "qc_summary": {
            "n_spots_raw": int(bundle.raw_stats.get("n_spots_raw", n_spots_qc)),
            "n_spots_qc_passed": n_spots_qc,
            "n_genes_raw": int(bundle.raw_stats.get("n_genes_raw", log_expr.shape[1])),
            "n_genes_analyzed": int(log_expr.shape[1]),
        },
        "grn_summary": {
            "n_grn_genes": len(grn.genes),
            "genes": grn.genes,
            "morans_i": {k: round(v, 4) for k, v in grn.morans_i.items()},
            "n_directed_edges": len(grn.edges),
            "n_activating_edges": sum(1 for e in grn.edges if e["sign"] == "activating"),
            "n_repressive_edges": sum(1 for e in grn.edges if e["sign"] == "repressive"),
            "ridge_lambda": round(grn.ridge_lambda, 4),
            "spectral_radius_raw": round(grn.spectral_radius_raw, 4),
            "top_edges": grn.edges[:15],
        },
        "perturbations": perturbation_results,
        "artifacts": {
            "metrics_json": str(output_dir / "real_human_grn_metrics.json"),
            "figure_png": str(png_path),
            "figure_svg": str(svg_path),
        },
    }

    metrics_path = output_dir / "real_human_grn_metrics.json"
    metrics_path.write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    return metrics


if __name__ == "__main__":
    summary = run_real_human_grn_perturbation_pipeline()
    print(
        json.dumps(
            {
                "sample_id": summary["sample_id"],
                "n_spots_qc_passed": summary["qc_summary"]["n_spots_qc_passed"],
                "n_directed_edges": summary["grn_summary"]["n_directed_edges"],
                "perturbations": {
                    k: {
                        "downstream_l2_shift": v["downstream_l2_shift"],
                        "downstream_l2_ci_95": v["downstream_l2_ci_95"],
                        "permuted_control_l2_mean": v["permuted_control_l2_mean"],
                        "fold_enrichment_vs_control": v["fold_enrichment_vs_control"],
                        "permutation_p_value": v["permutation_p_value"],
                    }
                    for k, v in summary["perturbations"].items()
                },
                "artifacts": summary["artifacts"],
            },
            indent=2,
        )
    )
