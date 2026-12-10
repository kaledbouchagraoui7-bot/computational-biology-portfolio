<div align="center">
  <img src="assets/sentinel_logo_editorial.png" alt="Sentinel — Computational Biology & Spatial Transcriptomics Suite" width="640" />
</div>

# Computational Biology, Spatial Transcriptomics & Clinical Literature Suite

[![CI](https://github.com/Kaled-Bouchagraoui/computational-biology-portfolio/actions/workflows/ci.yml/badge.svg)](https://github.com/Kaled-Bouchagraoui/computational-biology-portfolio/actions/workflows/ci.yml)
[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.24256652.svg)](https://doi.org/10.5281/zenodo.24256652)
[![ORCID](https://img.shields.io/badge/ORCID-0009--0002--0808--5929-A6CE39)](https://orcid.org/0009-0002-0808-5929)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

An independent, AI-assisted open-source computational biology and biostatistics portfolio built on public 10x Genomics Visium datasets, NCBI RefSeq/PubMed/Europe PMC records, and deterministic offline synthetic benchmarks. All analyses use public or synthetic data only (zero patient PHI) and are intended for methodological exploration, reproducibility testing, and educational peer review—not clinical decision-making or wet-lab validation.

- **Author:** Kaled Bouchagraoui ([ORCID `0009-0002-0808-5929`](https://orcid.org/0009-0002-0808-5929) · [@Kaled-Bouchagraoui](https://github.com/Kaled-Bouchagraoui))
- **Technical Report:** [`docs/Human_Lymph_Node_Visium_Technical_Report.tex`](docs/Human_Lymph_Node_Visium_Technical_Report.tex) ([PDF](docs/Human_Lymph_Node_Visium_Technical_Report.pdf))
- **Browser Demo:** [Zero-install PubMed/Europe PMC & benchmark web demo](https://kaled-bouchagraoui.github.io/computational-biology-portfolio/)

---

## Core Modules & Data Transparency

| Module | Data Source | Type | Verified Quantitative Summary |
|---|---|---|---|
| **Human Visium H&E-to-Expression (`v1.4.0`)**<br>[`src/spatial_biology/real_human_hne_visium.py`](src/spatial_biology/real_human_hne_visium.py) | Public 10x Genomics `V1_Human_Lymph_Node` (`4,030` QC spots, hires H&E PNG) | **Real Public Human Data** (Zero PHI) | 28 deterministic RGB/optical-density/Sobel patch features predicting top 10 SVGs via 5-fold CV Ridge: mean `r = 0.3523`, `AUROC = 0.6926` (top: `TMSB4X` `r = 0.4444`) vs. shuffled-label control (`r = -0.0068`, `AUROC = 0.4922`). |
| **Human Spatial GRN & In-Silico Perturbation (`v1.5.0`)**<br>[`src/spatial_biology/real_human_grn_perturbation.py`](src/spatial_biology/real_human_grn_perturbation.py) | Public 10x Genomics `V1_Human_Lymph_Node` (`4,033` QC spots) | **Real Public Human Data** (Zero PHI) | Empirical Ridge + regularized partial-correlation GRN (`20` immune/stromal SVGs, `216` directed edges). Damped linear response knockdown vs. 40 permuted-graph controls: `CCL21` KD `L2 = 0.7488` vs. `0.0028` (`264.66x`), `IGHG1` KD `L2 = 1.0353` vs. `0.0015` (`704.88x`), `CD74` KD `L2 = 0.9145` vs. `0.0041` (`221.80x`); `p = 0.0244`, 95% bootstrap CIs. |
| **Mouse Brain Visium QC & Moran's I (`v1.3.0`)**<br>[`src/spatial_biology/real_visium_runner.py`](src/spatial_biology/real_visium_runner.py) | Public 10x Genomics `V1_Adult_Mouse_Brain` (`2,702` spots) | **Real Public Mouse Data** (Zero PHI) | Spatial QC, `k = 6` neighbor graph, PCA + k-means (`6` clusters), permutation-tested Moran's I (`Pmch` `I = 0.8550`, `Ttr` `I = 0.8381`, `FDR = 0.005`), and neighborhood enrichment (`max z = 33.559`). |
| **Synthetic Spatial QC & Benchmarks (`v1.1.0–v1.2.0`)**<br>[`src/spatial_biology/`](src/spatial_biology/), [`src/virtual_cell/`](src/virtual_cell/) | Deterministic in-memory generators | **Synthetic Benchmark** | Explicitly labeled synthetic H&E (`virtual_histology.py`) and 10-gene signed GRN (`src/virtual_cell/`) benchmarks used for fast, offline unit testing and algorithm verification. |
| **Sequence QC, Table 1 & PRISMA 2020 (`v1.0.1`)**<br>[`computational-biology-portfolio/`](computational-biology-portfolio/) | Public NCBI RefSeq, PubMed, Europe PMC | **Public Registry / Synthetic** | Version-pinned RefSeq transcript QC (`01_ncbi_sequence_analyzer.py`), baseline Table 1 statistics (`02_clinical_trial_eda.py`), and mechanical PRISMA 2020 screening packager (`03_pubmed_literature_synthesizer.py`). |

---

## Limitations & Scope

- **No wet-lab or clinical validation:** All perturbation results in `real_human_grn_perturbation.py` are *in-silico* linear response projections on observational steady-state Visium expression data. They measure statistical co-expression coupling, not causal genetic perturbation or clinical efficacy.
- **Single-section Visium resolution:** Standard 10x Genomics Visium spots (~55 µm diameter) capture multicellular mixtures rather than single cells; spatial autocorrelation and partial correlations reflect both intracellular regulation and local cell-type composition.
- **Lightweight linear models:** H&E-to-expression prediction uses handcrafted stain/texture features with Ridge regression rather than foundation pathology transformers. Performance (`r = 0.3523`, `AUROC = 0.6926`) is modest and intended as a transparent, reproducible baseline against shuffled-label controls.
- **Human review required for literature synthesis:** Automated PubMed/Europe PMC deduplication and PRISMA 2020 count accounting do not replace qualified human PICO screening or risk-of-bias appraisal.

---

## Quickstart

```bash
pip install -r requirements.txt

# Run the real human lymph node H&E-to-spatial-expression pipeline (v1.4.0)
python -m src.spatial_biology.real_human_hne_visium

# Run the real human lymph node spatial GRN & in-silico perturbation pipeline (v1.5.0)
python -m src.spatial_biology.real_human_grn_perturbation

# Run the full offline test suite (52 tests, zero live network calls)
pytest -q
```

---

## Citation

If you reference this repository or technical report, please cite the Zenodo concept DOI (see [`CITATION.cff`](CITATION.cff)):

```bibtex
@software{bouchagraoui2026sentinel,
  author  = {Bouchagraoui, Kaled},
  orcid   = {https://orcid.org/0009-0002-0808-5929},
  title   = {Sentinel: Computational Biology, Spatial Transcriptomics \& Clinical/Regulatory Automation Suite},
  version = {1.5.0},
  year    = {2026},
  doi     = {10.5281/zenodo.24256652},
  url     = {https://github.com/Kaled-Bouchagraoui/computational-biology-portfolio}
}
```

---

*MIT License © 2026 Kaled Bouchagraoui. Public datasets and synthetic benchmarks only; zero patient PHI.*
