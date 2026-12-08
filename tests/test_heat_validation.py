# SPDX-FileCopyrightText: PyPSA-Earth and PyPSA-Eur Authors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Regression tests for heating sector statistics."""

import sys
from pathlib import Path

import pandas as pd
import pypsa
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import build_network_heat_statistics as stats  # noqa: E402


def make_network():
    n = pypsa.Network()
    n.set_snapshots(range(2))
    n.snapshot_weightings.loc[:, :] = 12.0
    return n


def set_link_dispatch(n, dispatch):
    n.links["p_nom_opt"] = n.links["p_nom"]
    n.links_t.p0 = pd.DataFrame(dispatch, index=n.snapshots)

    for port in range(1, 4):
        efficiency = "efficiency" if port == 1 else f"efficiency{port}"

        if efficiency in n.links.columns:
            n.links_t[f"p{port}"] = -n.links_t.p0.mul(n.links[efficiency], axis=1)


def test_heat_production_consumption_and_storage():
    n = make_network()

    for bus, carrier in [
        ("gas", "gas"),
        ("electricity", "AC"),
        ("heat", "urban central heat"),
        ("tank", "urban central water tanks"),
        ("atmosphere", "co2 atmosphere"),
        ("co2", "co2"),
    ]:
        n.add("Bus", bus, carrier=carrier)

    n.add(
        "Link",
        "boiler",
        bus0="gas",
        bus1="heat",
        carrier="gas boiler",
        efficiency=0.9,
        p_nom=10,
    )
    n.add(
        "Link",
        "chp",
        bus0="gas",
        bus1="electricity",
        bus2="heat",
        carrier="CHP",
        efficiency=0.4,
        efficiency2=0.5,
        p_nom=10,
    )
    n.add(
        "Link",
        "dac",
        bus0="atmosphere",
        bus1="co2",
        bus2="electricity",
        bus3="heat",
        carrier="DAC",
        efficiency=1,
        efficiency2=-0.2,
        efficiency3=-0.5,
        p_nom=10,
    )
    n.add(
        "Link",
        "charger",
        bus0="heat",
        bus1="tank",
        carrier="water tank charger",
        efficiency=0.9,
        p_nom=10,
    )
    n.add(
        "Link",
        "discharger",
        bus0="tank",
        bus1="heat",
        carrier="water tank discharger",
        efficiency=0.9,
        p_nom=10,
    )

    n.add("Load", "heat demand", bus="heat", p_set=10)

    set_link_dispatch(
        n,
        {
            "boiler": [10, 10],
            "chp": [4, 4],
            "dac": [2, 2],
            "charger": [0.9, 0.9],
            "discharger": [1, 1],
        },
    )

    n.loads_t.p = pd.DataFrame({"heat demand": [10.0, 10.0]}, index=n.snapshots)

    table = stats.build_statistics(n).set_index("carrier")

    assert table.loc["DAC", "category"] == "consumption"
    assert table.loc["DAC", "heat_output_mwh"] == pytest.approx(-24)
    assert table.loc["CHP", "heat_capacity_mw"] == pytest.approx(5)
    assert table.loc["gas boiler", "heat_capacity_mw"] == pytest.approx(9)

    production = table.loc[table.category == "production"]
    assert production.heat_output_mwh.sum() == pytest.approx(264)

    for carrier in ["water tank charger", "water tank discharger"]:
        assert table.loc[carrier, "category"] == "transfer"

    balance = (
        stats.heat_demand_statistics(n, stats.snapshot_weights(n))
        .set_index("sector")
        .loc["total"]
    )

    assert balance.heat_demand_mwh == pytest.approx(240)
    assert balance.heat_production_mwh == pytest.approx(264)
    assert balance.heat_consumption_mwh == pytest.approx(24)
    assert balance.transfer_net_mwh == pytest.approx(0)
    assert balance.balance_residual_mwh == pytest.approx(0)


def test_bidirectional_heat_transfer():
    n = make_network()

    n.add("Bus", "a", carrier="urban central heat")
    n.add("Bus", "b", carrier="services urban decentral heat")

    n.add(
        "Link",
        "transfer",
        bus0="a",
        bus1="b",
        carrier="heat transfer",
        efficiency=1,
        p_nom=10,
        p_min_pu=-1,
    )

    set_link_dispatch(n, {"transfer": [2, -3]})

    table = stats.build_statistics(n).iloc[0]

    assert table.category == "transfer"
    assert table.heat_output_mwh == pytest.approx(60)
    assert table.input_mwh == pytest.approx(60)
    assert table.efficiency == pytest.approx(1)

    flows = stats.link_flows_into_heat_buses(
        n, stats.snapshot_weights(n), n.buses.index
    )

    assert flows.production.sum() == pytest.approx(0)
    assert flows.consumption.sum() == pytest.approx(0)
    assert flows.transfer.sum() == pytest.approx(0)


def test_electricity_only_network():
    n = make_network()
    n.add("Bus", "electricity", carrier="AC")

    assert stats.build_statistics(n).empty
    assert stats.heat_demand_statistics(n, stats.snapshot_weights(n)).empty
