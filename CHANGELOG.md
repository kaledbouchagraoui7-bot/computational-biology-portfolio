# Changelog

All notable changes to this project are documented in this file.

## [1.5.0] - 2026-12-10

### Added
- **Real Human Tissue Spatial GRN Inference & In-Silico Pathway Perturbation (`src/spatial_biology/real_human_grn_perturbation.py`):**
  - Runs directly on the cached public **10x Genomics Visium `V1_Human_Lymph_Node`** dataset (`4,033` QC-passed human spots, zero PHI).
  - Infers an empirical, L2-regularized gene-to-gene predictor matrix (Ridge) paired with regularized partial correlations across the top `20` spatially variable human immune & stromal genes (`CCL21`, `IGHG1`, `IGHG4`, `TMSB4X`, `CXCL13`, `MS4A1`, `CD74`, etc.), yielding `216` directed signed edges.
  - Performs real-matrix in-silico pathway perturbations via damped linear response propagation with `40` spot-level bootstrap replicates (95% CIs) and `40` permuted-graph negative controls (explicitly noting this is computational in-silico perturbation on public Visium data, not wet-lab validation):
    - `CCL21_PARACORTEX_KD`: downstream L2 shift `0.7488` (95% CI `[0.7197, 0.8200]`) vs. permuted control `0.0028` (`264.66x` enrichment, `p = 0.0244`).
    - `IGHG1_BCELL_ATTENUATION`: downstream L2 shift `1.0353` (95% CI `[1.0226, 1.1372]`) vs. permuted control `0.0015` (`704.88x` enrichment, `p = 0.0244`).
    - `CD74_ANTIGEN_PRESENTATION_KD`: downstream L2 shift `0.9145` (95% CI `[0.8861, 1.0056]`) vs. permuted control `0.0041` (`221.80x` enrichment, `p = 0.0244`).
  - Exports `output/spatial_biology_run/real_human_grn_metrics.json` and 300-DPI `output/spatial_biology_run/real_human_lymph_node_grn.{png,svg}`.
- **Offline Tests (`tests/test_real_human_grn_perturbation.py`):** Added `3` isolated `tmp_path` offline unit/integration tests (zero network calls inside `pytest`), bringing the suite to `52/52` passing tests.
- **Repository Polish:** Added real-vs-synthetic transparency table and Zenodo citation block to `README.md`, and configured GitHub repository topics (`spatial-transcriptomics`, `digital-pathology`, `visium`, `bioinformatics`, `computational-biology`, `scverse`, `open-science`).

## [1.4.0] - 2026-12-10

### Added
- **Real Human Tissue 10x Genomics Visium H&E-to-Spatial-Expression Pathology Pipeline (`src/spatial_biology/real_human_hne_visium.py`):**
  - Downloads, caches (`data/cache/V1_Human_Lymph_Node/`), and parses the public **10x Genomics Visium `V1_Human_Lymph_Node` (Human Lymph Node)** dataset (`include_hires_tiff=False`, zero PHI; `4,035` raw spots, `36,601` raw genes -> `4,030` QC-passed spots, `133` analyzed HVGs + human `MT-` QC genes, `2000 x 1921` hires RGB H&E image).
  - Runs deterministic spatial QC (median `7,358` counts/spot, `2.84%` mitochondrial), k-NN spatial graph (`k = 6`), and permutation-tested **Moran's I** SVG detection (top human lymph node markers: `CCL21` `I = 0.7057`, `IGHG1` `I = 0.6821`, `IGHG4` `I = 0.6774`, `FDR = 0.02`).
  - Extracts `28` deterministic pathology features per spot strictly from cropped real H&E RGB patches (RGB mean/std/quantiles, Ruifrok & Johnston optical-density Hematoxylin/Eosin stain channels, Sobel gradient texture magnitude, grayscale intensity variance, and color saturation — pure NumPy/Pillow, zero PyTorch downloads).
  - Fits `5`-fold cross-validated regularized Ridge regression (`alpha = 10.0`) predicting real log-normalized expression of the top `10` human SVGs strictly from H&E patch features: mean `Pearson r = 0.3523`, `Spearman rho = 0.3846`, `R^2 = 0.1258`, top-quartile `AUROC = 0.6926` (top-predicted human marker `TMSB4X`: `r = 0.4444`, `AUROC = 0.7168`) vs. shuffled-label negative control (`r = -0.0068`, `AUROC = 0.4922`).
  - Exports `output/spatial_biology_run/real_human_hne_visium_metrics.json` and 300-DPI `output/spatial_biology_run/real_human_hne_visium_pathology.{png,svg}`.
