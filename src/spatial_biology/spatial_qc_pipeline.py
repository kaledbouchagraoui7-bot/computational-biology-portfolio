"""Reproducible Spatial Transcriptomics QC, Spatial Graph, Moran's I & LigRec Pipeline."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

CURATED_LIGREC_PAIRS: tuple[tuple[str, str], ...] = (
    ("CXCL12", "CXCR4"),
    ("TGFB1", "TGFBR1"),
    ("VEGFA", "KDR"),
    ("CCL2", "CCR2"),
    ("SPP1", "CD44"),
)


@dataclass
class SpatialTissueDataset:
    counts: pd.DataFrame  # spots x genes
    coords: np.ndarray  # (n_spots, 2)
    domains: pd.Series  # spot domain labels
    platform: str = "Visium_Benchmark"


def _benjamini_hochberg(pvals: np.ndarray) -> np.ndarray:
    n = len(pvals)
    if n == 0:
        return np.array([], dtype=float)
    order = np.argsort(pvals)
    ranked = pvals[order]
    adj = ranked * n / (np.arange(1, n + 1))
    adj = np.minimum.accumulate(adj[::-1])[::-1]
    adj = np.clip(adj, 0.0, 1.0)
    out = np.empty_like(adj)
    out[order] = adj
    return out


def generate_benchmark_spatial_tissue(
    n_spots: int = 320,
    seed: int = 42,
) -> SpatialTissueDataset:
    """Generate a deterministic 2D tissue with 4 spatial domains, marker gradients, and noise."""
    rng = np.random.default_rng(seed)
    side = int(np.ceil(np.sqrt(n_spots)))
    xs, ys = np.meshgrid(np.linspace(0.0, 100.0, side), np.linspace(0.0, 100.0, side))
    coords = np.column_stack([xs.ravel(), ys.ravel()])[:n_spots]
    coords += rng.normal(0.0, 0.6, size=coords.shape)

    cx, cy = coords[:, 0] - 50.0, coords[:, 1] - 50.0
    dist = np.hypot(cx, cy)
    domains = np.where(
        dist < 22.0,
        "Tumor_Core",
        np.where(
            dist < 36.0,
            "Invasive_Margin",
            np.where((coords[:, 0] > 62.0) & (coords[:, 1] > 62.0), "TLS_Immune", "Stroma"),
        ),
    )

    genes = [
        "EPCAM", "MKI67", "COL1A1", "CD3E", "MS4A1",
        "CXCL12", "CXCR4", "TGFB1", "TGFBR1", "VEGFA", "KDR",
        "CCL2", "CCR2", "SPP1", "CD44",
        "MT-CO1", "MT-ND1", "NOISE_1", "NOISE_2",
    ]
    mat = rng.poisson(1.5, size=(n_spots, len(genes))).astype(float)
    df = pd.DataFrame(mat, index=[f"spot_{i:04d}" for i in range(n_spots)], columns=genes)

    is_tumor = domains == "Tumor_Core"
    is_margin = domains == "Invasive_Margin"
    is_stroma = domains == "Stroma"
    is_tls = domains == "TLS_Immune"

    df.loc[is_tumor, ["EPCAM", "MKI67", "VEGFA", "SPP1"]] += rng.poisson(18.0, size=(is_tumor.sum(), 4))
    df.loc[is_margin, ["TGFB1", "TGFBR1", "KDR", "CD44", "CCL2"]] += rng.poisson(14.0, size=(is_margin.sum(), 5))
    df.loc[is_stroma, ["COL1A1", "CXCL12"]] += rng.poisson(16.0, size=(is_stroma.sum(), 2))
    df.loc[is_tls, ["CD3E", "MS4A1", "CXCR4", "CCR2"]] += rng.poisson(17.0, size=(is_tls.sum(), 4))
    df[["MT-CO1", "MT-ND1"]] += rng.poisson(2.0, size=(n_spots, 2))

    # Inject 6% low-quality / high-MT spots to test QC filtering
    low_q_idx = rng.choice(n_spots, size=max(4, n_spots // 16), replace=False)
    df.iloc[low_q_idx, :] = 0.0
    df.iloc[low_q_idx, df.columns.get_loc("MT-CO1")] = 25.0
    df.iloc[low_q_idx, df.columns.get_loc("MT-ND1")] = 20.0

    return SpatialTissueDataset(
        counts=df,
        coords=coords,
        domains=pd.Series(domains, index=df.index, name="domain"),
    )


def compute_spatial_qc(
    dataset: SpatialTissueDataset,
    min_counts: float = 15.0,
    min_genes: int = 5,
    max_pct_mt: float = 30.0,
) -> tuple[SpatialTissueDataset, pd.DataFrame]:
    """Compute per-spot QC metrics and filter low-quality spots."""
    counts = dataset.counts
    total_counts = counts.sum(axis=1)
    n_genes = (counts > 0).sum(axis=1)
    mt_cols = [c for c in counts.columns if c.upper().startswith("MT-")]
    mt_sum = counts[mt_cols].sum(axis=1) if mt_cols else pd.Series(0.0, index=counts.index)
    pct_mt = np.where(total_counts > 0, (mt_sum / total_counts) * 100.0, 100.0)

    qc_df = pd.DataFrame(
        {
            "total_counts": total_counts,
            "n_genes_by_counts": n_genes,
            "pct_counts_mt": np.round(pct_mt, 2),
        },
        index=counts.index,
    )
    keep = (qc_df["total_counts"] >= min_counts) & (qc_df["n_genes_by_counts"] >= min_genes) & (qc_df["pct_counts_mt"] <= max_pct_mt)
    qc_df["qc_pass"] = keep

    filtered = SpatialTissueDataset(
        counts=counts.loc[keep].copy(),
        coords=dataset.coords[keep.to_numpy()],
        domains=dataset.domains.loc[keep].copy(),
        platform=dataset.platform,
    )
    return filtered, qc_df


def build_spatial_neighbors(
    coords: np.ndarray,
    n_neighbors: int = 6,
    radius: float | None = None,
) -> np.ndarray:
    """Build a symmetric row-normalized spatial adjacency matrix."""
    n = coords.shape[0]
    if n == 0:
        return np.zeros((0, 0), dtype=float)
    diff = coords[:, None, :] - coords[None, :, :]
    dists = np.hypot(diff[:, :, 0], diff[:, :, 1])
    np.fill_diagonal(dists, np.inf)

    adj = np.zeros((n, n), dtype=float)
    if radius is not None:
        adj[dists <= radius] = 1.0
    else:
        k = min(n_neighbors, max(1, n - 1))
        nn_idx = np.argsort(dists, axis=1)[:, :k]
        rows = np.repeat(np.arange(n), k)
        adj[rows, nn_idx.ravel()] = 1.0
    adj = np.maximum(adj, adj.T)
    return adj


def _morans_i_stat(x: np.ndarray, w: np.ndarray, s0: float) -> float:
    xc = x - x.mean()
    denom = float(np.dot(xc, xc))
    if denom <= 1e-12 or s0 <= 1e-12:
        return 0.0
    num = float(xc @ (w @ xc))
    return (len(x) / s0) * (num / denom)


def compute_morans_i(
    counts: pd.DataFrame,
    adj: np.ndarray,
    n_perms: int = 199,
    seed: int = 42,
) -> pd.DataFrame:
    """Compute Moran's I spatial autocorrelation with permutation p-values and BH FDR."""
    rng = np.random.default_rng(seed)
    w = adj.astype(float)
    s0 = float(w.sum())
    n = counts.shape[0]

    rows: list[dict[str, Any]] = []
    for gene in counts.columns:
        x = np.log1p(counts[gene].to_numpy(dtype=float))
        obs_i = _morans_i_stat(x, w, s0)
        ge_count = 0
        for _ in range(n_perms):
            perm_x = rng.permutation(x)
            if _morans_i_stat(perm_x, w, s0) >= obs_i:
                ge_count += 1
        pval = (ge_count + 1) / (n_perms + 1)
        rows.append({"gene": gene, "morans_i": round(obs_i, 4), "pval_perm": round(pval, 4), "n_spots": n})

    res = pd.DataFrame(rows).sort_values("morans_i", ascending=False).reset_index(drop=True)
    res["fdr_bh"] = np.round(_benjamini_hochberg(res["pval_perm"].to_numpy()), 4)
    return res


