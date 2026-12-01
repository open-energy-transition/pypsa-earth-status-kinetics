# -*- coding: utf-8 -*-
# SPDX-FileCopyrightText: PyPSA-Earth and PyPSA-Eur Authors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Calculate annual heating sector statistics from solved PyPSA networks."""

import argparse
import logging
from pathlib import Path

import pandas as pd
import pypsa

logger = logging.getLogger(__name__)

HEAT_BUS_KEYWORDS = ("heat", "water tanks", "water pits")

COLUMNS = [
    "carrier",
    "component",
    "category",
    "input_capacity_mw",
    "heat_capacity_mw",
    "heat_output_mwh",
    "input_mwh",
    "efficiency",
]

DEMAND_COLUMNS = [
    "sector",
    "heat_demand_mwh",
    "heat_production_mwh",
    "transfer_net_mwh",
    "unmet_heat_mwh",
    "unmet_heat_share_pct",
    "balance_residual_mwh",
]


def snapshot_weights(n):
    """Return generator snapshot weights, validating their completeness."""
    weights = n.snapshot_weightings.generators.reindex(n.snapshots)

    if weights.isna().any() or (weights < 0).any():
        raise ValueError("Invalid generator snapshot weights.")

    return weights


def is_heat_carrier(carrier):
    """Return True if a bus carrier belongs to the heating sector."""
    return any(keyword in str(carrier) for keyword in HEAT_BUS_KEYWORDS)


def link_heat_category(n, links):
    """
    Classify links that feed heat buses as heat production or heat transfer.

    A link whose input (bus0) is itself a heat or thermal storage bus only moves
    heat that was already produced (e.g. water tank chargers and dischargers),
    so it is an internal heat transfer and not heat production.
    """
    from_heat_bus = n.links.loc[links, "bus0"].map(n.buses.carrier).map(is_heat_carrier)
    return from_heat_bus.map({True: "transfer", False: "production"})


def generator_dispatch(n, generators, weights):
    """Annual dispatch of generators in MWh, accounting for the sign attribute."""
    return (
        n.generators_t.p[generators]
        .mul(n.generators.loc[generators, "sign"], axis=1)
        .mul(weights, axis=0)
        .sum()
    )


def heat_port_efficiency(n, links, port, weights):
    """
    Efficiency of the heat output port of each link.

    Time-varying efficiencies (e.g. heat pump COP) are averaged over the year,
    weighted by snapshot weightings.
    """
    column = "efficiency" if port == "1" else f"efficiency{port}"
    efficiency = n.links.loc[links, column].astype(float)

    varying = n.links_t[column].columns.intersection(links)
    if not varying.empty:
        efficiency[varying] = (
            n.links_t[column][varying].mul(weights, axis=0).sum() / weights.sum()
        )

    return efficiency


def link_heat_statistics(n, weights):
    """Annual heat output, input and capacity of links that feed heat buses."""
    bus_carrier = n.buses.carrier
    output_port = pd.Series(index=n.links.index, dtype=object)

    # The heat output port is the first output bus (bus1, bus2, ...) on a heat bus
    for port in sorted(col[3:] for col in n.links.columns if col.startswith("bus")):
        if port == "0":
            continue
        buses = n.links[f"bus{port}"]
        on_heat_bus = buses.map(bus_carrier).map(is_heat_carrier)
        output_port = output_port.where(output_port.notna() | ~on_heat_bus, port)

    output_port = output_port.dropna()

    if output_port.empty:
        return pd.DataFrame(columns=COLUMNS)

    heat_output = pd.Series(
        {
            link: -(getattr(n.links_t, f"p{port}")[link] * weights).sum()
            for link, port in output_port.items()
        }
    )
    links = output_port.index
    energy_input = n.links_t.p0[links].mul(weights, axis=0).sum()

    # p_nom_opt is the input capacity at bus0; heat capacity = p_nom_opt x efficiency
    efficiency = pd.concat(
        [
            heat_port_efficiency(n, group.index, port, weights)
            for port, group in output_port.groupby(output_port)
        ]
    )
    input_capacity = n.links.loc[links, "p_nom_opt"]

    table = pd.DataFrame(
        {
            "carrier": n.links.loc[links, "carrier"],
            "component": "Link",
            "category": link_heat_category(n, links),
            "input_capacity_mw": input_capacity,
            "heat_capacity_mw": input_capacity * efficiency.reindex(links),
            "heat_output_mwh": heat_output,
            "input_mwh": energy_input,
        }
    )
    return table


def generator_heat_statistics(n, weights):
    """Annual heat output and capacity of generators on heat buses (solar thermal)."""
    on_heat_bus = n.generators.bus.map(n.buses.carrier).map(is_heat_carrier)
    generators = n.generators.index[on_heat_bus.fillna(False).astype(bool)]
    generators = generators[n.generators.loc[generators, "carrier"] != "load shedding"]

    if generators.empty:
        return pd.DataFrame(columns=COLUMNS)

    table = pd.DataFrame(
        {
            "carrier": n.generators.loc[generators, "carrier"],
            "component": "Generator",
            "category": "production",
            "input_capacity_mw": float("nan"),
            "heat_capacity_mw": n.generators.loc[generators, "p_nom_opt"]
            * n.generators.loc[generators, "sign"],
            "heat_output_mwh": generator_dispatch(n, generators, weights),
            "input_mwh": float("nan"),
        }
    )
    return table


