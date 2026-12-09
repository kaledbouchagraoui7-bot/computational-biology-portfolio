# Changelog

All notable changes to this project are documented in this file.

## [1.1.0] - 2026-12-09

### Added
- **Spatial Biology & Spatial Transcriptomics Pipeline (`src/spatial_biology/`):**
  - `spatial_qc_pipeline.py`: SpatialData / Squidpy / Scanpy-compatible Visium benchmark QC (`320` raw spots -> `300` QC-passed spots across `4` tissue domains: `Stroma`, `Invasive_Margin`, `Tumor_Core`, `TLS_Immune`), k-NN spatial graph construction, permutation-tested **Moran's I** spatial autocorrelation (`16` significant SVGs at BH `FDR < 0.05`; top SVG `COL1A1` at `I = 0.7358`, `FDR = 0.0063`), neighborhood enrichment z-scores, and ligand-receptor spatial co-expression scoring (top pair `TGFB1-TGFBR1`, `score = 1.9838`, `FDR = 0.025`).
  - `spatial_benchmarks.py`: Published spatial segmentation & platform comparison benchmarks (`SOPA`, `HTAN`, `HuBMAP`, `Visium`, `Xenium`, `CosMx`) exported to `segmentation_benchmarks.json` and `segmentation_benchmarks.md`.
  - `spatial_plots.py`: Publication-ready 300-DPI PNG and SVG figures (`spatial_tissue_domains_qc`, `spatial_morans_i_svgs`, `spatial_nhood_ligrec`).
- **Automated Tests (`tests/test_spatial_biology_pipeline.py`):** Full isolated unit test coverage bringing the suite to `40/40` passing tests.
- **Release Metadata:** Added `CITATION.cff`, `.zenodo.json`, and `CHANGELOG.md`.

## [1.0.1] - 2026-12-08

### Added
- Initial Zenodo archival release (`10.5281/zenodo.24256652`) and PyPI packaging (`sentinel-clinical-reg-tools`).
