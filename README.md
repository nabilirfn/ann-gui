# ☀️ Solar PV Database: Measured vs SEDA vs DBPG

A Streamlit app that stores on-site solar measurements and compares three power values for every record:

1. **Measured power** on site
2. **SEDA** estimate
3. **DBPG model** estimate (bifacial)

**Measured parameters stored:** GTI / Solar Irradiance, PV Temperature, Ambient Temperature,
Voc, Vmp, Imp, Isc and Power.

## Models

### SEDA

```
P_max    = P_STC × f_mm × f_degrad × f_temp_p × f_g × f_clean × f_unshade
f_degrad = f_LID × f_age
f_g      = G / 1000
f_temp_p = 1 + γ_P/100 × (T_pv − 25)
```

### DBPG model (total bifacial power)

The model follows the sequential order of the DBPG formula file:

```
1. T_cell     = measured PV temperature, or  T_amb + (NOCT − 20) / 800 × GTI
2. f_temp     = 1 + γ_P/100 × (T_cell − 25)
3. P_est(MF)  = P_n(BF, front) × (GTI / 1000) × f_temp × f_derate
4. G_rear     = GTI × α × VF
   DBPG_est   = φ_Pmax × (G_rear / 1000) × f_temp × f_derate
5. P_est(BF)  = P_est(MF) + P_n(BF, front) × DBPG_est

f_derate = 1 by default (journal baseline, no SEDA losses)
         = f_mm × f_LID × f_age × f_clean × f_unshade   (only if you tick the option in the sidebar)
```

| Symbol | Meaning | Source in the app |
|---|---|---|
| P_STC | Module rated power at STC (W), used by SEDA | Sidebar (SEDA) |
| f_mm, f_LID, f_age, f_clean, f_unshade | SEDA loss factors | Sidebar (SEDA) |
| f_degrad | f_LID × f_age (SEDA) | Derived |
| f_g | G / 1000 (SEDA) | Derived from measured irradiance |
| f_temp_p | Temperature factor of SEDA | Derived from measured PV temperature and γ_P |
| γ_P | Power temperature coefficient (%/°C, negative) | Sidebar (Module) |
| P_n,front | Nominal front power of the bifacial module (W) | Sidebar (DBPG) |
| NOCT | Nominal operating cell temperature (°C) | Sidebar (DBPG) |
| T_cell | Cell temperature: measured, or from the NOCT model | Data (`pv_temp`) or derived |
| f_temp | Temperature correction factor of the DBPG model | Derived |
| f_derate | Optional SEDA derating factor, f_mm × f_LID × f_age × f_clean × f_unshade. Equal to 1 unless the tick box is on | Sidebar (tick box) |
| P_MF | Front-side monofacial power | Derived |
| G_rear | Irradiance reaching the rear side (W/m²) | Derived |
| φ_Pmax | Bifaciality factor of Pmax | Sidebar (DBPG) |
| α | Ground albedo | Sidebar (DBPG) |
| VF | Rear-side view factor | Sidebar (DBPG) |
| DBPG_est | Estimated dynamic bifacial power gain, as a fraction of P_n,front | Derived |
| P_BF | Total bifacial power | Derived |
| GTI | Irradiance on the module plane (W/m²) | The `irradiance` column |

**Sidebar options of the DBPG model**

- **Cell temperature T_cell:** *Measured PV temperature* uses the `pv_temp` column (default). Records where it is empty or 0 use the
  NOCT model instead, and the app tells you how many. *NOCT model from T_amb and GTI* uses the model for every record.
- **Also apply the SEDA derating factor f_derate to the DBPG model:** unticked by default, so the DBPG model is the international journal
  baseline and the SEDA model keeps the Malaysian SEDA factors. Tick it to multiply the DBPG model by f_derate as well.
  This option never changes the SEDA power.

The comparison tab has a **Step-by-step** panel that shows every step above, with its value, for one chosen record.

## Module used (datasheet: LR8-66HGD-605M)

