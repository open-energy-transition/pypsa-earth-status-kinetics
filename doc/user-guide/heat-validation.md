<!--
SPDX-FileCopyrightText: PyPSA-Earth and PyPSA-Eur Authors

SPDX-License-Identifier: CC-BY-4.0
-->

# Heating sector statistics

PyPSA-Earth-Status calculates annual heating sector statistics from solved sector-coupled PyPSA networks: installed heat capacity, annual heat production, energy input and average efficiency for each heating technology, and an annual heat balance per heat sector, including unmet heat demand. The statistics do not depend on the country of the network.

## Run the workflow

The heating statistics are a dependency of the `validate_all` target:

```bash
snakemake -j 1 validate_all
```

For the heating statistics only:

```bash
snakemake -j 1 validate_heat
```

The workflow uses the network configured in `network_validation.network_path`. Electricity-only networks produce empty tables and a figure stating that no heating components are available.

## Method

- **Heating technologies.** All link ports connected to heat or thermal storage buses are considered. Heat injections and withdrawals are calculated separately using signed dispatch at each port. Generators on heat buses (solar thermal) are included; load shedding is excluded.
- **Annual energy.** All annual values are weighted with the snapshot weightings, so hourly and multi-hour (e.g. 168h) networks are handled the same way.
- **Heat capacity.** `p_nom_opt` of a link is its nominal input capacity at `bus0`. The heat capacity is `p_nom_opt × efficiency` of the heat output port (`efficiency` for `bus1`, `efficiency2` for `bus2`, ...). For solar thermal generators, `p_nom_opt` is already the heat capacity.
- **Heat pump convention.** For links with a time-dependent efficiency, such as the COP of heat pumps, the efficiency is averaged over the year, weighted by the snapshot weightings, before calculating the heat capacity. The resulting heat capacity is therefore an annual average and not the capacity at the coldest hour.
- **Heat production and internal heat transfers.** Links with both nominal thermal inputs and outputs are classified as internal transfers, including thermal storage chargers and dischargers. Other links are classified according to their thermal injections and withdrawals. Technologies consuming heat, such as DAC, are reported with `category = consumption` rather than negative heat production.
- **Unmet heat demand.** Dispatch of load shedding generators on heat buses, multiplied by the generator `sign` attribute, is reported as unmet heat demand, in MWh and as a share of the heat demand of the sector.
- **Heat balance.** For each heat sector, `balance_residual_mwh = heat_production_mwh + transfer_net_mwh + unmet_heat_mwh - heat_consumption_mwh - heat_demand_mwh`. A residual close to zero confirms energy balance closure but does not independently establish correct flow classification.

## Output files

Files are written under `results/<validation_name>/`.

| Output | Description |
| --- | --- |
| `tables/heat_statistics_by_carrier.csv` | Input capacity (MW), heat capacity (MW), annual heat output (MWh), energy input (MWh) and average efficiency by heating carrier, with `category` `production`, `transfer` or `consumption`. |
| `tables/heat_demand_by_sector.csv` | Annual heat demand, heat production, net internal heat transfers, technology heat consumption, unmet heat demand (MWh and %) and balance residual by heat sector, with a `total` row. |
| `figures/heat_statistics_by_carrier.png` | Installed heat capacity (GWth) and annual heat production by technology, excluding internal heat transfers. |

## Interpreting the results

- `efficiency` is the annual average `heat_output_mwh / input_mwh`; for heat pumps it is the annual average COP.
- `transfer_net_mwh` is the heat delivered to a heat sector by internal heat transfers minus the heat taken from it. With water tanks only, it is slightly negative because of storage losses.
- The heat demand is the useful heat demand of the model. Heat production is the heat delivered by the heating technologies to the heat buses.

## Solar thermal validation (Japan)

For Japanese networks, the installed capacity and annual heat production of solar thermal are compared with the [IEA SHC Solar Heat Worldwide 2025](https://www.iea-shc.org/solar-heat-worldwide) report. The comparison runs automatically and is included in `validate_all` when `"JP"` is in `network_validation.countries`. It is independent of the Japan Energy Database.

```bash
snakemake -j 1 validate_solar_thermal
```

```yaml
solar_thermal_validation:
  enable: true
  reference: "data/japan/heat/solar_heat_worldwide_2025_japan.csv"
```

- **Reference.** Glazed and unglazed water collectors in operation in Japan by the end of 2023: 1,757 MWth and 1,452 GWh/a (Solar Heat Worldwide 2025, Table 12). Air collectors are not included, because the solar thermal generators of the model supply space heating and hot water.
- **Model.** The sum of all heat production carriers whose name contains `solar thermal` in `tables/heat_statistics_by_carrier.csv`.
- A warning is logged when the model year differs from the reference year.

| Output | Description |
| --- | --- |
| `tables/solar_thermal_comparison.csv` | Installed capacity (MWth) and annual heat production (GWh) of the model and the reference, with absolute and relative differences. |
| `figures/solar_thermal_comparison.png` | Model vs reference for installed capacity (GWth) and annual heat production (TWh). |

## Japan Energy Database (JED)

The Japan Energy Database is available as an external reference dataset for
Japanese heating sector validation.

- Source: https://doi.org/10.5281/zenodo.17746690
- Licence: [CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/)
- Dataset version: pinned to Zenodo record 17746690.

The dataset is downloaded at runtime and is not distributed with this
repository. Its integrity is verified against the published MD5 checksum.
The downloaded archive is stored in the Git-ignored `resources/jed/` directory.

Users must comply with the dataset licence, including attribution and
non-commercial use restrictions.

To retrieve the dataset:

```bash
snakemake -j 1 retrieve_jed
```

### Residential heat demand per prefecture

For Japanese networks, the residential heat demand of the model is compared per prefecture with the JED. The comparison is disabled by default. When explicitly enabled for permitted non-commercial use, it is included in `validate_all` together with the prefecture generation validation, whose bus map it uses to assign every heat bus to the prefecture of its location.

```bash
snakemake -j 1 validate_heat_demand_prefecture
```

```yaml
heat_demand_validation:
  enable: true
  settings: "config/japan_heat_demand.yaml"
```

- **Reference year.** The latest JED year is 2019. A warning is logged when the model year differs.
- **Prefecture totals.** The 47 prefecture rows of the JED are used directly; summing municipalities would double count the wards of designated cities.
- **Same end uses.** Only space heating (`res_heat`) and water heating (`res_boiler`) are compared, the end uses covered by the model heat demand. Space cooling and other uses are excluded.
- **Final energy to useful heat.** For every prefecture, `useful heat = Σ fuel (final energy × (res_heat + res_boiler) × efficiency)`. The conversion efficiencies per fuel are simplified assumptions set in `config/japan_heat_demand.yaml`. Electricity uses 1.0, because heat pumps are not separated from resistive heating in the JED.
- **Model groups.** Model heat loads are grouped by carrier into `residential` (residential rural and urban decentral heat), `services` and `urban_central`. Only `residential` is compared with the JED; `services` and `urban_central` are reported separately, because urban central heat serves residential and services together and cannot be split.

| Output | Description |
| --- | --- |
| `tables/heat_demand_reference_jed.csv` | JED final energy for space and water heating and useful heat per prefecture (MWh). |
| `tables/heat_demand_prefecture_comparison.csv` | Model residential heat demand vs JED useful heat per prefecture, with differences, model services and urban central heat demand, and a `total` row. |
| `figures/heat_demand_prefecture_comparison.png` | JED useful heat, model residential and model urban central heat demand per prefecture (TWh). |
