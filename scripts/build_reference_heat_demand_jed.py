# -*- coding: utf-8 -*-
# SPDX-FileCopyrightText: PyPSA-Earth and PyPSA-Eur Authors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""
Build the residential heat demand reference per prefecture of Japan from the
Japan Energy Database (JED).

The JED gives residential final energy by fuel per prefecture and the shares of
final energy used for space heating and water heating per region. For every
prefecture:

    final energy for heat = sum over fuels (final energy x end-use share)
    useful heat           = sum over fuels (final energy x end-use share
                                            x conversion efficiency)

The prefecture total rows of the JED are used directly: summing municipalities
double counts the wards of designated cities.
"""

import argparse
import json
import logging
import zipfile
from pathlib import Path

import pandas as pd
import yaml

logger = logging.getLogger(__name__)

TJ_TO_MWH = 1e6 / 3600

COLUMNS = [
    "prefecture",
    "space_heating_final_mwh",
    "water_heating_final_mwh",
    "heat_final_mwh",
    "heat_useful_mwh",
    "reference_year",
]


def read_jed(archive, member):
    """Read the JED csv file from the downloaded zip archive."""
    with zipfile.ZipFile(archive) as zf, zf.open(member) as f:
        return pd.read_csv(f, encoding="cp932")


def prefecture_names(shapes):
    """Return a mapping from the 2-digit prefecture code to the prefecture name."""
    with open(shapes, encoding="utf-8") as f:
        features = json.load(f)["features"]
    return {
        int(feature["properties"]["prefecture_code"]): feature["properties"][
            "prefecture"
        ]
        for feature in features
    }


def build_reference(jed, names, settings):
    """Return residential space and water heating per prefecture in MWh."""
    code = jed["code"].astype(int)
    # prefecture totals have 6-digit codes "PP0000"
    rows = jed[(code >= 10000) & (code < 999999) & (code % 10000 == 0)].copy()
    rows["prefecture"] = (rows["code"].astype(int) // 10000).map(names)

    if rows["prefecture"].isna().any() or len(rows) != len(names):
        raise ValueError("Could not match all JED prefecture rows to prefectures.")

    efficiencies = pd.Series(settings["efficiencies"])
    final = rows[efficiencies.index] * TJ_TO_MWH
    space, water = settings["end_uses"]

    table = pd.DataFrame(
        {
            "prefecture": rows["prefecture"],
            "space_heating_final_mwh": final.sum(axis=1) * rows[space],
            "water_heating_final_mwh": final.sum(axis=1) * rows[water],
            "heat_useful_mwh": (final * efficiencies).sum(axis=1)
            * (rows[space] + rows[water]),
        }
    )
    table["heat_final_mwh"] = (
        table["space_heating_final_mwh"] + table["water_heating_final_mwh"]
    )
    table["reference_year"] = settings["jed_year"]

    return table[COLUMNS].sort_values("prefecture").reset_index(drop=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--archive", required=True)
    parser.add_argument("--shapes", required=True)
    parser.add_argument("--config", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO)

    with open(args.config, encoding="utf-8") as f:
        settings = yaml.safe_load(f)

    jed = read_jed(args.archive, settings["jed_file"])
    table = build_reference(jed, prefecture_names(args.shapes), settings)

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    table.to_csv(output, index=False)

    logger.info(
        "JED %s residential heat demand, Japan: %.1f TWh final, %.1f TWh useful",
        settings["jed_year"],
        table["heat_final_mwh"].sum() / 1e6,
        table["heat_useful_mwh"].sum() / 1e6,
    )


if __name__ == "__main__":
    main()
