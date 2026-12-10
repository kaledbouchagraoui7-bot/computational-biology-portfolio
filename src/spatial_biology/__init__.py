"""Reproducible Spatial Transcriptomics & Segmentation Benchmark Suite."""

from src.spatial_biology.spatial_benchmarks import run_segmentation_benchmarks
from src.spatial_biology.spatial_qc_pipeline import (
    CURATED_LIGREC_PAIRS,
    build_spatial_neighbors,
    compute_ligand_receptor_interactions,
    compute_morans_i,
    compute_neighborhood_enrichment,
    compute_spatial_qc,
    generate_benchmark_spatial_tissue,
    run_spatial_pipeline,
)
from src.spatial_biology.virtual_histology import (
    HE_FEATURE_COLUMNS,
    VIRTUAL_HISTOLOGY_GENES,
    VirtualHistologyDataset,
    VirtualHistologyResult,
    generate_synthetic_he_benchmark,
    predict_expression_from_he,
    render_virtual_histology_figure,
    run_virtual_histology_benchmark,
)

__all__ = [
    "CURATED_LIGREC_PAIRS",
    "HE_FEATURE_COLUMNS",
    "VIRTUAL_HISTOLOGY_GENES",
    "VirtualHistologyDataset",
    "VirtualHistologyResult",
    "build_spatial_neighbors",
    "compute_ligand_receptor_interactions",
    "compute_morans_i",
    "compute_neighborhood_enrichment",
    "compute_spatial_qc",
    "generate_benchmark_spatial_tissue",
    "generate_synthetic_he_benchmark",
    "predict_expression_from_he",
    "render_virtual_histology_figure",
    "run_segmentation_benchmarks",
    "run_spatial_pipeline",
    "run_virtual_histology_benchmark",
]
