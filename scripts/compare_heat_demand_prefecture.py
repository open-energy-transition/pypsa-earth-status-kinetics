# -*- coding: utf-8 -*-
# SPDX-FileCopyrightText: PyPSA-Earth and PyPSA-Eur Authors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""
Compare the residential heat demand per prefecture of a PyPSA network of Japan
with the Japan Energy Database (JED) reference.

Model heat demand is the annual demand of the heat loads, grouped by load
carrier into residential, services and urban central (district heating, which
serves residential and services together). Every heat bus is assigned to the
prefecture of its location, using the bus map of the prefecture generation
validation. The residential model demand is compared with the JED useful heat
for space and water heating; services and urban central demand are reported
separately because they cannot be split by sector.

If the network has no heat loads (e.g. electricity-only networks), the model
values are left empty instead of being reported as zero.
"""

import argparse
import logging
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import pandas as pd
import pypsa
import yaml

logger = logging.getLogger(__name__)

COLUMNS = [
    "prefecture",
    "reference_heat_useful_mwh",
    "reference_heat_final_mwh",
    "model_residential_mwh",
    "difference_mwh",
    "difference_pct",
    "normalized_absolute_error_pct_prefecture",
    "model_services_mwh",
    "model_urban_central_mwh",
    "has_bus",
    "model_year",
    "reference_year",
]


def model_heat_demand(n, bus_map, groups):
    """Return annual model heat demand per prefecture and group in MWh."""
    weights = n.snapshot_weightings.generators.reindex(n.snapshots)
    loads = n.loads[n.loads.carrier.isin(groups)]
    demand = n.loads_t.p[loads.index].mul(weights, axis=0).sum()

    location = loads.bus.map(n.buses.location)
    prefecture = location.map(bus_map.set_index("bus")["prefecture"])

    if prefecture.isna().any():
        raise ValueError("Heat loads without a prefecture in the bus map.")

    return (
        demand.groupby([prefecture, loads.carrier.map(groups)])
        .sum()
        .unstack()
        .reindex(columns=["residential", "services", "urban_central"])
        .fillna(0.0)
    )


def build_comparison(model, reference, bus_map, model_year):
    """Return the per-prefecture comparison with a total row."""
    table = reference.set_index("prefecture")[
        ["heat_useful_mwh", "heat_final_mwh"]
    ].rename(
        columns={
            "heat_useful_mwh": "reference_heat_useful_mwh",
            "heat_final_mwh": "reference_heat_final_mwh",
        }
    )
    table = table.join(model.add_prefix("model_").add_suffix("_mwh"))

    if model.empty:
        logger.warning("The network has no heat demand; comparison not available.")
    else:
        table = table.fillna(0.0)

    table["has_bus"] = table.index.isin(bus_map["prefecture"])
    table = table.rename_axis("prefecture").reset_index()

    total = table.drop(columns=["prefecture", "has_bus"]).sum(min_count=1)
    table.loc[len(table)] = {"prefecture": "total", "has_bus": True, **total}

    table["difference_mwh"] = (
        table["model_residential_mwh"] - table["reference_heat_useful_mwh"]
    )
    table["difference_pct"] = (
        100 * table["difference_mwh"] / table["reference_heat_useful_mwh"]
    )
    # Measure spatial discrepancies without cancellation across prefectures.
    regional = table.loc[table["prefecture"] != "total"]
    reference_total = regional["reference_heat_useful_mwh"].sum()
    absolute_error = regional["difference_mwh"].abs().sum(min_count=1)

    table["normalized_absolute_error_pct_prefecture"] = float("nan")

    if reference_total > 0 and not model.empty:
        table.loc[
            table["prefecture"] == "total",
            "normalized_absolute_error_pct_prefecture",
        ] = (
            100 * absolute_error / reference_total
        )

    table["model_year"] = model_year
    table["reference_year"] = int(reference["reference_year"].iloc[0])

    if table["reference_year"].iloc[0] != model_year:
        logger.warning(
            "JED reference year %s differs from model year %s.",
            table["reference_year"].iloc[0],
            model_year,
        )

    return table[COLUMNS]


def plot_comparison(table, output_path):
    """Plot reference and model heat demand per prefecture in TWh."""
    data = table[table["prefecture"] != "total"].set_index("prefecture")
    data = data.sort_values("reference_heat_useful_mwh")
    columns = {
        "reference_heat_useful_mwh": "JED residential (useful heat)",
        "model_residential_mwh": "Model residential",
        "model_urban_central_mwh": "Model urban central (residential + services)",
    }
    data = data[list(columns)].rename(columns=columns) / 1e6

    fig, ax = plt.subplots(figsize=(10, 0.3 * len(data) + 2))
    data.plot.barh(
        ax=ax, width=0.8, color=["tab:gray", "tab:blue", "tab:cyan"], zorder=3
    )
    ax.grid(axis="x", alpha=0.3, zorder=0)
    ax.set_xlabel("Annual heat demand (TWh)")
    ax.set_ylabel("")
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.legend(loc="lower right")

    total = table.set_index("prefecture").loc["total"]
    model_label = (
        "not represented in the network"
        if pd.isna(total["model_residential_mwh"])
        else f"{total['model_residential_mwh'] / 1e6:.1f} TWh"
    )
    ax.set_title(
        f"Residential heat demand per prefecture: model {int(total['model_year'])}"
        f" vs JED {int(total['reference_year'])}\n"
        f"Japan: model residential {model_label},"
        f" JED {total['reference_heat_useful_mwh'] / 1e6:.1f} TWh",
        fontsize=11,
    )
    fig.tight_layout()

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=150, bbox_inches="tight")
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--network", required=True)
    parser.add_argument("--bus-map", required=True)
    parser.add_argument("--reference", required=True)
    parser.add_argument("--config", required=True)
    parser.add_argument("--model-year", type=int, required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--plot", required=True)
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO)

    with open(args.config, encoding="utf-8") as f:
        settings = yaml.safe_load(f)

    n = pypsa.Network(args.network)
    bus_map = pd.read_csv(args.bus_map)
    reference = pd.read_csv(args.reference)

    model = model_heat_demand(n, bus_map, settings["model_groups"])
    table = build_comparison(model, reference, bus_map, args.model_year)

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    table.to_csv(output, index=False)
    plot_comparison(table, args.plot)

    total = table.set_index("prefecture").loc["total"]

    if pd.isna(total["model_residential_mwh"]):
        return

    logger.info(
        "Residential heat demand, Japan: model %.1f TWh, JED %.1f TWh (%+.0f%%)",
        total["model_residential_mwh"] / 1e6,
        total["reference_heat_useful_mwh"] / 1e6,
        total["difference_pct"],
    )


if __name__ == "__main__":
    main()
