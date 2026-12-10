"""Offline unit and integration tests for real_visium_runner (v1.3.0)."""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import numpy as np

from src.spatial_biology.real_visium_runner import (
    VISIUM_DATASET_NAME,
    load_visium_matrix_market,
    run_real_visium_pipeline,
)


def _create_mock_visium_dir(base_dir: Path, n_spots: int = 45, n_genes: int = 25) -> tuple[Path, Path]:
    """Create a synthetic 10x Matrix Market + spatial directory in tmp_path."""
    rng = np.random.default_rng(123)
    matrix_dir = base_dir / "filtered_feature_bc_matrix"
    spatial_dir = base_dir / "spatial"
    matrix_dir.mkdir(parents=True, exist_ok=True)
    spatial_dir.mkdir(parents=True, exist_ok=True)

    barcodes = [f"BARCODE_{i:03d}-1" for i in range(n_spots)]
    with gzip.open(matrix_dir / "barcodes.tsv.gz", "wt", encoding="utf-8") as fh:
        fh.write("\n".join(barcodes) + "\n")

    genes = [f"GENE_{i:02d}" for i in range(n_genes - 2)] + ["mt-Co1", "mt-Nd1"]
    with gzip.open(matrix_dir / "features.tsv.gz", "wt", encoding="utf-8") as fh:
        for idx, g in enumerate(genes):
            fh.write(f"ENSMUSG{idx:08d}\t{g}\tGene Expression\n")

    # Spatially structured counts so Moran's I has real signal
    counts = rng.poisson(3.0, size=(n_genes, n_spots))
    counts[0, : n_spots // 2] += 25
    counts[1, n_spots // 2 :] += 22
    nz_r, nz_c = np.nonzero(counts)
    with gzip.open(matrix_dir / "matrix.mtx.gz", "wt", encoding="utf-8") as fh:
        fh.write("%%MatrixMarket matrix coordinate integer general\n")
        fh.write(f"{n_genes} {n_spots} {len(nz_r)}\n")
        for r, c in zip(nz_r, nz_c, strict=True):
            fh.write(f"{r + 1} {c + 1} {int(counts[r, c])}\n")

    pos_lines = []
    side = int(np.ceil(np.sqrt(n_spots)))
    for i, bc in enumerate(barcodes):
        r, c = divmod(i, side)
        pos_lines.append(f"{bc},1,{r},{c},{r * 100},{c * 100}")
    (spatial_dir / "tissue_positions_list.csv").write_text("\n".join(pos_lines) + "\n", encoding="utf-8")
    return matrix_dir, spatial_dir


def test_load_visium_matrix_market_offline(tmp_path: Path) -> None:
    matrix_dir, spatial_dir = _create_mock_visium_dir(tmp_path)
    ds, raw_stats = load_visium_matrix_market(
        matrix_dir=matrix_dir,
        spatial_dir=spatial_dir,
        n_top_genes=15,
        n_clusters=3,
        seed=42,
    )
    assert raw_stats["n_spots_raw"] == 45
    assert raw_stats["n_genes_total"] == 25
    assert ds.platform == VISIUM_DATASET_NAME
    assert ds.coords.shape == (45, 2)
    assert ds.domains.nunique() == 3


def test_run_real_visium_pipeline_offline(tmp_path: Path) -> None:
    matrix_dir, spatial_dir = _create_mock_visium_dir(tmp_path)
    out_dir = tmp_path / "output"
    metrics = run_real_visium_pipeline(
        matrix_dir=matrix_dir,
        spatial_dir=spatial_dir,
        output_dir=out_dir,
        n_top_genes=15,
        n_clusters=3,
        k_neighbors=4,
        seed=42,
    )
    assert metrics["n_spots_raw"] == 45
    assert metrics["n_spots_qc"] > 0
    assert len(metrics["top_svgs"]) > 0
    assert (out_dir / "real_visium_metrics.json").exists()
    assert (out_dir / "real_visium_tissue_analysis.png").exists()
    assert (out_dir / "real_visium_tissue_analysis.svg").exists()

    loaded = json.loads((out_dir / "real_visium_metrics.json").read_text(encoding="utf-8"))
    assert loaded["dataset"] == VISIUM_DATASET_NAME