def compute_neighborhood_enrichment(
    domains: pd.Series,
    adj: np.ndarray,
    n_perms: int = 199,
    seed: int = 42,
) -> pd.DataFrame:
    """Compute domain-domain neighborhood enrichment Z-score matrix."""
    rng = np.random.default_rng(seed)
    labels = sorted(domains.unique().tolist())
    cat = pd.Categorical(domains, categories=labels)
    codes = cat.codes
    k = len(labels)

    def _pair_counts(c: np.ndarray) -> np.ndarray:
        onehot = np.eye(k, dtype=float)[c]
        return onehot.T @ adj @ onehot

    obs = _pair_counts(codes)
    perms = np.zeros((n_perms, k, k), dtype=float)
    for i in range(n_perms):
        perms[i] = _pair_counts(rng.permutation(codes))

    mean = perms.mean(axis=0)
    std = np.where(perms.std(axis=0) > 1e-9, perms.std(axis=0), 1.0)
    zmat = np.round((obs - mean) / std, 3)
    return pd.DataFrame(zmat, index=labels, columns=labels)


def compute_ligand_receptor_interactions(
    counts: pd.DataFrame,
    adj: np.ndarray,
    pairs: tuple[tuple[str, str], ...] = CURATED_LIGREC_PAIRS,
    n_perms: int = 199,
    seed: int = 42,
) -> pd.DataFrame:
    """Score spatial ligand-receptor co-expression across adjacent spots."""
    rng = np.random.default_rng(seed)
    row_sums = adj.sum(axis=1, keepdims=True)
    w_norm = np.divide(adj, np.where(row_sums > 0, row_sums, 1.0))

    rows: list[dict[str, Any]] = []
    for lig, rec in pairs:
        if lig not in counts.columns or rec not in counts.columns:
            continue
        l_vec = np.log1p(counts[lig].to_numpy(dtype=float))
        r_vec = np.log1p(counts[rec].to_numpy(dtype=float))
        obs_score = float(np.mean(l_vec * (w_norm @ r_vec)))
        ge_count = 0
        for _ in range(n_perms):
            perm_r = rng.permutation(r_vec)
            if float(np.mean(l_vec * (w_norm @ perm_r))) >= obs_score:
                ge_count += 1
        pval = (ge_count + 1) / (n_perms + 1)
        rows.append(
            {
                "ligand": lig,
                "receptor": rec,
                "pair": f"{lig}-{rec}",
                "mean_spatial_score": round(obs_score, 4),
                "pval_perm": round(pval, 4),
            }
        )

    df = pd.DataFrame(rows).sort_values("mean_spatial_score", ascending=False).reset_index(drop=True)
    if not df.empty:
        df["fdr_bh"] = np.round(_benjamini_hochberg(df["pval_perm"].to_numpy()), 4)
    return df