- **Offline Tests (`tests/test_real_human_hne_visium.py`):** Added `3` isolated `tmp_path` offline unit/integration tests using in-memory synthetic RGB tissue images (zero live network calls inside `pytest`), bringing the suite to `49/49` passing tests.

## [1.3.0] - 2026-12-10

### Added
- **Real 10x Genomics Visium Tissue Pipeline (`src/spatial_biology/real_visium_runner.py`):**
  - Downloads, caches (`data/cache/`), and parses the public **10x Genomics Visium `V1_Adult_Mouse_Brain` (Mouse Brain Coronal Section)** Matrix Market & spatial coordinates (`2,702` raw spots, `32,285` genes, `413` analyzed HVGs + mitochondrial QC genes).
  - Runs spatial QC, k-NN spatial graph (`k = 6`), PCA + k-means spatial clustering (`6` clusters), permutation-tested **Moran's I** SVG detection (top SVGs: `Pmch` `I = 0.8550`, `Ttr` `I = 0.8381`, `Agt` `I = 0.7337`, `Sparc` `I = 0.7233`, `Calb2` `I = 0.7114`, `FDR = 0.005`), and cluster neighborhood enrichment (`max z = 33.559`).
  - Exports `output/spatial_biology_run/real_visium_metrics.json` and 300-DPI `output/spatial_biology_run/real_visium_tissue_analysis.png`/`.svg`.
- **Offline Tests (`tests/test_real_visium_runner.py`):** Added isolated `tmp_path` unit & integration tests (zero live network calls inside `pytest`), bringing the suite to `46/46` passing tests.

## [1.2.0] - 2026-12-10

### Added
- **Track 1 — Virtual Spatial Transcriptomics from H&E (`src/spatial_biology/virtual_histology.py`):**
  - Deterministic **Synthetic Benchmark** H&E tissue patch morphology generator (`324` spots, `8` hematoxylin/eosin/stain-ratio/texture/spatial-context features) paired with `6` target markers (`COL1A1`, `EPCAM`, `CD3D`, `VEGFA`, `MKI67`, `ACTA2`).
  - Pure-NumPy `5`-fold cross-validated regularized Ridge regression (`predict_expression_from_he`, zero SciPy dependency) achieving mean `Pearson r = 0.8774`, `Spearman rho = 0.819`, `R^2 = 0.7704`, and biomarker `AUROC = 0.912` (top marker `CD3D`: `r = 0.9101`, `AUROC = 0.9601`).
  - Exports `virtual_histology_metrics.json` and 300-DPI `virtual_histology_predictions.png`/`.svg`.
- **Track 3 — Virtual Cell Signed GRN Perturbation Engine (`src/virtual_cell/`):**
  - Deterministic **Synthetic Benchmark** 10-gene signed Gene Regulatory Network (`TGFB1`, `SMAD3`, `COL1A1`, `VEGFA`, `KDR`, `IFNG`, `STAT1`, `CXCL10`, `CD274`, `MKI67`, `15` directed signed edges) with damped nonlinear Hill/saturation signal propagation in pure NumPy.
  - Simulates `TGFB1_KO`, `VEGFA_BLOCKADE`, `IFNG_STIMULATION`, and `DUAL_TGFB1_VEGFA_KO`, computing `delta_log2FC`, pathway activity shifts, and held-out synthetic cohort accuracy (`Pearson r = 0.9765`, `cosine similarity = 0.9764`, `directional concordance = 0.9118`).
  - Exports `virtual_cell_metrics.json` and 300-DPI `virtual_cell_perturbation_map.png`/`.svg`.
- **Automated Tests (`tests/test_virtual_histology_and_perturbation.py`):** Added isolated `tmp_path` unit tests covering H&E cross-validation vs. noise control, AUROC bounds, GRN directional concordance, prediction accuracy, and 300-DPI PNG/SVG verification.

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
