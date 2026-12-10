"""Offline unit and integration tests for real_human_hne_visium.py (v1.4.0).

All tests run 100% offline in isolated `tmp_path` directories using in-memory synthetic
RGB tissue images and spot coordinates (zero live network calls).
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from src.spatial_biology.real_human_hne_visium import (
    RealHumanVisiumBundle,
    evaluate_hne_to_expression_cv,
    extract_hne_patch_features,
    run_real_human_hne_visium_pipeline,
)
from src.spatial_biology.spatial_qc_pipeline import SpatialTissueDataset


def _make_synthetic_rgb_visium_bundle(seed: int = 42) -> RealHumanVisiumBundle:
    """Create an in-memory synthetic RGB H&E tissue image + paired spatial expression."""
    rng = np.random.default_rng(seed)
    img_h, img_w = 160, 160
    # Left half: Hematoxylin-rich dark purple/blue; Right half: Eosin-rich bright pink
    image = np.zeros((img_h, img_w, 3), dtype=np.uint8)
    image[:, :80, 0] = rng.integers(80, 125, size=(img_h, 80), dtype=np.uint8)
    image[:, :80, 1] = rng.integers(55, 95, size=(img_h, 80), dtype=np.uint8)
    image[:, :80, 2] = rng.integers(135, 185, size=(img_h, 80), dtype=np.uint8)

    image[:, 80:, 0] = rng.integers(210, 245, size=(img_h, 80), dtype=np.uint8)
    image[:, 80:, 1] = rng.integers(140, 180, size=(img_h, 80), dtype=np.uint8)
    image[:, 80:, 2] = rng.integers(175, 215, size=(img_h, 80), dtype=np.uint8)

    # 12x12 grid of 144 spots across the tissue
    xs = np.linspace(12, 148, 12)
    ys = np.linspace(12, 148, 12)
    gx, gy = np.meshgrid(xs, ys)
    hires_coords = np.column_stack([gx.ravel(), gy.ravel()])
    scalef = 0.1
    fullres_coords = hires_coords / scalef
    n_spots = hires_coords.shape[0]
    barcodes = [f"SPOT_{i:04d}-1" for i in range(n_spots)]

    is_left = (hires_coords[:, 0] < 80.0).astype(float)
    genes = [f"HUMAN_MARKER_{i}" for i in range(12)] + ["MT-CO1", "MT-ND1"] + [
        f"BG_GENE_{i}" for i in range(16)
    ]
    counts = np.zeros((n_spots, len(genes)), dtype=np.float64)

    for j in range(12):
        # Alternate left-enriched and right-enriched spatial markers
        signal = is_left if j % 2 == 0 else (1.0 - is_left)
        lam = 5.0 + 45.0 * signal
        counts[:, j] = rng.poisson(lam)
    # Mitochondrial genes (~3-5% of counts)
    counts[:, 12] = rng.poisson(12.0, size=n_spots)
    counts[:, 13] = rng.poisson(10.0, size=n_spots)
    # Background genes
    counts[:, 14:] = rng.poisson(15.0, size=(n_spots, 16))

    counts_df = pd.DataFrame(counts, index=barcodes, columns=genes)
    domains = pd.Series(
        np.where(is_left > 0.5, "Germinal_Center", "Stroma"),
        index=barcodes,
        name="domain",
    )
    dataset = SpatialTissueDataset(
        counts=counts_df,
        coords=fullres_coords.copy(),
        domains=domains,
        platform="SYNTHETIC_OFFLINE_HUMAN_TEST",
    )
    return RealHumanVisiumBundle(
        sample_id="SYNTHETIC_OFFLINE_HUMAN_TEST",
        dataset=dataset,
        hires_image=image,
        hires_scalef=scalef,
        spot_diameter_fullres=80.0,
        pixel_coords_fullres=fullres_coords,
        raw_stats={
            "n_spots_raw": n_spots,
            "n_spots_in_tissue": n_spots,
            "n_genes_raw": len(genes),
            "n_genes_selected": len(genes),
            "hires_image_height": img_h,
            "hires_image_width": img_w,
        },
    )


def test_extract_hne_patch_features_separates_stain_regions() -> None:
    """H&E patch extractor produces 28 finite features and distinguishes H vs E regions."""
    bundle = _make_synthetic_rgb_visium_bundle(seed=7)
    feats = extract_hne_patch_features(
        hires_image=bundle.hires_image,
        pixel_coords_fullres=bundle.pixel_coords_fullres,
        hires_scalef=bundle.hires_scalef,
        spot_barcodes=bundle.dataset.counts.index,
        patch_radius_px=6,
    )
    assert feats.shape == (144, 28)
    assert np.all(np.isfinite(feats.to_numpy()))

    left_mask = (bundle.pixel_coords_fullres[:, 0] * bundle.hires_scalef) < 80.0
    # Left region is darker purple -> higher optical-density Hematoxylin than right pink region
    assert (
        feats.loc[left_mask, "od_hematoxylin_mean"].mean()
        > feats.loc[~left_mask, "od_hematoxylin_mean"].mean()
    )


def test_evaluate_hne_to_expression_cv_beats_shuffled_control() -> None:
    """K-fold CV Ridge predicts morphology-linked markers strongly while shuffled control ~= 0."""
    bundle = _make_synthetic_rgb_visium_bundle(seed=11)
    feats = extract_hne_patch_features(
        hires_image=bundle.hires_image,
        pixel_coords_fullres=bundle.pixel_coords_fullres,
        hires_scalef=bundle.hires_scalef,
        spot_barcodes=bundle.dataset.counts.index,
        patch_radius_px=6,
    )
    totals = bundle.dataset.counts.sum(axis=1).to_numpy()[:, None]
    log_expr = pd.DataFrame(
        np.log1p(bundle.dataset.counts.to_numpy() / np.maximum(totals, 1.0) * 1e4),
        index=bundle.dataset.counts.index,
        columns=bundle.dataset.counts.columns,
    )
    target_genes = [f"HUMAN_MARKER_{i}" for i in range(6)]
    oof_df, metrics_df, summary = evaluate_hne_to_expression_cv(
        hne_features=feats,
        log_expr=log_expr,
        target_genes=target_genes,
        n_splits=5,
        alpha=10.0,
        seed=42,
    )
    assert oof_df.shape == (144, 6)
    assert len(metrics_df) == 6
    assert summary["mean_pearson_r"] > 0.70
    assert summary["mean_auroc"] > 0.78
    assert abs(summary["shuffled_mean_pearson_r"]) < 0.20
    assert 0.35 <= summary["shuffled_mean_auroc"] <= 0.65


def test_run_real_human_hne_visium_pipeline_offline_end_to_end(tmp_path: Path) -> None:
    """End-to-end pipeline with in-memory bundle exports valid JSON and 300-DPI PNG/SVG."""
    bundle = _make_synthetic_rgb_visium_bundle(seed=42)
    out_dir = tmp_path / "spatial_out"
    result = run_real_human_hne_visium_pipeline(
        cache_dir=tmp_path / "cache",
        out_dir=out_dir,
        n_target_svgs=6,
        patch_radius_px=6,
        n_cv_folds=5,
        ridge_alpha=10.0,
        seed=42,
        bundle=bundle,
    )

    metrics_path = Path(result["metrics_json"])
    png_path = Path(result["figures"]["png"])
    svg_path = Path(result["figures"]["svg"])

    assert metrics_path.exists()
    assert png_path.exists() and png_path.stat().st_size > 10_000
    assert svg_path.exists() and svg_path.stat().st_size > 5_000

    payload = json.loads(metrics_path.read_text(encoding="utf-8"))
    assert payload["pipeline_version"] == "1.4.0"
    assert payload["include_hires_tiff"] is False
    assert payload["qc_summary"]["n_spots_passed"] == 144
    assert len(payload["top_morans_i_svgs"]) == 6
    assert payload["hne_prediction_summary"]["mean_pearson_r"] > 0.70
    assert abs(payload["hne_prediction_summary"]["shuffled_mean_pearson_r"]) < 0.20