| Parameter | Value | Where it is used |
|---|---|---|
| P_STC / P_n,front | 605 W | SEDA and DBPG model |
| Temperature coefficient of Pmax (γ_P) | −0.280 %/°C | SEDA and DBPG model |
| NOCT | 45 °C (±2 °C) | DBPG model (cell temperature from T_amb) |
| Bifaciality | 80 ± 5 % | φ_Pmax = 0.80 in the DBPG model |
| Ground albedo α, rear-side view factor VF | 0.25 and 0.75 (from the DBPG formula file) | DBPG model |
| Rear side power gain (datasheet, referenced to the 610 W front) | 5, 10, 15, 20, 25 % | Reference to compare with the DBPG_est shown in the Data tab |

These are the sidebar defaults. The datasheet does not give f_mm, f_LID, f_age, f_clean, f_unshade or
so those stay as placeholders to replace with your own site values. α and VF are the values given in the DBPG formula file.

Quick check of the monofacial part against the datasheet: at NOCT conditions (800 W/m², 20 °C ambient),
the model gives 605 × 0.8 × [1 − 0.0028 × (45 − 25)] = 456.9 W, close to the 460.5 W listed for the 605 W module.

### Assumptions to check

- **DBPG model:** follows the DBPG formula file. α = 0.25 and VF = 0.75 are the values from that file. Replace them if your
  site or installation changes.
- **Constant α and VF:** they are single values from the sidebar and apply to every record. If you measure albedo or
  the view factor for each time step, the model in `add_estimates()` can be changed to read them from columns.
- **f_derate:** the SEDA model always uses the loss factors from the SEDA section of the sidebar. The DBPG model uses them only when the tick box is on.
  With the tick box off, the DBPG model gives 1 / f_derate times the value it gives with the box on.
- **SEDA temperature factor:** `f_temp_p` is not defined in the formula supplied, so the app uses
  `1 + γ_P × (T_pv − 25)`.
- The loss factors (f_mm, f_LID, f_age, f_clean, f_unshade) in the sidebar are placeholders. Replace them with your own site values.

## What the app shows

- **Data**: every record with the measured power, SEDA power, DBPG model power and the deviation of each (W and %). Choose **One date** (and optionally one time for a single record), **Date range** or **All data**.
- **Add Data**: enter one reading.
- **Upload CSV**: bulk import (template provided; see `sample_data.csv`).
- **Measured vs SEDA vs DBPG**:
  - summary table (Mean Bias Error, Mean Absolute Error, RMSE, mean deviation %, mean absolute deviation %, R² against the 1:1 line, measured/estimate ratio) with the model that has the lowest RMSE highlighted
  - measured, SEDA and DBPG model power over time
  - measured vs estimated scatter with a 1:1 line
  - deviation against irradiance and against PV temperature
  - distribution of deviation
  - the DBPG model split into its monofacial part and its bifacial gain part

Changing a sidebar parameter updates every estimate and graph straight away, because the
estimates are derived when the page loads and are not stored in the database.

## CSV format

```
timestamp,irradiance,pv_temp,ambient_temp,voc,vmp,imp,isc,power
2026-12-01 12:00:00,950,60.2,34.1,20.4,16.2,6.6,7.2,106.92
```

`power` is optional (if missing it is set to Vmp × Imp). Older files that still have a `dbpg_est` column can be uploaded
and the column is ignored. The values in `sample_data.csv` are for demonstration only (a 605 W module on a clear day).

## Time zone

All times in the app are **Malaysia time (UTC+8)**, even though Streamlit Cloud runs on UTC.

- The **Add Data** tab pre-fills the date and time with the current Malaysia time only once, when you open it.
  After that they stay exactly as you set them (they never jump back to the current time), also after saving a record.
  The **Use current Malaysia time** button puts the current time back if you want it.
