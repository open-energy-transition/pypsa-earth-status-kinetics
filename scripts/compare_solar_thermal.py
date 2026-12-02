# -*- coding: utf-8 -*-
# SPDX-FileCopyrightText: PyPSA-Earth and PyPSA-Eur Authors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""
Compare the installed capacity and annual heat production of solar thermal in
a PyPSA network with the IEA SHC Solar Heat Worldwide reference.

The model values are taken from the heating statistics by carrier
(``heat_statistics_by_carrier.csv``): all heat production carriers whose name
contains "solar thermal". The reference covers glazed and unglazed water
collectors, which supply the same heat (space heating and hot water) as the
solar thermal generators of the model; air collectors are not included.

If the network has no solar thermal (e.g. electricity-only networks), the model
values are left empty instead of being reported as zero.
"""

import argparse
import logging
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import pandas as pd

logger = logging.getLogger(__name__)

COLUMNS = [
    "metric",
    "unit",
    "model",
    "reference",
    "difference",
    "difference_pct",
    "model_year",
    "reference_year",
]


def model_solar_thermal(statistics):
    """Return installed capacity (MWth) and annual heat (GWh) of solar thermal."""
    solar = statistics[
        statistics["carrier"].str.contains("solar thermal")
        & (statistics["category"] == "production")
    ]

    if solar.empty:
        logger.warning("The network has no solar thermal; comparison not available.")
        return float("nan"), float("nan")

    return solar["heat_capacity_mw"].sum(), solar["heat_output_mwh"].sum() / 1e3


def select_reference(reference, country):
    """Return the latest reference row of the country."""
    rows = reference[reference["country"] == country]

    if rows.empty:
        raise ValueError(f"No solar thermal reference data for {country}.")

    return rows.sort_values("year").iloc[-1]


def build_comparison(statistics, reference, country, model_year):
    """Return the model vs reference comparison table."""
    capacity, heat = model_solar_thermal(statistics)
    ref = select_reference(reference, country)

    if int(ref["year"]) != model_year:
        logger.warning(
            "Solar thermal reference year %s differs from model year %s.",
            ref["year"],
            model_year,
        )

    table = pd.DataFrame(
        {
            "metric": ["installed_capacity", "annual_heat_production"],
            "unit": ["MWth", "GWh"],
            "model": [capacity, heat],
            "reference": [ref["capacity_mwth"], ref["annual_yield_gwh"]],
        }
    )
    table["difference"] = table["model"] - table["reference"]
    table["difference_pct"] = 100 * table["difference"] / table["reference"]
    table["model_year"] = model_year
    table["reference_year"] = int(ref["year"])

    return table[COLUMNS]


def plot_comparison(table, country, output_path):
    """Plot model vs reference for installed capacity and annual heat production."""
    panels = [
        ("installed_capacity", 1e3, "Installed capacity (GWth)"),
        ("annual_heat_production", 1e3, "Annual heat production (TWh)"),
    ]
    fig, axes = plt.subplots(1, 2, figsize=(10, 4.5))

    for ax, (metric, divisor, label) in zip(axes, panels):
        row = table.set_index("metric").loc[metric]
        values = pd.Series(
            {
                "Model": row["model"] / divisor,
                f"Reference ({row['reference_year']})": row["reference"] / divisor,
            }
        )
        values.plot.bar(ax=ax, color=["tab:blue", "tab:gray"], rot=0, zorder=3)
        ax.grid(axis="y", alpha=0.3, zorder=0)
        ax.set_ylabel(label)
        title = (
            "Not represented in the network"
            if pd.isna(row["model"])
            else f"{row['difference_pct']:+.0f}% vs reference"
        )
        ax.set_title(title, fontsize=11)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)

        for index, value in enumerate(values):
            if pd.isna(value):
                continue
            ax.annotate(
                f"{value:,.2f}",
                xy=(index, value),
                xytext=(0, 3),
                textcoords="offset points",
                ha="center",
                va="bottom",
                fontsize=9,
            )

    fig.suptitle(
        f"Solar thermal: model vs Solar Heat Worldwide ({country})",
        fontsize=14,
        fontweight="bold",
    )
    fig.tight_layout()

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=150, bbox_inches="tight")
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--statistics", required=True)
    parser.add_argument("--reference", required=True)
    parser.add_argument("--country", default="JP")
    parser.add_argument("--model-year", type=int, required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--plot", required=True)
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO)

    statistics = pd.read_csv(args.statistics)
    reference = pd.read_csv(args.reference)
    table = build_comparison(statistics, reference, args.country, args.model_year)

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    table.to_csv(output, index=False)
    plot_comparison(table, args.country, args.plot)

    logger.info("Solar thermal comparison:\n%s", table.to_string(index=False))


if __name__ == "__main__":
    main()