def run_spatial_pipeline(
    output_dir: Path,
    n_spots: int = 320,
    seed: int = 42,
    render_plots: bool = True,
) -> dict[str, Any]:
    """Run the full end-to-end Spatial Biology pipeline and export metrics + figures."""
    output_dir.mkdir(parents=True, exist_ok=True)
    raw = generate_benchmark_spatial_tissue(n_spots=n_spots, seed=seed)
    filtered, qc_df = compute_spatial_qc(raw)
    adj = build_spatial_neighbors(filtered.coords, n_neighbors=6)
    morans = compute_morans_i(filtered.counts, adj, n_perms=199, seed=seed)
    nhood = compute_neighborhood_enrichment(filtered.domains, adj, n_perms=199, seed=seed)
    ligrec = compute_ligand_receptor_interactions(filtered.counts, adj, n_perms=199, seed=seed)

    morans.to_csv(output_dir / "morans_i.csv", index=False)
    nhood.to_csv(output_dir / "nhood_enrichment.csv")
    ligrec.to_csv(output_dir / "ligrec_scores.csv", index=False)

    figures: list[str] = []
    if render_plots:
        from src.spatial_biology.spatial_plots import render_all_spatial_figures

        figures = render_all_spatial_figures(
            filtered=filtered,
            qc_df=qc_df,
            morans_df=morans,
            nhood_df=nhood,
            ligrec_df=ligrec,
            output_dir=output_dir,
        )

    top_svg = morans.iloc[0].to_dict() if not morans.empty else {}
    top_lr = ligrec.iloc[0].to_dict() if not ligrec.empty else {}
    summary = {
        "platform": filtered.platform,
        "raw_spots": int(raw.counts.shape[0]),
        "qc_passed_spots": int(filtered.counts.shape[0]),
        "qc_filtered_out": int(raw.counts.shape[0] - filtered.counts.shape[0]),
        "n_genes": int(filtered.counts.shape[1]),
        "domains": filtered.domains.value_counts().to_dict(),
        "top_morans_i_gene": top_svg,
        "top_ligrec_pair": top_lr,
        "significant_svgs_fdr_lt_0_05": int((morans["fdr_bh"] < 0.05).sum()),
        "figures": figures,
    }
    (output_dir / "spatial_metrics.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary
