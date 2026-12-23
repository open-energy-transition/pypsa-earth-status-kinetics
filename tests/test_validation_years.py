# SPDX-FileCopyrightText: PyPSA-Earth and PyPSA-Eur Authors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Tests for model and reference year selection."""

import sys
from pathlib import Path

import pandas as pd
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from build_reference_co2_edgar import (  # noqa: E402
    select_reference_year as select_edgar_year,
)
from build_reference_generation_meti_prefecture import (  # noqa: E402
    build_reference_meti,
)
from helpers import (  # noqa: E402
    get_edgar_reference_year,
    get_validation_years,
    select_reference_year,
)


@pytest.mark.parametrize(
    "validation, expected",
    [
        ({"year": [2023]}, (2023, 2023)),
        ({"model_year": 2030}, (2030, 2030)),
        ({"model_year": 2030, "reference_year": 2023}, (2030, 2023)),
        ({"year": [2030], "reference_year": 2023}, (2030, 2023)),
        (
            {"year": [2023], "model_year": None, "reference_year": None},
            (2023, 2023),
        ),
    ],
)
def test_validation_years(validation, expected):
    assert get_validation_years({"network_validation": validation}) == expected


@pytest.mark.parametrize(
    "reference_year, legacy_year, expected",
    [
        (2023, 2022, 2023),
        (None, 2022, 2022),
        (None, 0, 2030),
        (None, None, 2030),
    ],
)
def test_edgar_configuration_priority(reference_year, legacy_year, expected):
    config = {
        "network_validation": {
            "model_year": 2030,
            "reference_year": reference_year,
        },
        "sector_emissions": {"comparison_year": legacy_year},
    }

    assert get_edgar_reference_year(config) == expected


def test_reference_year_selection_by_country(caplog):
    df = pd.DataFrame(
        {
            "region": ["JP", "JP", "JP", "DE", "DE", "FR"],
            "Year": [2022, 2023, 2023, 2021, 2024, 2025],
            "value": [1, 2, 3, 4, 5, 6],
        }
    )

    selected = select_reference_year(df, 2023, "generation (ember)")

    assert selected["value"].tolist() == [2, 3, 4]
    assert "generation (ember)" in caplog.text
    assert "DE" in caplog.text


def test_no_eligible_reference_observations():
    df = pd.DataFrame({"region": ["JP"], "Year": [2025]})

    assert select_reference_year(df, 2023).empty


@pytest.mark.parametrize(
    "requested, expected",
    [(2022, 2022), (2023, 2022), (2030, 2024)],
)
def test_edgar_reference_year(requested, expected):
    assert select_edgar_year([2020, 2022, 2024], comparison_year=requested) == expected


def test_edgar_no_eligible_year():
    with pytest.raises(ValueError, match="No EDGAR reference year"):
        select_edgar_year([2022, 2024], comparison_year=2020)


@pytest.fixture
def meti_workbook(tmp_path):
    settings = yaml.safe_load(
        (ROOT / "config/japan_prefecture_generation.yaml").read_text()
    )

    data = {"Prefecture": ["Tokyo"]}
    data.update({column: [1000.0] for column in settings["meti_columns"]})

    path = tmp_path / "meti.xlsx"

    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        for year in [2021, 2023]:
            pd.DataFrame(data).to_excel(
                writer, sheet_name=f"{year}_Annual", index=False
            )

    return path, settings


@pytest.mark.parametrize(
    "requested, expected",
    [(None, 2023), (2021, 2021), (2022, 2021), (2025, 2023)],
)
def test_meti_reference_year(meti_workbook, requested, expected):
    path, settings = meti_workbook
    result = build_reference_meti(path, settings, requested)

    assert result.reference_year.unique().tolist() == [expected]


def test_meti_no_eligible_year(meti_workbook, caplog):
    path, settings = meti_workbook

    result = build_reference_meti(path, settings, 2020)

    assert result.reference_year.unique().tolist() == [2021]
    assert "METI: requested reference year 2020, using 2021" in caplog.text
