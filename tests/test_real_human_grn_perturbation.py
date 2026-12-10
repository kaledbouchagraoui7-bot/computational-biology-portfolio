"""Offline unit and integration tests for real_human_grn_perturbation.py (v1.5.0).

All tests run 100% offline in isolated `tmp_path` directories using synthetic
spatial expression matrices with known co-expression structure (zero network calls).
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from src.spatial_biology.real_human_grn_perturbation import (
    PERTURBATION_DISCLAIMER,
    evaluate_perturbations_with_controls,
    infer_empirical_spatial_grn,
    propagate_linear_perturbation,
    run_real_human_grn_perturbation_pipeline,
)
from src.spatial_biology.real_human_hne_visium import RealHumanVisiumBundle
from src.spatial_biology.spatial_qc_pipeline import SpatialTissueDataset


def _make_synthetic_coupled_visium_bundle(seed: int = 42) -> RealHumanVisiumBundle:
    """Create an offline synthetic human lymph node bundle with coupled immune modules."""
    rng = np.random.default_rng(seed)
    n_side = 12
    n_spots = n_side * n_side
    xs = np.linspace(100, 1100, n_side)
    ys = np.linspace(100, 1100, n_side)
    gx, gy = np.meshgrid(xs, ys)
    coords = np.column_stack([gx.ravel(), gy.ravel()])
    barcodes = [f"LN_SPOT_{i:04d}-1" for i in range(n_spots)]

    # Spatial niche latent factors: T-zone (left) vs B-cell follicle (right)
    t_zone = (coords[:, 0] < 600.0).astype(float)
    b_zone = 1.0 - t_zone
    latent_t = 1.8 * t_zone + rng.normal(0.0, 0.25, size=n_spots)
    latent_b = 1.8 * b_zone + rng.normal(0.0, 0.25, size=n_spots)

    genes = [
        "CCL21",
        "CCL19",
        "TMSB4X",
        "IGHG1",
        "IGHG4",
        "MS4A1",
        "CD74",
        "HLA-DRA",
        "CXCL13",
        "IGKC",
        "COL1A1",
        "VIM",
        "MT-CO1",
        "MT-ND1",
    ] + [f"BG_{i}" for i in range(10)]

    counts = np.zeros((n_spots, len(genes)), dtype=np.float64)
    # T-zone coupled module
    for j in (0, 1, 2):
        lam = np.exp(2.0 + 1.1 * latent_t + rng.normal(0.0, 0.12, size=n_spots))
        counts[:, j] = rng.poisson(np.clip(lam, 1.0, 500.0))
    # B-cell / plasma-cell coupled module
    for j in (3, 4, 5, 8, 9):
        lam = np.exp(2.0 + 1.1 * latent_b + rng.normal(0.0, 0.12, size=n_spots))
        counts[:, j] = rng.poisson(np.clip(lam, 1.0, 500.0))
    # APC / MHC-II module (bridges both niches)
    for j in (6, 7):
        lam = np.exp(2.2 + 0.6 * latent_b + 0.4 * latent_t + rng.normal(0.0, 0.12, size=n_spots))
        counts[:, j] = rng.poisson(np.clip(lam, 1.0, 500.0))
    # Stromal genes
    for j in (10, 11):
        lam = np.exp(2.0 + 0.5 * latent_t + rng.normal(0.0, 0.25, size=n_spots))
        counts[:, j] = rng.poisson(np.clip(lam, 1.0, 500.0))
    # Mitochondrial QC genes (~3% of counts)
    counts[:, 12] = rng.poisson(15.0, size=n_spots)
    counts[:, 13] = rng.poisson(12.0, size=n_spots)
    # Uncoupled background genes
    counts[:, 14:] = rng.poisson(18.0, size=(n_spots, 10))

    counts_df = pd.DataFrame(counts, index=barcodes, columns=genes)
    domains = pd.Series(
        np.where(t_zone > 0.5, "Paracortex_T", "Follicle_B"),
        index=barcodes,
        name="domain",
    )
    dataset = SpatialTissueDataset(
        counts=counts_df,
        coords=coords,
        domains=domains,
        platform="SYNTHETIC_OFFLINE_LN_GRN",
    )
    dummy_img = np.full((64, 64, 3), 200, dtype=np.uint8)
    return RealHumanVisiumBundle(
        sample_id="SYNTHETIC_OFFLINE_LN_GRN",
        dataset=dataset,
        hires_image=dummy_img,
        hires_scalef=0.05,
        spot_diameter_fullres=60.0,
        pixel_coords_fullres=coords,
        raw_stats={
            "n_spots_raw": n_spots,
            "n_spots_in_tissue": n_spots,
            "n_genes_raw": len(genes),
            "n_genes_selected": len(genes),
        },
    )


def test_infer_empirical_grn_recovers_coupled_edges() -> None:
    """Empirical GRN infers finite matrices, bounded spectral radius, and positive edges."""
    bundle = _make_synthetic_coupled_visium_bundle(seed=7)
    counts = bundle.dataset.counts
    log_expr = np.log1p(counts.div(counts.sum(axis=1), axis=0) * 1e4)
    genes = ["CCL21", "CCL19", "TMSB4X", "IGHG1", "IGHG4", "MS4A1", "CD74", "HLA-DRA"]
    morans = {g: 0.6 for g in genes}

    grn = infer_empirical_spatial_grn(log_expr=log_expr, genes=genes, morans_i=morans)
    assert grn.predictor_matrix.shape == (len(genes), len(genes))
    assert grn.partial_corr_matrix.shape == (len(genes), len(genes))
    assert np.all(np.isfinite(grn.predictor_matrix))
    assert np.all(np.isfinite(grn.partial_corr_matrix))
    assert len(grn.edges) > 0
    # Propagation matrix spectral radius must be strictly < 1 for stable linear response
    sr = float(np.max(np.abs(np.linalg.eigvals(grn.propagation_matrix))))
    assert sr <= 0.8001

    delta = propagate_linear_perturbation(grn.propagation_matrix, [0], magnitude=-2.0)
    assert delta.shape == (len(genes),)
    assert delta[0] < 0.0


def test_perturbation_exceeds_permuted_graph_control() -> None:
    """In-silico CCL21 knockdown produces larger downstream shift than permuted control."""
    bundle = _make_synthetic_coupled_visium_bundle(seed=13)
    counts = bundle.dataset.counts
    log_expr = np.log1p(counts.div(counts.sum(axis=1), axis=0) * 1e4)
    genes = ["CCL21", "CCL19", "TMSB4X", "IGHG1", "IGHG4", "MS4A1", "CD74", "HLA-DRA"]
    grn = infer_empirical_spatial_grn(
        log_expr=log_expr, genes=genes, morans_i={g: 0.5 for g in genes}
    )
    res = evaluate_perturbations_with_controls(
        log_expr=log_expr,
        grn=grn,
        perturbations=[
            {"name": "CCL21_KD", "label": "CCL21 KD", "targets": ["CCL21"], "magnitude": -2.0}
        ],
        n_bootstrap=10,
        n_permutations=10,
        seed=13,
    )
    ccl21 = res["CCL21_KD"]
    assert ccl21["downstream_l2_shift"] > ccl21["permuted_control_l2_mean"]
    assert ccl21["downstream_l2_ci_95"][0] <= ccl21["downstream_l2_ci_95"][1]
    assert 0.0 < ccl21["permutation_p_value"] <= 1.0


def test_end_to_end_offline_pipeline_exports_artifacts(tmp_path: Path) -> None:
    """Full offline pipeline exports JSON metrics and 300-DPI PNG/SVG figures."""
    bundle = _make_synthetic_coupled_visium_bundle(seed=99)
    out_dir = tmp_path / "grn_out"
    metrics = run_real_human_grn_perturbation_pipeline(
        output_dir=out_dir,
        n_grn_genes=12,
        n_moran_permutations=9,
        n_bootstrap=8,
        n_control_permutations=8,
        seed=99,
        preloaded_bundle=bundle,
    )

    json_path = out_dir / "real_human_grn_metrics.json"
    png_path = out_dir / "real_human_lymph_node_grn.png"
    svg_path = out_dir / "real_human_lymph_node_grn.svg"

    assert json_path.exists() and json_path.stat().st_size > 200
    assert png_path.exists() and png_path.stat().st_size > 10_000
    assert svg_path.exists() and svg_path.stat().st_size > 5_000

    loaded = json.loads(json_path.read_text(encoding="utf-8"))
    assert loaded["pipeline_version"] == "1.5.0"
    assert loaded["disclaimer"] == PERTURBATION_DISCLAIMER
    assert loaded["grn_summary"]["n_directed_edges"] > 0
    assert "CCL21_PARACORTEX_KD" in loaded["perturbations"]
    assert "IGHG1_BCELL_ATTENUATION" in loaded["perturbations"]
    assert metrics["qc_summary"]["n_spots_qc_passed"] > 0
