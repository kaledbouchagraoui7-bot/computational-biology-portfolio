"""Unit tests for the reproducible Spatial Transcriptomics & Segmentation Benchmark suite."""

from __future__ import annotations

from pathlib import Path

from src.spatial_biology import (
    build_spatial_neighbors,
    compute_ligand_receptor_interactions,
    compute_morans_i,
    compute_neighborhood_enrichment,
    compute_spatial_qc,
    generate_benchmark_spatial_tissue,
    run_segmentation_benchmarks,
    run_spatial_pipeline,
)


def test_spatial_qc_filters_low_quality_spots() -> None:
    raw = generate_benchmark_spatial_tissue(n_spots=160, seed=42)
    filtered, qc_df = compute_spatial_qc(raw)
    assert filtered.counts.shape[0] < raw.counts.shape[0]
    assert qc_df["qc_pass"].sum() == filtered.counts.shape[0]


def test_morans_i_ranks_structured_genes_above_noise() -> None:
    raw = generate_benchmark_spatial_tissue(n_spots=240, seed=42)
    filtered, _ = compute_spatial_qc(raw)
    adj = build_spatial_neighbors(filtered.coords, n_neighbors=6)
    morans = compute_morans_i(filtered.counts, adj, n_perms=99, seed=42)

    epcam_i = float(morans.loc[morans["gene"] == "EPCAM", "morans_i"].iloc[0])
    noise_i = float(morans.loc[morans["gene"] == "NOISE_1", "morans_i"].iloc[0])
    assert epcam_i > noise_i + 0.2


def test_neighborhood_enrichment_and_ligrec_scoring() -> None:
    raw = generate_benchmark_spatial_tissue(n_spots=240, seed=42)
    filtered, _ = compute_spatial_qc(raw)
    adj = build_spatial_neighbors(filtered.coords, n_neighbors=6)

    nhood = compute_neighborhood_enrichment(filtered.domains, adj, n_perms=99, seed=42)
    assert "Tumor_Core" in nhood.index
    assert float(nhood.loc["Tumor_Core", "Tumor_Core"]) > 2.0

    ligrec = compute_ligand_receptor_interactions(filtered.counts, adj, n_perms=99, seed=42)
    assert not ligrec.empty
    assert float(ligrec["mean_spatial_score"].iloc[0]) > 0.0


def test_end_to_end_pipeline_and_segmentation_benchmarks(tmp_path: Path) -> None:
    out_dir = tmp_path / "spatial_out"
    summary = run_spatial_pipeline(out_dir, n_spots=180, seed=42, render_plots=True)
    assert summary["qc_passed_spots"] > 100
    assert len(summary["figures"]) == 6  # 3 PNG + 3 SVG
    for fig in summary["figures"]:
        assert Path(fig).exists()

    bench = run_segmentation_benchmarks(output_dir=out_dir / "bench")
    assert bench["top_method"] == "SOPA"
    assert len(bench["results"]) == 4
    assert (out_dir / "bench" / "segmentation_benchmarks.json").exists()
    assert (out_dir / "bench" / "segmentation_benchmarks.md").exists()
