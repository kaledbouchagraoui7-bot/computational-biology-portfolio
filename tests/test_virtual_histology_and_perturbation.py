"""Isolated unit tests for Track 1 (Virtual Histology) and Track 3 (Virtual Cell Perturbation)."""

from __future__ import annotations

import json
import struct
from pathlib import Path

import numpy as np

from src.spatial_biology.virtual_histology import (
    VIRTUAL_HISTOLOGY_GENES,
    generate_synthetic_he_benchmark,
    predict_expression_from_he,
    run_virtual_histology_benchmark,
)
from src.virtual_cell.perturbation_model import (
    VIRTUAL_CELL_GENES,
    run_virtual_cell_benchmark,
    simulate_perturbations,
)


def _read_png_dpi(png_path: Path) -> tuple[float, float]:
    """Read horizontal and vertical DPI from a PNG pHYs chunk (pure stdlib)."""
    data = png_path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    pos = 8
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        chunk_type = data[pos + 4 : pos + 8]
        chunk_data = data[pos + 8 : pos + 8 + length]
        if chunk_type == b"pHYs" and length == 9:
            ppu_x, ppu_y, unit = struct.unpack(">IIB", chunk_data)
            assert unit == 1  # meters
            return ppu_x * 0.0254, ppu_y * 0.0254
        pos += 12 + length
    raise AssertionError(f"Missing pHYs DPI chunk in {png_path}")


def test_virtual_histology_cv_accuracy_and_noise_specificity() -> None:
    ds = generate_synthetic_he_benchmark(n_spots=324, seed=42)
    assert ds.is_synthetic_benchmark is True
    assert "Synthetic Benchmark" in ds.benchmark_label
    assert list(ds.expression.columns) == list(VIRTUAL_HISTOLOGY_GENES)

    expr_with_noise = ds.expression.copy()
    expr_with_noise["RANDOM_NOISE"] = np.random.default_rng(123).normal(1.5, 0.6, size=len(expr_with_noise))

    res = predict_expression_from_he(ds.features, expr_with_noise, n_folds=5, alpha=5.0, seed=42)
    metrics = res.per_gene_metrics.set_index("gene")

    for gene in VIRTUAL_HISTOLOGY_GENES:
        assert float(metrics.loc[gene, "pearson_r"]) > 0.6
        assert float(metrics.loc[gene, "spearman_rho"]) > 0.55
        auroc = float(metrics.loc[gene, "biomarker_auroc"])
        assert 0.0 <= auroc <= 1.0
        assert auroc > 0.75

    noise_r = float(metrics.loc["RANDOM_NOISE", "pearson_r"])
    noise_auc = float(metrics.loc["RANDOM_NOISE", "biomarker_auroc"])
    assert abs(noise_r) < 0.25
    assert 0.35 <= noise_auc <= 0.65


def test_virtual_histology_end_to_end_outputs(tmp_path: Path) -> None:
    out_dir = tmp_path / "vh_run"
    summary = run_virtual_histology_benchmark(out_dir, n_spots=256, seed=42, render_plots=True)

    assert summary["is_synthetic_benchmark"] is True
    assert "Synthetic Benchmark" in summary["benchmark_label"]
    assert summary["mean_pearson_r"] > 0.6
    assert summary["mean_biomarker_auroc"] > 0.75

    metrics_json = out_dir / "virtual_histology_metrics.json"
    png_path = out_dir / "virtual_histology_predictions.png"
    svg_path = out_dir / "virtual_histology_predictions.svg"
    assert metrics_json.exists()
    assert png_path.exists()
    assert svg_path.exists()

    loaded = json.loads(metrics_json.read_text(encoding="utf-8"))
    assert len(loaded["per_gene_metrics"]) == len(VIRTUAL_HISTOLOGY_GENES)

    dpi_x, dpi_y = _read_png_dpi(png_path)
    assert abs(dpi_x - 300.0) < 1.0
    assert abs(dpi_y - 300.0) < 1.0

    svg_text = svg_path.read_text(encoding="utf-8")
    assert "<svg" in svg_text and "</svg>" in svg_text


def test_virtual_cell_directional_concordance_and_accuracy() -> None:
    res = simulate_perturbations(seed=42)
    assert res.is_synthetic_benchmark is True
    assert "Synthetic Benchmark" in res.benchmark_label
    assert res.genes == VIRTUAL_CELL_GENES

    lfc = res.predicted_delta_log2fc
    # Biological directional expectations
    assert float(lfc.loc["TGFB1_KO", "SMAD3"]) < -0.25
    assert float(lfc.loc["TGFB1_KO", "COL1A1"]) < -0.25
    assert float(lfc.loc["VEGFA_BLOCKADE", "KDR"]) < -0.25
    assert float(lfc.loc["VEGFA_BLOCKADE", "MKI67"]) < -0.15
    assert float(lfc.loc["IFNG_STIMULATION", "STAT1"]) > 0.35
    assert float(lfc.loc["IFNG_STIMULATION", "CXCL10"]) > 0.35
    assert float(lfc.loc["IFNG_STIMULATION", "CD274"]) > 0.30
    assert float(lfc.loc["IFNG_STIMULATION", "MKI67"]) < 0.0
    assert float(lfc.loc["DUAL_TGFB1_VEGFA_KO", "COL1A1"]) < -0.30
    assert float(lfc.loc["DUAL_TGFB1_VEGFA_KO", "KDR"]) < -0.25

    assert res.overall_metrics["pearson_r"] > 0.7
    assert res.overall_metrics["cosine_similarity"] > 0.7
    assert res.overall_metrics["directional_concordance"] >= 0.75

    # Pathway shift checks
    assert float(res.pathway_shifts.loc["TGFB1_KO", "ECM_Fibrosis"]) < -0.3
    assert float(res.pathway_shifts.loc["IFNG_STIMULATION", "IFN_Gamma_Immunity"]) > 0.3


def test_virtual_cell_end_to_end_outputs(tmp_path: Path) -> None:
    out_dir = tmp_path / "vc_run"
    summary = run_virtual_cell_benchmark(out_dir, seed=42, render_plots=True)

    assert summary["is_synthetic_benchmark"] is True
    assert "Synthetic Benchmark" in summary["benchmark_label"]
    assert summary["overall_metrics"]["pearson_r"] > 0.7

    metrics_json = out_dir / "virtual_cell_metrics.json"
    png_path = out_dir / "virtual_cell_perturbation_map.png"
    svg_path = out_dir / "virtual_cell_perturbation_map.svg"
    assert metrics_json.exists()
    assert png_path.exists()
    assert svg_path.exists()

    loaded = json.loads(metrics_json.read_text(encoding="utf-8"))
    assert len(loaded["perturbations"]) == 4
    assert len(loaded["genes"]) == 10

    dpi_x, dpi_y = _read_png_dpi(png_path)
    assert abs(dpi_x - 300.0) < 1.0
    assert abs(dpi_y - 300.0) < 1.0

    svg_text = svg_path.read_text(encoding="utf-8")
    assert "<svg" in svg_text and "</svg>" in svg_text
