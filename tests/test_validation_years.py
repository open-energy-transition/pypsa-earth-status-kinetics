# SPDX-FileCopyrightText: PyPSA-Earth and PyPSA-Eur Authors
#
# SPDX-License-Identifier: AGPL-3.0-or-later

import pandas as pd
import pytest
from helpers import get_validation_years, select_reference_year


@pytest.mark.parametrize(
    "validation, expected",
    [
        ({"year": [2023]}, (2023, 2023)),
        ({"year": [2023], "model_year": 2030}, (2030, 2030)),
        ({"model_year": 2030, "reference_year": 2023}, (2030, 2023)),
        ({"model_year": 2023, "reference_year": None}, (2023, 2023)),
    ],
)
def test_validation_years(validation, expected):
    assert get_validation_years({"network_validation": validation}) == expected


@pytest.fixture
def reference_data():
    return pd.DataFrame(
        {
            "region": ["JP", "JP", "JP", "JP", "DE", "DE"],
            "Year": [2022, 2023, 2023, 2024, 2022, 2025],
            "carrier": ["solar", "solar", "wind", "solar", "solar", "solar"],
        }
    )


def test_historical_reference(reference_data):
    selected = select_reference_year(reference_data, 2023)
    assert selected.groupby("region")["Year"].first().to_dict() == {
        "DE": 2022,
        "JP": 2023,
    }
    assert len(selected[selected.region == "JP"]) == 2


def test_future_reference(reference_data):
    selected = select_reference_year(reference_data, 2030)
    assert selected.groupby("region")["Year"].first().to_dict() == {
        "DE": 2025,
        "JP": 2024,
    }


def test_no_eligible_reference(reference_data):
    assert select_reference_year(reference_data, 2020).empty


def test_reference_statistics_years(tmp_path):
    from build_reference_statistics import process_reference_statistics

    inputs = {}
    outputs = {}

    for key, value, years in [
        ("demand_ember", "demand", [2023, 2025]),
        ("cap_irena", "p_nom", [2023, 2024]),
        ("gen_ember", "generation", [2023, 2025]),
    ]:
        df = pd.DataFrame(
            {
                "region": ["JP", "JP"],
                "Year": years,
                "Technology": ["Solar photovoltaic", "Solar photovoltaic"],
                value: [100.0, 120.0],
            }
        )
        inputs[key] = str(tmp_path / f"{key}.csv")
        df.to_csv(inputs[key], index=False)

    for key in [
        "demand",
        "installed_capacity",
        "electricity_generation",
        "reference_years",
    ]:
        outputs[key] = str(tmp_path / f"{key}.csv")

    config = {
        "network_validation": {
            "model_year": 2030,
            "countries": ["JP"],
        },
        "datasets": {
            "demand": ["ember"],
            "installed_capacity": ["irena"],
            "electricity_generation": ["ember"],
        },
    }

    process_reference_statistics(inputs, outputs, config)

    metadata = pd.read_csv(outputs["reference_years"])
    assert metadata["model_year"].eq(2030).all()
    assert metadata.set_index("dataset")["reference_year"].to_dict() == {
        "demand": 2025,
        "installed_capacity": 2024,
        "electricity_generation": 2025,
    }

    for key, column in [
        ("demand", "demand"),
        ("installed_capacity", "p_nom"),
        ("electricity_generation", "generation"),
    ]:
        assert pd.read_csv(outputs[key])[column].sum() == 120.0