def build_statistics(n):
    """Return annual heating statistics aggregated by carrier."""
    weights = snapshot_weights(n)

    assets = pd.concat(
        [link_heat_statistics(n, weights), generator_heat_statistics(n, weights)]
    )

    if assets.empty:
        logger.warning("No heating components found in the network.")
        return pd.DataFrame(columns=COLUMNS)

    table = (
        assets.groupby(["carrier", "component", "category"], as_index=False)[
            ["input_capacity_mw", "heat_capacity_mw", "heat_output_mwh", "input_mwh"]
        ]
        .sum(min_count=1)
        .sort_values("heat_output_mwh", ascending=False)
    )
    # Annual average efficiency (COP for heat pumps) = heat output / energy input
    table["efficiency"] = table["heat_output_mwh"] / table["input_mwh"]

    return table[COLUMNS].reset_index(drop=True)


def link_flows_into_heat_buses(n, weights, heat_buses):
    """
    Annual heat delivered by links into heat buses, per sector and category.

    Positive values are heat supplied to the heat bus, negative values are heat
    taken from it (e.g. water tank chargers).
    """
    flows = []
    for port in sorted(col[3:] for col in n.links.columns if col.startswith("bus")):
        links = n.links.index[n.links[f"bus{port}"].isin(heat_buses)]
        if links.empty:
            continue
        energy = -n.links_t[f"p{port}"][links].mul(weights, axis=0).sum()
        flows.append(
            pd.DataFrame(
                {
                    "sector": n.links.loc[links, f"bus{port}"].map(n.buses.carrier),
                    "category": link_heat_category(n, links),
                    "energy": energy,
                }
            )
        )

    if not flows:
        return pd.DataFrame(columns=["production", "transfer"])

    return (
        pd.concat(flows)
        .groupby(["sector", "category"])["energy"]
        .sum()
        .unstack("category")
        .reindex(columns=["production", "transfer"])
    )


def heat_demand_statistics(n, weights):
    """
    Annual heat balance per heat sector.

    The sector is the carrier of the heat bus, e.g. "residential rural heat".
    Heat demand is met by heat production, net internal heat transfers and unmet
    heat demand (load shedding). The balance residual is close to zero when
    every flow is counted once.
    """
    heat_buses = n.buses.index[n.buses.carrier.str.endswith("heat")]

    if heat_buses.empty:
        return pd.DataFrame(columns=DEMAND_COLUMNS)

    sector = n.buses.carrier

    loads = n.loads.index[n.loads.bus.isin(heat_buses)]
    demand = (
        n.loads_t.p[loads]
        .mul(weights, axis=0)
        .sum()
        .groupby(n.loads.loc[loads, "bus"].map(sector))
        .sum()
    )

    shedding = n.generators.index[
        n.generators.bus.isin(heat_buses) & (n.generators.carrier == "load shedding")
    ]
    unmet = (
        generator_dispatch(n, shedding, weights)
        .clip(lower=0)
        .groupby(n.generators.loc[shedding, "bus"].map(sector))
        .sum()
    )

    generators = n.generators.index[
        n.generators.bus.isin(heat_buses) & (n.generators.carrier != "load shedding")
    ]
    generator_production = (
        generator_dispatch(n, generators, weights)
        .groupby(n.generators.loc[generators, "bus"].map(sector))
        .sum()
    )
    link_flows = link_flows_into_heat_buses(n, weights, heat_buses)

    table = pd.DataFrame(
        {
            "heat_demand_mwh": demand,
            "heat_production_mwh": link_flows["production"].add(
                generator_production, fill_value=0
            ),
            "transfer_net_mwh": link_flows["transfer"],
            "unmet_heat_mwh": unmet,
        }
    )
    table = table.fillna(0.0).rename_axis("sector").reset_index()
    sums = table.drop(columns="sector").sum()
    table.loc[len(table)] = ["total", *sums]
    table["unmet_heat_share_pct"] = (
        100 * table["unmet_heat_mwh"] / table["heat_demand_mwh"]
    )
    table["balance_residual_mwh"] = (
        table["heat_production_mwh"]
        + table["transfer_net_mwh"]
        + table["unmet_heat_mwh"]
        - table["heat_demand_mwh"]
    )

    return table[DEMAND_COLUMNS]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--network", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--demand-output", required=True)
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO)

    n = pypsa.Network(args.network)
    table = build_statistics(n)

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    table.to_csv(output, index=False)

    demand = heat_demand_statistics(n, snapshot_weights(n))
    demand_output = Path(args.demand_output)
    demand_output.parent.mkdir(parents=True, exist_ok=True)
    demand.to_csv(demand_output, index=False)

    production = table[table["category"] == "production"]
    logger.info(
        "Annual heat production by carrier [TWh]:\n%s",
        (production.set_index("carrier")["heat_output_mwh"] / 1e6).to_string(),
    )
    logger.info(
        "Annual heat balance by sector:\n%s",
        demand.to_string(index=False),
    )


if __name__ == "__main__":
    main()
