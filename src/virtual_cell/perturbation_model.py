"""Synthetic Benchmark: Virtual Cell Signed GRN Perturbation Simulator.

Implements a deterministic signed Gene Regulatory Network (GRN) over 10 tumor-stroma-
immune genes (TGFB1, SMAD3, COL1A1, VEGFA, KDR, IFNG, STAT1, CXCL10, CD274, MKI67) with
nonlinear Hill/saturation signal propagation purely in NumPy + Python stdlib (zero SciPy).

Simulates in-silico perturbations (TGFB1_KO, VEGFA_BLOCKADE, IFNG_STIMULATION,
DUAL_TGFB1_VEGFA_KO), computes predicted delta_log2FC and pathway activity shifts, and
evaluates prediction accuracy (Pearson r, cosine similarity, directional concordance)
against held-out stochastic single-cell cohort perturbation states.

NOTE: All regulatory networks, baseline profiles, and perturbation responses are a
deterministic synthetic benchmark for methodological demonstration—not wet-lab patient data.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

VIRTUAL_CELL_GENES: tuple[str, ...] = (
    "TGFB1",
    "SMAD3",
    "COL1A1",
    "VEGFA",
    "KDR",
    "IFNG",
    "STAT1",
    "CXCL10",
    "CD274",
    "MKI67",
)

BENCHMARK_LABEL = (
    "Synthetic Benchmark: Virtual Cell Signed GRN Perturbation Simulator (Hill Saturation)"
)


@dataclass(frozen=True)
class GRNEdge:
    """Directed signed regulatory interaction between two genes."""

    source: str
    target: str
    weight: float

    @property
    def sign(self) -> str:
        return "activation" if self.weight >= 0 else "repression"


@dataclass(frozen=True)
class PerturbationSpec:
    """In-silico perturbation specification clamping target node activities."""

    name: str
    targets: dict[str, float]
    mode: str
    description: str


DEFAULT_GRN_EDGES: tuple[GRNEdge, ...] = (
    # TGF-beta / SMAD3 / Fibrosis & immune-exclusion axis
    GRNEdge("TGFB1", "SMAD3", 0.85),
    GRNEdge("SMAD3", "COL1A1", 0.92),
    GRNEdge("TGFB1", "VEGFA", 0.36),
    GRNEdge("SMAD3", "CXCL10", -0.34),
    GRNEdge("TGFB1", "CD274", 0.20),
    # VEGF-A / KDR angiogenesis & proliferation axis
    GRNEdge("VEGFA", "KDR", 0.88),
    GRNEdge("KDR", "MKI67", 0.66),
    GRNEdge("VEGFA", "CXCL10", -0.28),
    GRNEdge("KDR", "COL1A1", 0.24),
    # Interferon-gamma / STAT1 / Immune recruitment & checkpoint axis
    GRNEdge("IFNG", "STAT1", 0.92),
    GRNEdge("STAT1", "CXCL10", 0.90),
    GRNEdge("STAT1", "CD274", 0.84),
    GRNEdge("STAT1", "MKI67", -0.46),
    GRNEdge("STAT1", "COL1A1", -0.28),
    GRNEdge("CXCL10", "IFNG", 0.16),
)

PERTURBATION_SPECS: tuple[PerturbationSpec, ...] = (
    PerturbationSpec(
        name="TGFB1_KO",
        targets={"TGFB1": 0.04},
        mode="knockout",
        description="Complete genetic knockout of TGFB1 ligand signaling.",
    ),
    PerturbationSpec(
        name="VEGFA_BLOCKADE",
        targets={"VEGFA": 0.05},
        mode="blockade",
        description="Neutralizing anti-VEGFA antibody blockade.",
    ),
    PerturbationSpec(
        name="IFNG_STIMULATION",
        targets={"IFNG": 0.94},
        mode="stimulation",
        description="Exogenous IFN-gamma cytokine stimulation.",
    ),
    PerturbationSpec(
        name="DUAL_TGFB1_VEGFA_KO",
        targets={"TGFB1": 0.04, "VEGFA": 0.05},
        mode="dual_knockout",
        description="Combined TGFB1 + VEGFA dual blockade/knockout.",
    ),
)

PATHWAY_DEFINITIONS: dict[str, tuple[str, ...]] = {
    "ECM_Fibrosis": ("TGFB1", "SMAD3", "COL1A1"),
    "Angiogenesis": ("VEGFA", "KDR"),
    "IFN_Gamma_Immunity": ("IFNG", "STAT1", "CXCL10"),
    "Immune_Checkpoint": ("CD274",),
    "Proliferation": ("MKI67",),
}

DEFAULT_BASAL_DRIVE: dict[str, float] = {
    "TGFB1": 0.56,
    "SMAD3": 0.24,
    "COL1A1": 0.22,
    "VEGFA": 0.52,
    "KDR": 0.24,
    "IFNG": 0.18,
    "STAT1": 0.16,
    "CXCL10": 0.30,
    "CD274": 0.14,
    "MKI67": 0.44,
}


@dataclass
class PerturbationBenchmarkResult:
    """Outputs and accuracy summary from the Virtual Cell perturbation simulator."""

    genes: tuple[str, ...]
    wt_state: pd.Series
    predicted_states: pd.DataFrame
    predicted_delta_log2fc: pd.DataFrame
    observed_delta_log2fc: pd.DataFrame
    pathway_shifts: pd.DataFrame
    per_perturbation_metrics: pd.DataFrame
    overall_metrics: dict[str, float]
    benchmark_label: str = BENCHMARK_LABEL
    is_synthetic_benchmark: bool = True


def build_signed_grn_matrix(
    genes: tuple[str, ...] = VIRTUAL_CELL_GENES,
    edges: tuple[GRNEdge, ...] = DEFAULT_GRN_EDGES,
) -> np.ndarray:
    """Build (n_genes, n_genes) signed matrix W where W[src, dst] is signed edge weight."""
    idx_map = {g: i for i, g in enumerate(genes)}
    w = np.zeros((len(genes), len(genes)), dtype=float)
    for edge in edges:
        if edge.source in idx_map and edge.target in idx_map:
            w[idx_map[edge.source], idx_map[edge.target]] = float(edge.weight)
    return w


def _hill_activation(x: np.ndarray, k_half: float, hill_n: float) -> np.ndarray:
    """Compute bounded Hill activation x^n / (K^n + x^n) for nonnegative inputs."""
    x_pos = np.clip(x, 0.0, None)
    x_n = np.power(x_pos, hill_n)
    k_n = float(k_half) ** hill_n
    return np.divide(x_n, x_n + k_n)


def propagate_grn_hill(
    weight_matrix: np.ndarray,
    basal_drive: np.ndarray,
    genes: tuple[str, ...] = VIRTUAL_CELL_GENES,
    clamped_targets: dict[str, float] | None = None,
    hill_n: float = 2.0,
    k_reg: float = 0.42,
    k_out: float = 0.55,
    damping: float = 0.35,
    max_iter: int = 250,
    tol: float = 1e-7,
) -> np.ndarray:
    """Propagate signed GRN activity via damped nonlinear Hill/saturation fixed-point iteration."""
    n_genes = len(genes)
    idx_map = {g: i for i, g in enumerate(genes)}
    clamped_idx = {
        idx_map[name]: float(np.clip(val, 0.01, 0.99))
        for name, val in (clamped_targets or {}).items()
        if name in idx_map
    }

    w_pos = np.clip(weight_matrix, 0.0, None)
    w_neg = np.clip(-weight_matrix, 0.0, None)

    state = np.full(n_genes, 0.40, dtype=float)
    for i, val in clamped_idx.items():
        state[i] = val

    for _ in range(max_iter):
        reg_signal = _hill_activation(state, k_half=k_reg, hill_n=hill_n)
        act_in = reg_signal @ w_pos
        rep_in = reg_signal @ w_neg
        drive = basal_drive + act_in - rep_in
        target = 0.02 + 0.96 * _hill_activation(drive, k_half=k_out, hill_n=hill_n)
        for i, val in clamped_idx.items():
            target[i] = val

        next_state = (1.0 - damping) * state + damping * target
        if float(np.max(np.abs(next_state - state))) < tol:
            state = next_state
            break
        state = next_state

    return np.clip(state, 0.01, 0.99)


def _pearson_r(a: np.ndarray, b: np.ndarray) -> float:
    ac = a - float(np.mean(a))
    bc = b - float(np.mean(b))
    denom = float(np.sqrt(np.dot(ac, ac) * np.dot(bc, bc)))
    if denom <= 1e-12:
        return 0.0
    return float(np.clip(np.dot(ac, bc) / denom, -1.0, 1.0))


def _cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    if denom <= 1e-12:
        return 0.0
    return float(np.clip(np.dot(a, b) / denom, -1.0, 1.0))


def _directional_concordance(
    y_pred: np.ndarray,
    y_obs: np.ndarray,
    deadzone: float = 0.08,
) -> float:
    """Fraction of non-trivial shifts (|obs| >= deadzone) where predicted and observed signs agree."""
    active = np.abs(y_obs) >= deadzone
    if not np.any(active):
        active = np.ones_like(y_obs, dtype=bool)
    pred_sign = np.sign(y_pred[active])
    obs_sign = np.sign(y_obs[active])
    return float(np.mean(pred_sign == obs_sign))


def generate_heldout_perturbation_states(
    genes: tuple[str, ...] = VIRTUAL_CELL_GENES,
    edges: tuple[GRNEdge, ...] = DEFAULT_GRN_EDGES,
    perturbations: tuple[PerturbationSpec, ...] = PERTURBATION_SPECS,
    n_cells_per_condition: int = 40,
    pseudocount: float = 0.02,
    seed: int = 42,
) -> pd.DataFrame:
    """Simulate a held-out stochastic single-cell cohort across WT and perturbed conditions.

    Each simulated single cell incorporates basal transcriptional heterogeneity,
    perturbed Hill kinetics / regulatory edge jitter, unmodeled secondary feedback, and
    assay-level log-normal dispersion so held-out observed delta_log2FC values reflect
    realistic biological measurement noise relative to the canonical GRN prediction.
    """
    rng = np.random.default_rng(seed)
    base_w = build_signed_grn_matrix(genes, edges)
    base_drive = np.array([DEFAULT_BASAL_DRIVE[g] for g in genes], dtype=float)

    def _simulate_cohort(clamped: dict[str, float] | None) -> np.ndarray:
        cells = np.zeros((n_cells_per_condition, len(genes)), dtype=float)
        for c in range(n_cells_per_condition):
            # Cell-level kinetic & biological variability
            w_cell = base_w * rng.normal(1.0, 0.16, size=base_w.shape)
            drive_cell = np.clip(base_drive + rng.normal(0.0, 0.06, size=len(genes)), 0.05, 0.95)
            k_reg_c = float(np.clip(0.42 + rng.normal(0.0, 0.04), 0.28, 0.58))
            k_out_c = float(np.clip(0.55 + rng.normal(0.0, 0.04), 0.38, 0.72))

            clamped_c = None
            if clamped:
                clamped_c = {
                    k: float(np.clip(v + rng.normal(0.0, 0.02), 0.02, 0.98))
                    for k, v in clamped.items()
                }
            steady = propagate_grn_hill(
                w_cell,
                drive_cell,
                genes=genes,
                clamped_targets=clamped_c,
                k_reg=k_reg_c,
                k_out=k_out_c,
            )
            cells[c] = np.clip(steady * rng.lognormal(0.0, 0.14, size=len(genes)), 0.01, 1.2)
        return cells.mean(axis=0)

    wt_mean = _simulate_cohort(None)
    obs_rows: dict[str, np.ndarray] = {}
    for spec in perturbations:
        pert_mean = _simulate_cohort(spec.targets)
        raw_lfc = np.log2((pert_mean + pseudocount) / (wt_mean + pseudocount))
        # Unmodeled secondary transcriptional / batch jitter at condition level
        obs_lfc = raw_lfc + rng.normal(0.0, 0.11, size=len(genes))
        obs_rows[spec.name] = np.round(obs_lfc, 5)

    return pd.DataFrame.from_dict(obs_rows, orient="index", columns=list(genes))


def compute_pathway_shifts(
    delta_log2fc: pd.DataFrame,
    pathways: dict[str, tuple[str, ...]] = PATHWAY_DEFINITIONS,
) -> pd.DataFrame:
    """Compute mean predicted delta_log2FC pathway activity shift per perturbation."""
    data: dict[str, pd.Series] = {}
    for pathway_name, members in pathways.items():
        cols = [g for g in members if g in delta_log2fc.columns]
        if cols:
            data[pathway_name] = np.round(delta_log2fc[cols].mean(axis=1), 4)
    return pd.DataFrame(data, index=delta_log2fc.index)


def simulate_perturbations(
    genes: tuple[str, ...] = VIRTUAL_CELL_GENES,
    edges: tuple[GRNEdge, ...] = DEFAULT_GRN_EDGES,
    perturbations: tuple[PerturbationSpec, ...] = PERTURBATION_SPECS,
    observed_delta_log2fc: pd.DataFrame | None = None,
    pseudocount: float = 0.02,
    seed: int = 42,
) -> PerturbationBenchmarkResult:
    """Run deterministic Virtual Cell GRN perturbation simulation and accuracy evaluation."""
    w = build_signed_grn_matrix(genes, edges)
    basal = np.array([DEFAULT_BASAL_DRIVE[g] for g in genes], dtype=float)

    wt_vec = propagate_grn_hill(w, basal, genes=genes, clamped_targets=None)
    wt_series = pd.Series(np.round(wt_vec, 5), index=list(genes), name="WT")

    pred_states: dict[str, np.ndarray] = {}
    pred_lfc: dict[str, np.ndarray] = {}
    for spec in perturbations:
        state_vec = propagate_grn_hill(w, basal, genes=genes, clamped_targets=spec.targets)
        pred_states[spec.name] = np.round(state_vec, 5)
        pred_lfc[spec.name] = np.round(
            np.log2((state_vec + pseudocount) / (wt_vec + pseudocount)),
            5,
        )

    pred_states_df = pd.DataFrame.from_dict(pred_states, orient="index", columns=list(genes))
    pred_lfc_df = pd.DataFrame.from_dict(pred_lfc, orient="index", columns=list(genes))

    if observed_delta_log2fc is None:
        obs_lfc_df = generate_heldout_perturbation_states(
            genes=genes,
            edges=edges,
            perturbations=perturbations,
            pseudocount=pseudocount,
            seed=seed,
        )
    else:
        obs_lfc_df = observed_delta_log2fc.loc[pred_lfc_df.index, list(genes)].copy()

    pathway_df = compute_pathway_shifts(pred_lfc_df)

    per_pert_rows: list[dict[str, Any]] = []
    for pname in pred_lfc_df.index:
        yp = pred_lfc_df.loc[pname].to_numpy(dtype=float)
        yo = obs_lfc_df.loc[pname].to_numpy(dtype=float)
        per_pert_rows.append(
            {
                "perturbation": pname,
                "pearson_r": round(_pearson_r(yp, yo), 4),
                "cosine_similarity": round(_cosine_similarity(yp, yo), 4),
                "directional_concordance": round(_directional_concordance(yp, yo), 4),
                "rmse": round(float(np.sqrt(np.mean((yp - yo) ** 2))), 4),
            }
        )
    per_pert_df = pd.DataFrame(per_pert_rows)

    yp_flat = pred_lfc_df.to_numpy(dtype=float).ravel()
    yo_flat = obs_lfc_df.to_numpy(dtype=float).ravel()
    overall_metrics = {
        "pearson_r": round(_pearson_r(yp_flat, yo_flat), 4),
        "cosine_similarity": round(_cosine_similarity(yp_flat, yo_flat), 4),
        "directional_concordance": round(_directional_concordance(yp_flat, yo_flat), 4),
        "rmse": round(float(np.sqrt(np.mean((yp_flat - yo_flat) ** 2))), 4),
    }

    return PerturbationBenchmarkResult(
        genes=genes,
        wt_state=wt_series,
        predicted_states=pred_states_df,
        predicted_delta_log2fc=pred_lfc_df,
        observed_delta_log2fc=obs_lfc_df,
        pathway_shifts=pathway_df,
        per_perturbation_metrics=per_pert_df,
        overall_metrics=overall_metrics,
    )


def render_virtual_cell_figure(
    result: PerturbationBenchmarkResult,
    output_dir: Path,
    stem: str = "virtual_cell_perturbation_map",
) -> list[str]:
    """Render 300-DPI PNG and SVG with perturbation heatmap and pred-vs-obs scatter."""
    output_dir.mkdir(parents=True, exist_ok=True)

    fig, (ax_hm, ax_sc) = plt.subplots(1, 2, figsize=(13.2, 5.4), facecolor="#0b1220")
    fig.suptitle(
        "Synthetic Benchmark: Virtual Cell Signed GRN Perturbation Response",
        color="#f8fafc",
        fontsize=13,
        fontweight="bold",
        y=0.98,
    )
    for ax in (ax_hm, ax_sc):
        ax.set_facecolor("#111a2e")
        ax.tick_params(colors="#cbd5e1", labelsize=8.5)
        for sp in ax.spines.values():
            sp.set_color("#334155")

    # Panel A: Perturbation response heatmap (predicted delta_log2FC)
    mat = result.predicted_delta_log2fc.to_numpy(dtype=float)
    vmax = max(1.0, float(np.ceil(np.max(np.abs(mat)) * 10.0) / 10.0))
    im = ax_hm.imshow(mat, cmap="RdBu_r", vmin=-vmax, vmax=vmax, aspect="auto")
    ax_hm.set_xticks(range(len(result.genes)))
    ax_hm.set_xticklabels(result.genes, rotation=35, ha="right", color="#e2e8f0", fontsize=8.5)
    ax_hm.set_yticks(range(len(result.predicted_delta_log2fc.index)))
    ax_hm.set_yticklabels(result.predicted_delta_log2fc.index, color="#e2e8f0", fontsize=8.5)
    ax_hm.set_title("A. Predicted Perturbation Response (delta_log2FC)", color="#e2e8f0", fontsize=11)

    for r_idx in range(mat.shape[0]):
        for c_idx in range(mat.shape[1]):
            val = mat[r_idx, c_idx]
            txt_color = "#0f172a" if abs(val) < 0.55 * vmax else "#f8fafc"
            ax_hm.text(
                c_idx,
                r_idx,
                f"{val:+.2f}",
                ha="center",
                va="center",
                color=txt_color,
                fontsize=7.2,
                fontweight="bold",
            )
    cbar = fig.colorbar(im, ax=ax_hm, fraction=0.046, pad=0.04)
    cbar.ax.tick_params(colors="#cbd5e1", labelsize=8)
    cbar.set_label("delta_log2FC", color="#94a3b8", fontsize=8.5)

    # Panel B: Predicted vs Observed delta_log2FC scatter across held-out perturbations
    palette = {
        "TGFB1_KO": "#38bdf8",
        "VEGFA_BLOCKADE": "#f59e0b",
        "IFNG_STIMULATION": "#34d399",
        "DUAL_TGFB1_VEGFA_KO": "#f43f5e",
    }
    yp_all = result.predicted_delta_log2fc.to_numpy(dtype=float).ravel()
    yo_all = result.observed_delta_log2fc.to_numpy(dtype=float).ravel()
    lim = max(1.0, float(max(np.max(np.abs(yp_all)), np.max(np.abs(yo_all)))) + 0.3)

    ax_sc.axhline(0.0, color="#334155", linewidth=0.8)
    ax_sc.axvline(0.0, color="#334155", linewidth=0.8)
    ax_sc.plot([-lim, lim], [-lim, lim], color="#94a3b8", linestyle="--", linewidth=1.0, label="Identity (y=x)")

    for pname in result.predicted_delta_log2fc.index:
        yp = result.predicted_delta_log2fc.loc[pname].to_numpy(dtype=float)
        yo = result.observed_delta_log2fc.loc[pname].to_numpy(dtype=float)
        ax_sc.scatter(
            yo,
            yp,
            s=48,
            alpha=0.9,
            color=palette.get(pname, "#a78bfa"),
            edgecolors="#0f172a",
            linewidths=0.5,
            label=pname,
        )

    m = result.overall_metrics
    ax_sc.text(
        0.04,
        0.82,
        (
            f"Pearson r = {m['pearson_r']:.4f}\n"
            f"Cosine Sim = {m['cosine_similarity']:.4f}\n"
            f"Concordance = {m['directional_concordance']:.4f}"
        ),
        transform=ax_sc.transAxes,
        color="#e2e8f0",
        fontsize=8.5,
        bbox={"facecolor": "#0f172a", "alpha": 0.85, "edgecolor": "#334155", "boxstyle": "round,pad=0.35"},
    )
    ax_sc.set_xlim(-lim, lim)
    ax_sc.set_ylim(-lim, lim)
    ax_sc.set_title("B. Predicted vs. Held-Out Observed delta_log2FC", color="#e2e8f0", fontsize=11)
    ax_sc.set_xlabel("Observed delta_log2FC (Held-Out Synthetic Cohort)", color="#94a3b8", fontsize=9)
    ax_sc.set_ylabel("Predicted delta_log2FC (Virtual Cell GRN)", color="#94a3b8", fontsize=9)
    ax_sc.legend(frameon=False, labelcolor="#e2e8f0", fontsize=7.8, loc="lower right")

    fig.tight_layout(rect=[0.0, 0.0, 1.0, 0.94])
    png_path = output_dir / f"{stem}.png"
    svg_path = output_dir / f"{stem}.svg"
    fig.savefig(png_path, dpi=300, bbox_inches="tight", facecolor=fig.get_facecolor())
    fig.savefig(svg_path, bbox_inches="tight", facecolor=fig.get_facecolor())
    plt.close(fig)
    return [str(png_path), str(svg_path)]


def run_virtual_cell_benchmark(
    output_dir: Path,
    seed: int = 42,
    render_plots: bool = True,
) -> dict[str, Any]:
    """Run the end-to-end synthetic Virtual Cell perturbation benchmark and export outputs."""
    output_dir.mkdir(parents=True, exist_ok=True)
    result = simulate_perturbations(seed=seed)

    figures: list[str] = []
    if render_plots:
        figures = render_virtual_cell_figure(result, output_dir)

    payload: dict[str, Any] = {
        "benchmark_label": BENCHMARK_LABEL,
        "is_synthetic_benchmark": True,
        "model": "Signed GRN with Damped Nonlinear Hill/Saturation Propagation (Pure NumPy)",
        "genes": list(result.genes),
        "perturbations": list(result.predicted_delta_log2fc.index),
        "grn_edges": [
            {
                "source": e.source,
                "target": e.target,
                "weight": e.weight,
                "sign": e.sign,
            }
            for e in DEFAULT_GRN_EDGES
        ],
        "wt_baseline_state": {k: float(v) for k, v in result.wt_state.items()},
        "overall_metrics": result.overall_metrics,
        "per_perturbation_metrics": result.per_perturbation_metrics.to_dict(orient="records"),
        "predicted_delta_log2fc": result.predicted_delta_log2fc.to_dict(orient="index"),
        "observed_delta_log2fc": result.observed_delta_log2fc.to_dict(orient="index"),
        "pathway_activity_shifts": result.pathway_shifts.to_dict(orient="index"),
        "figures": figures,
    }
    metrics_path = output_dir / "virtual_cell_metrics.json"
    metrics_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    payload["metrics_path"] = str(metrics_path)
    return payload


if __name__ == "__main__":
    summary = run_virtual_cell_benchmark(Path("output/spatial_biology_run"))
    print(json.dumps(summary["overall_metrics"], indent=2))
