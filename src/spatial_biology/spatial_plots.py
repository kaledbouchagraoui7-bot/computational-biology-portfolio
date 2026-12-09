"""Publication-Ready Spatial Transcriptomics Figures (.png + .svg)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

if TYPE_CHECKING:
    from src.spatial_biology.spatial_qc_pipeline import SpatialTissueDataset


def _save_both(fig: plt.Figure, stem: Path) -> list[str]:
    png = stem.with_suffix(".png")
    svg = stem.with_suffix(".svg")
    fig.savefig(png, dpi=300, bbox_inches="tight", facecolor=fig.get_facecolor())
    fig.savefig(svg, bbox_inches="tight", facecolor=fig.get_facecolor())
    plt.close(fig)
    return [str(png), str(svg)]


def render_all_spatial_figures(
    filtered: SpatialTissueDataset,
    qc_df: pd.DataFrame,
    morans_df: pd.DataFrame,
    nhood_df: pd.DataFrame,
    ligrec_df: pd.DataFrame,
    output_dir: Path,
) -> list[str]:
    output_dir.mkdir(parents=True, exist_ok=True)
    paths: list[str] = []

    # 1. Tissue domains + QC counts histogram
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11, 4.5), facecolor="#0b1220")
    for ax in (ax1, ax2):
        ax.set_facecolor("#111a2e")
        ax.tick_params(colors="#cbd5e1")
        for sp in ax.spines.values():
            sp.set_color("#334155")
    palette = {"Tumor_Core": "#f43f5e", "Invasive_Margin": "#f59e0b", "Stroma": "#38bdf8", "TLS_Immune": "#34d399"}
    for dom in sorted(filtered.domains.unique()):
        mask = (filtered.domains == dom).to_numpy()
        ax1.scatter(filtered.coords[mask, 0], filtered.coords[mask, 1], s=26, label=dom, color=palette.get(dom, "#a78bfa"), alpha=0.9)
    ax1.set_title("Spatial Tissue Domains (QC-Filtered)", color="#e2e8f0", fontsize=11)
    ax1.set_xlabel("X (µm)", color="#94a3b8")
    ax1.set_ylabel("Y (µm)", color="#94a3b8")
    ax1.legend(frameon=False, labelcolor="#e2e8f0", fontsize=8)

    ax2.hist(qc_df.loc[qc_df["qc_pass"], "total_counts"], bins=18, color="#00f0ff", alpha=0.8, label="Pass")
    ax2.hist(qc_df.loc[~qc_df["qc_pass"], "total_counts"], bins=8, color="#f43f5e", alpha=0.8, label="Filtered")
    ax2.set_title("Per-Spot UMI Count Distribution", color="#e2e8f0", fontsize=11)
    ax2.set_xlabel("Total Counts", color="#94a3b8")
    ax2.set_ylabel("Spots", color="#94a3b8")
    ax2.legend(frameon=False, labelcolor="#e2e8f0", fontsize=8)
    paths.extend(_save_both(fig, output_dir / "spatial_tissue_domains_qc"))

    # 2. Top spatially variable gene + Moran's I bar chart
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11, 4.5), facecolor="#0b1220")
    for ax in (ax1, ax2):
        ax.set_facecolor("#111a2e")
        ax.tick_params(colors="#cbd5e1")
        for sp in ax.spines.values():
            sp.set_color("#334155")
    top_gene = str(morans_df.iloc[0]["gene"])
    vals = np.log1p(filtered.counts[top_gene].to_numpy(dtype=float))
    sc = ax1.scatter(filtered.coords[:, 0], filtered.coords[:, 1], c=vals, cmap="viridis", s=28)
    cbar = fig.colorbar(sc, ax=ax1)
    cbar.ax.tick_params(colors="#cbd5e1")
    ax1.set_title(f"Top SVG Spatial Expression: {top_gene}", color="#e2e8f0", fontsize=11)

    top_n = morans_df.head(10).iloc[::-1]
    ax2.barh(top_n["gene"], top_n["morans_i"], color="#38bdf8")
    ax2.set_title("Top 10 Genes by Moran's I", color="#e2e8f0", fontsize=11)
    ax2.set_xlabel("Moran's I", color="#94a3b8")
    paths.extend(_save_both(fig, output_dir / "spatial_morans_i_svgs"))

    # 3. Neighborhood enrichment heatmap + Ligand-Receptor interaction dotplot
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11.5, 4.6), facecolor="#0b1220")
    for ax in (ax1, ax2):
        ax.set_facecolor("#111a2e")
        ax.tick_params(colors="#cbd5e1")
        for sp in ax.spines.values():
            sp.set_color("#334155")
    im = ax1.imshow(nhood_df.to_numpy(dtype=float), cmap="coolwarm", vmin=-8, vmax=8)
    ax1.set_xticks(range(len(nhood_df.columns)))
    ax1.set_xticklabels(nhood_df.columns, rotation=30, ha="right", color="#cbd5e1", fontsize=8)
    ax1.set_yticks(range(len(nhood_df.index)))
    ax1.set_yticklabels(nhood_df.index, color="#cbd5e1", fontsize=8)
    ax1.set_title("Neighborhood Enrichment Z-Score", color="#e2e8f0", fontsize=11)
    cbar2 = fig.colorbar(im, ax=ax1)
    cbar2.ax.tick_params(colors="#cbd5e1")

    if not ligrec_df.empty:
        sizes = np.clip((1.0 - ligrec_df["fdr_bh"].to_numpy()) * 220.0, 40.0, 240.0)
        ax2.scatter(ligrec_df["mean_spatial_score"], ligrec_df["pair"], s=sizes, color="#34d399", alpha=0.9)
    ax2.set_title("Spatial Ligand-Receptor Interactions", color="#e2e8f0", fontsize=11)
    ax2.set_xlabel("Mean Spatial Co-expression Score", color="#94a3b8")
    paths.extend(_save_both(fig, output_dir / "spatial_nhood_ligrec"))

    return paths
