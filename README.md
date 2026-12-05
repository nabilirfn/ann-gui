# ☀️ Solar PV Database & SEDA Comparison

A Streamlit app that stores on-site solar measurements and shows how far the
measured power is from the power expected by the SEDA model.

**Measured parameters stored:** Solar Irradiance, PV Temperature, Ambient Temperature,
Voc, Vmp, Imp, Isc and Power.

## SEDA model used

```
P_max    = P_STC × f_mm × f_degrad × f_temp_p × f_g × f_clean × f_unshade
f_degrad = f_LID × f_age
f_g      = G / 1000
f_temp_p = 1 + γ_P/100 × (T_pv − 25)
```

| Symbol | Meaning | Source in the app |
|---|---|---|
| P_STC | Module rated power at STC (W) | Sidebar input |
| f_mm | Module mismatch factor | Sidebar input |
| f_LID | Light-induced degradation factor | Sidebar input |
| f_age | Ageing factor | Sidebar input |
| f_degrad | f_LID × f_age | Derived |
| f_temp_p | Temperature factor for power | Derived from PV temperature and γ_P |
| γ_P | Power temperature coefficient (%/°C, negative) | Sidebar input (see module datasheet) |
| f_g | Irradiance factor, G / 1000 | Derived from the measured irradiance |
| f_clean | Soiling / cleanliness factor | Sidebar input |
| f_unshade | Shading factor | Sidebar input |
| G | Solar irradiance (W/m²) | Measured on site |
| T_pv | PV module temperature (°C) | Measured on site |

> The formula you supplied does not define `f_temp_p`. The app uses the standard form
> `1 + γ_P × (T_pv − 25)`. If your SEDA reference uses a different definition, edit
> `add_seda_columns()` in `app.py`.
>
> The default factor values in the sidebar are placeholders. Replace them with the
> values for your own module, site and SEDA reference.

## What the app shows

- **Data**: all records with SEDA power, deviation (W) and deviation (%) beside the measured power.
- **Add Data**: enter one reading (measured power can be taken from Vmp × Imp).
- **Upload CSV**: bulk import (template provided; see `sample_data.csv`).
- **Measured vs SEDA**:
  - Agreement indicators: Mean Bias Error, Mean Absolute Error, RMSE, mean deviation (%), R² against the 1:1 line, and measured/SEDA ratio
  - Measured and SEDA power over time
  - Measured vs SEDA scatter with 1:1 line
  - Deviation against irradiance and PV temperature
  - Distribution of deviation
  - SEDA factors per record

Changing a sidebar parameter updates every SEDA column and graph straight away, because
SEDA values are derived when the page loads and are not stored in the database.

## CSV format

```
timestamp,irradiance,pv_temp,ambient_temp,voc,vmp,imp,isc,power
2026-12-01 12:00:00,950,60.2,34.1,20.4,16.2,6.6,7.2,106.92
```

`power` is optional. If missing, it is set to Vmp × Imp.

## Run locally

```bash
pip install -r requirements.txt
streamlit run app.py
```

## Deploy to Streamlit Community Cloud

1. Push all files to a GitHub repository.
2. Go to https://share.streamlit.io and sign in with GitHub.
3. Click **New app**, choose the repository, branch `main` and main file `app.py`.
4. Click **Deploy**.

> **Note:** the SQLite file on Streamlit Community Cloud is not permanent. Data is lost when the
> app restarts or is redeployed. Use the CSV download buttons as a backup, or connect an
> external database (for example Supabase or PostgreSQL) for permanent storage.

## Project files

```
app.py            Streamlit application
requirements.txt  Python dependencies
sample_data.csv   Example data for upload
README.md         This file
.gitignore        Keeps the local database out of GitHub
```