- Whatever time you pick is saved and shown as Malaysia time, with no shifting. The time columns and chart axes are labelled "Malaysia, UTC+8".
- In an uploaded CSV, plain timestamps such as `2026-12-01 13:00:00` are read as Malaysia time. A timestamp that
  carries a time zone (for example `2026-12-01T05:00:00Z`) is converted to Malaysia time.
- Excel file names use Malaysia time.

## Excel report

The **Data** tab and the **Measured vs SEDA vs DBPG** tab each have a **Download Excel report (.xlsx)** button.
It is meant for use after the measurements are saved and the estimates are shown. The file contains:

| Sheet | Content |
|---|---|
| Data | Every record in the selected date range: measurements, SEDA power, DBPG model power and the deviation of each (W and %) |
| Summary | Mean Bias Error, Mean Absolute Error, RMSE, deviation (%), R² and measured/estimate ratio for SEDA and the DBPG model, with the lowest RMSE named |
| Parameters | The sidebar values used for the estimates (module datasheet values, site factors and DBPG settings) |
| Chart | Line chart of measured, SEDA and DBPG model power over time |

The Data tab button follows the filter you choose (one date, one record, a date range or all data). The button in the comparison tab exports all records.

## Keep your data permanently (PostgreSQL / Supabase)

Streamlit Community Cloud erases files saved by the app whenever the app restarts, sleeps or is
redeployed. Without a database outside the app, the local `solar_data.db` file is lost each time.

The app switches to permanent storage as soon as it finds a `DATABASE_URL` in the Streamlit secrets.
The sidebar then shows **"Database: permanent (PostgreSQL)"**. Without it, the sidebar shows a
warning that the database is temporary.

### Setup with Supabase (free plan)

1. Create an account and a new project at https://supabase.com. Write down the database password.
2. In the project, open **Connect** (or Project Settings, then Database) and copy the **connection pooler**
   string for PostgreSQL (Session pooler or Transaction pooler). Use the pooler string, not the direct
   connection: Streamlit Cloud cannot reach the direct connection because it only uses IPv4.
3. Put your password into the string. If the password has special characters such as `@`, `:` or `/`,
   replace them with their URL-encoded form (`@` becomes `%40`, `:` becomes `%3A`, `/` becomes `%2F`),
   or reset the password to letters and numbers only.
4. In Streamlit, open your app, then **Manage app**, then **Settings**, then **Secrets**, and paste:

   ```toml
   DATABASE_URL = "postgresql://postgres.xxxxxxxx:YOUR_PASSWORD@aws-0-xx-xxxx-x.pooler.supabase.com:5432/postgres"
   ```

5. Save, then reboot the app. The app connects with `sslmode=prefer` (set in `get_engine()` in `app.py`). The table is created automatically on the first run.
6. Upload your CSV once through the **Upload CSV** tab. From then on the data stays, even after restarts and redeploys.

Notes:

- `requirements.txt` already includes `sqlalchemy` and `psycopg2-binary`. Commit the updated file with `app.py`.
- Never put the database password in `app.py` or in GitHub. Keep it only in the Streamlit secrets.
- Free Supabase projects can be paused after about a week without activity. Open the Supabase dashboard
  and restore the project if that happens. The data is kept while paused.
- To run locally with the same database, create `.streamlit/secrets.toml` with the same `DATABASE_URL` line.
  This file is already listed in `.gitignore`.
- Keep downloading a CSV backup from the **Data** tab from time to time.

## Run locally

```bash
pip install -r requirements.txt
streamlit run app.py
```

## Deploy to Streamlit Community Cloud

1. Push all files to a GitHub repository.
2. Go to https://share.streamlit.io and sign in with GitHub.
3. Click **Create app**, choose the repository, branch `main` and main file `app.py`.
4. Click **Deploy**.

> **Note:** without the permanent database above, data is lost on every restart or redeploy.

## Project files

```
app.py            Streamlit application
requirements.txt  Python dependencies (includes the database drivers)
sample_data.csv   Example data for upload
README.md         This file
.gitignore        Keeps the local database out of GitHub
```
