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
    "heat_consumption_mwh",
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


def heat_ports(n, weights):
    """Identify heat ports and their nominal direction of energy supply."""
    records = []

    for port in sorted(col[3:] for col in n.links.columns if col.startswith("bus")):
        buses = n.links[f"bus{port}"]
        links = buses.index[buses.map(n.buses.carrier).map(is_heat_carrier)]

        if links.empty:
            continue

        coefficient = (
            pd.Series(-1.0, index=links)
            if port == "0"
            else heat_port_efficiency(n, links, port, weights)
        )

        records.append(
            pd.DataFrame(
                {
                    "link": links,
                    "port": port,
                    "bus": buses.loc[links].values,
                    "coefficient": coefficient.reindex(links).values,
                }
            )
        )

    if not records:
        return pd.DataFrame(columns=["link", "port", "bus", "coefficient", "transfer"])

    ports = pd.concat(records, ignore_index=True)

    inputs = set(ports.loc[ports.coefficient < 0, "link"])
    outputs = set(ports.loc[ports.coefficient > 0, "link"])

    ports["transfer"] = ports.link.isin(inputs & outputs)

    return ports


def annual_port_flows(n, weights, ports):
    """Return weighted heat injections and withdrawals at each port."""
    ports = ports.copy()
    ports["supply_mwh"] = 0.0
    ports["withdrawal_mwh"] = 0.0

    for port, group in ports.groupby("port"):
        flows = -n.links_t[f"p{port}"][group.link.tolist()]

        ports.loc[group.index, "supply_mwh"] = (
            flows.clip(lower=0).mul(weights, axis=0).sum().reindex(group.link).values
        )
        ports.loc[group.index, "withdrawal_mwh"] = (
            -flows.clip(upper=0).mul(weights, axis=0).sum().reindex(group.link).values
        )

    return ports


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
    """Calculate heat production, consumption and internal transfers."""
    ports = annual_port_flows(n, weights, heat_ports(n, weights))

    if ports.empty:
        return pd.DataFrame(columns=COLUMNS)

    records = []

    for link, group in ports.groupby("link"):
        capacity = n.links.at[link, "p_nom_opt"]
        carrier = n.links.at[link, "carrier"]

        if group.transfer.any():
            outputs = group[group.coefficient > 0]

            records.append(
                {
                    "carrier": carrier,
                    "component": "Link",
                    "category": "transfer",
                    "input_capacity_mw": capacity,
                    "heat_capacity_mw": capacity * outputs.coefficient.sum(),
                    "heat_output_mwh": group.supply_mwh.sum(),
                    "input_mwh": group.withdrawal_mwh.sum(),
                }
            )
            continue

        output_coefficient = group.coefficient.clip(lower=0).sum()
        input_coefficient = -group.coefficient.clip(upper=0).sum()

        production = group.supply_mwh.sum()
        consumption = group.withdrawal_mwh.sum()

        if output_coefficient > 0 or production > 0:
            records.append(
                {
                    "carrier": carrier,
                    "component": "Link",
                    "category": "production",
                    "input_capacity_mw": capacity,
                    "heat_capacity_mw": capacity * output_coefficient,
                    "heat_output_mwh": production,
                    "input_mwh": (n.links_t.p0[link] * weights).sum(),
                }
            )

        if input_coefficient > 0 or consumption > 0:
            records.append(
                {
                    "carrier": carrier,
                    "component": "Link",
                    "category": "consumption",
                    "input_capacity_mw": float("nan"),
                    "heat_capacity_mw": float("nan"),
                    "heat_output_mwh": -consumption,
                    "input_mwh": float("nan"),
                }
            )

    return pd.DataFrame(records, columns=COLUMNS)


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

    tables = [
        link_heat_statistics(n, weights),
        generator_heat_statistics(n, weights),
    ]
    tables = [table for table in tables if not table.empty]

    if not tables:
        logger.warning("No heating components found in the network.")
        return pd.DataFrame(columns=COLUMNS)

    assets = pd.concat(tables)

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
    """Calculate heat production, consumption and net transfers by sector."""
    ports = heat_ports(n, weights)
    ports = ports[ports.bus.isin(heat_buses)]
    ports = annual_port_flows(n, weights, ports)

    if ports.empty:
        return pd.DataFrame(columns=["production", "transfer", "consumption"])

    ports["sector"] = ports.bus.map(n.buses.carrier)

    ports["production"] = ports.supply_mwh.where(~ports.transfer, 0.0)
    ports["consumption"] = ports.withdrawal_mwh.where(~ports.transfer, 0.0)
    ports["transfer_net"] = (ports.supply_mwh - ports.withdrawal_mwh).where(
        ports.transfer, 0.0
    )

    return (
        ports.groupby("sector")[["production", "transfer_net", "consumption"]]
        .sum()
        .rename(columns={"transfer_net": "transfer"})
    )


def heat_demand_statistics(n, weights):
    """
    Annual heat balance per heat sector.

    The sector is the carrier of the heat bus, e.g. "residential rural heat".
    The heat balance accounts for production, net internal transfers,
    technology heat consumption, final demand and load shedding.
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
            "heat_consumption_mwh": link_flows["consumption"],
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
        - table["heat_consumption_mwh"]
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
