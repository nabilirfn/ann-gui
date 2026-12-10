"""Solar PV Database - three-way comparison.

Compares, for every on-site record:
  1. Measured power on site
  2. SEDA estimate
  3. DBPG model estimate (bifacial)

SEDA:
    P_max    = P_STC x f_mm x f_degrad x f_temp_p x f_g x f_clean x f_unshade
    f_degrad = f_LID x f_age
    f_g      = G / 1000
    f_temp_p = 1 + gamma_P/100 x (T_pv - 25)

DBPG model:
    P_est^(BF,DBPG model) = P_est^(MF)(GTI, T_amb) + P_n^(BF,front) x DBPG_est^(DBPG model)
    P_est^(MF)            = P_n^(BF,front) x (GTI / 1000) x [1 + gamma_P/100 x (T_cell - 25)]
    T_cell                = T_amb + (NOCT - 20) / 800 x GTI
"""
from datetime import datetime
from zoneinfo import ZoneInfo
from io import BytesIO

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
from openpyxl.chart import LineChart, Reference
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from sqlalchemy import create_engine, inspect, text

DB_PATH = "solar_data.db"

# All times in this app are Malaysia time (UTC+8). The Streamlit server itself runs on UTC.
MY_TZ = ZoneInfo("Asia/Kuala_Lumpur")


def now_my() -> datetime:
    """Current Malaysia time as a plain (timezone-free) datetime."""
    return datetime.now(MY_TZ).replace(tzinfo=None)



NUM_COLS = ["irradiance", "pv_temp", "ambient_temp", "voc", "vmp", "imp", "isc", "power", "dbpg_est"]

LABELS = {
    "id": "ID",
    "timestamp": "Time (Malaysia, UTC+8)",
    "irradiance": "GTI / Irradiance (W/m²)",
    "pv_temp": "PV Temperature (°C)",
    "ambient_temp": "Ambient Temperature (°C)",
    "voc": "Voc (V)",
    "vmp": "Vmp (V)",
    "imp": "Imp (A)",
    "isc": "Isc (A)",
    "power": "Measured Power (W)",
    "dbpg_est": "DBPG_est (fraction)",
    "p_seda": "SEDA Power (W)",
    "dev_seda": "SEDA Deviation (W)",
    "dev_seda_pct": "SEDA Deviation (%)",
    "t_cell_est": "T_cell estimate (°C)",
    "p_mf": "P_MF estimate (W)",
    "dbpg_used": "DBPG used (fraction)",
    "p_gain": "DBPG gain term (W)",
    "p_dbpg": "DBPG Model Power (W)",
    "dev_dbpg": "DBPG Deviation (W)",
    "dev_dbpg_pct": "DBPG Deviation (%)",
    "f_g": "f_g",
    "f_degrad": "f_degrad",
    "f_temp_p": "f_temp_p",
    "deviation": "Deviation (W)",
    "deviation_pct": "Deviation (%)",
    "estimate": "Estimated Power (W)",
}
COLORS = {"Measured": "#636EFA", "SEDA": "#EF553B", "DBPG model": "#00A67E"}


# ---------------------------------------------------------------- Database
# Permanent storage: add DATABASE_URL (PostgreSQL, e.g. Supabase) to the Streamlit secrets.
# Without it the app falls back to a local SQLite file, which Streamlit Cloud erases on restart.
def _normalise_url(url: str) -> str:
    url = url.strip()
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg2://" + url[len("postgresql://"):]
    return url


@st.cache_resource
def get_engine():
    """Returns (engine, is_permanent)."""
    try:
        url = st.secrets["DATABASE_URL"]
    except Exception:
        url = None
    if url:
        return create_engine(_normalise_url(url), pool_pre_ping=True,
                             connect_args={"sslmode": "prefer"}), True
    return create_engine(f"sqlite:///{DB_PATH}"), False


def init_db():
    engine, _ = get_engine()
    pk = "BIGSERIAL PRIMARY KEY" if engine.dialect.name == "postgresql" else "INTEGER PRIMARY KEY AUTOINCREMENT"
    with engine.begin() as conn:
        conn.execute(text(
            f"""
            CREATE TABLE IF NOT EXISTS solar_data (
                id {pk},
                "timestamp" TEXT NOT NULL,
                irradiance FLOAT,
                pv_temp FLOAT,
                ambient_temp FLOAT,
                voc FLOAT,
                vmp FLOAT,
                imp FLOAT,
                isc FLOAT,
                power FLOAT,
                dbpg_est FLOAT
            )
            """
        ))
    # Older databases do not have the dbpg_est column yet
    existing = [c["name"] for c in inspect(engine).get_columns("solar_data")]
    if "dbpg_est" not in existing:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE solar_data ADD COLUMN dbpg_est FLOAT"))


def insert_many(df: pd.DataFrame):
    engine, _ = get_engine()
    df = df.copy()
    for c in NUM_COLS:
        if c not in df.columns:
            df[c] = np.nan
    ts = pd.to_datetime(df["timestamp"])
    if getattr(ts.dt, "tz", None) is not None:  # e.g. "2026-12-01T05:00:00Z" (UTC) becomes 13:00 Malaysia time
        ts = ts.dt.tz_convert(MY_TZ).dt.tz_localize(None)
    df["timestamp"] = ts.dt.strftime("%Y-%m-%d %H:%M:%S")
    df[["timestamp"] + NUM_COLS].to_sql("solar_data", engine, if_exists="append", index=False)


def load_data() -> pd.DataFrame:
    engine, _ = get_engine()
    with engine.connect() as conn:
        df = pd.read_sql(text('SELECT * FROM solar_data ORDER BY "timestamp"'), conn)
    df["timestamp"] = pd.to_datetime(df["timestamp"])
    return df


def delete_rows(ids):
    engine, _ = get_engine()
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM solar_data WHERE id = :id"), [{"id": int(i)} for i in ids])


# ---------------------------------------------------------------- Models
def add_estimates(df: pd.DataFrame, p: dict) -> pd.DataFrame:
    """Append the SEDA estimate and the DBPG model estimate, with their deviations from the site."""
    out = df.copy()
    g = out["irradiance"]

    # ----- SEDA
    out["f_g"] = g / 1000.0
    out["f_degrad"] = p["f_lid"] * p["f_age"]
    out["f_temp_p"] = 1.0 + (p["gamma"] / 100.0) * (out["pv_temp"] - 25.0)
    out["p_seda"] = (
        p["p_stc"] * p["f_mm"] * out["f_degrad"] * out["f_temp_p"]
        * out["f_g"] * p["f_clean"] * p["f_unshade"]
    )

    # ----- DBPG model: monofacial estimate from GTI and ambient temperature ...
    out["t_cell_est"] = out["ambient_temp"] + (p["noct"] - 20.0) / 800.0 * g
    f_temp_mf = 1.0 + (p["gamma"] / 100.0) * (out["t_cell_est"] - 25.0)
    out["p_mf"] = (p["p_n_front"] * out["f_g"] * f_temp_mf).clip(lower=0)

    # ... plus the bifacial gain term
    if p["dbpg_mode"] == "column":
        out["dbpg_used"] = out["dbpg_est"].fillna(0.0)
    elif p["dbpg_mode"] == "constant":
        out["dbpg_used"] = p["dbpg_const"]
    else:  # linear in GTI
        out["dbpg_used"] = p["dbpg_a"] + p["dbpg_b"] * g
    out["p_gain"] = p["p_n_front"] * out["dbpg_used"]
    out["p_dbpg"] = out["p_mf"] + out["p_gain"]

    # ----- Deviation of each estimate from the measured power
    for key, col in (("seda", "p_seda"), ("dbpg", "p_dbpg")):
        out[f"dev_{key}"] = out["power"] - out[col]
        out[f"dev_{key}_pct"] = np.where(out[col] > 0, out[f"dev_{key}"] / out[col] * 100.0, np.nan)
    return out


def error_summary(df: pd.DataFrame, est: str, dev: str, pct: str) -> dict:
    """Agreement indicators between the measured power and one estimate."""
    d = df[df[est] > 0]
    if d.empty:
        return {}
    e = d[dev]
    ss_res = float((e ** 2).sum())
    ss_tot = float(((d["power"] - d["power"].mean()) ** 2).sum())
    return {
        "Mean Bias Error (W)": e.mean(),
        "Mean Absolute Error (W)": e.abs().mean(),
        "RMSE (W)": float(np.sqrt((e ** 2).mean())),
        "Mean Deviation (%)": d[pct].mean(),
        "Mean Absolute Deviation (%)": d[pct].abs().mean(),
        "R² vs 1:1 line": 1 - ss_res / ss_tot if ss_tot > 0 else np.nan,
        "Measured / Estimate ratio": d["power"].sum() / d[est].sum(),
    }


def long_models(df: pd.DataFrame) -> pd.DataFrame:
    """One row per record per model, for plotting both models in the same chart."""
    parts = []
    for name, est, dev, pct in (
        ("SEDA", "p_seda", "dev_seda", "dev_seda_pct"),
        ("DBPG model", "p_dbpg", "dev_dbpg", "dev_dbpg_pct"),
    ):
        part = df[["timestamp", "irradiance", "pv_temp", "ambient_temp", "power", est, dev, pct]].copy()
        part.columns = ["timestamp", "irradiance", "pv_temp", "ambient_temp", "power",
                        "estimate", "deviation", "deviation_pct"]
        part["Model"] = name
        parts.append(part)
    return pd.concat(parts, ignore_index=True)


# ---------------------------------------------------------------- Excel export
DATA_ORDER = ["id", "timestamp", "irradiance", "pv_temp", "ambient_temp", "voc", "vmp", "imp", "isc",
              "power", "p_seda", "dev_seda", "dev_seda_pct",
              "p_mf", "dbpg_used", "p_gain", "p_dbpg", "dev_dbpg", "dev_dbpg_pct"]

PARAM_INFO = [  # key, label, source
    ("gamma", "γ_P : power temperature coefficient (%/°C)", "Module datasheet"),
    ("p_stc", "P_STC (W)", "Module datasheet"),
    ("p_n_front", "P_n,front (W)", "Module datasheet"),
    ("noct", "NOCT (°C)", "Module datasheet"),
    ("f_mm", "f_mm (module mismatch)", "Site value"),
    ("f_lid", "f_LID (light-induced degradation)", "Site value"),
    ("f_age", "f_age (ageing)", "Site value"),
    ("f_clean", "f_clean (soiling / cleanliness)", "Site value"),
    ("f_unshade", "f_unshade (shading)", "Site value"),
    ("dbpg_mode", "DBPG_est source", "DBPG model setting"),
    ("dbpg_const", "DBPG_est constant (fraction)", "DBPG model setting"),
    ("dbpg_a", "DBPG_est a (fraction)", "DBPG model setting"),
    ("dbpg_b", "DBPG_est b (fraction per W/m²)", "DBPG model setting"),
]
MODE_TEXT = {"column": "Value saved with each record", "constant": "One constant value",
             "linear": "Linear in GTI: a + b × GTI"}


def build_excel(df: pd.DataFrame, params: dict) -> bytes:
    """Write the records, the estimates, the agreement indicators and the parameters used to an .xlsx file."""
    data = df[DATA_ORDER[1:]].rename(columns=LABELS)  # the database ID is left out of the workbook

    summaries = {
        "SEDA": error_summary(df, "p_seda", "dev_seda", "dev_seda_pct"),
        "DBPG model": error_summary(df, "p_dbpg", "dev_dbpg", "dev_dbpg_pct"),
    }
    if all(summaries.values()):
        summary = pd.DataFrame(summaries)
        rmse = {k: v["RMSE (W)"] for k, v in summaries.items()}
        best = min(rmse, key=rmse.get)
    else:
        summary = pd.DataFrame({"Note": ["No estimate above zero (for example, no daytime records)."]})
        best = None

    param_rows = []
    for key, label, source in PARAM_INFO:
        value = MODE_TEXT[params[key]] if key == "dbpg_mode" else params[key]
        param_rows.append({"Parameter": label, "Value": value, "Source": source})
    param_df = pd.DataFrame(param_rows)

    buf = BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl", datetime_format="yyyy-mm-dd hh:mm:ss") as xw:
        data.to_excel(xw, sheet_name="Data", index=False)
        summary.to_excel(xw, sheet_name="Summary", index_label="Indicator")
        param_df.to_excel(xw, sheet_name="Parameters", index=False)
        wb = xw.book

        header_fill = PatternFill("solid", fgColor="1F4E78")
        header_font = Font(bold=True, color="FFFFFF")
        for ws in (wb["Data"], wb["Summary"], wb["Parameters"]):
            for cell in ws[1]:
                cell.fill, cell.font = header_fill, header_font
                cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            for col in ws.columns:
                width = max(len(str(c.value)) if c.value is not None else 0 for c in col)
                ws.column_dimensions[get_column_letter(col[0].column)].width = min(max(width + 2, 12), 34)
            ws.freeze_panes = "A2"

        wsd = wb["Data"]
        wsd.row_dimensions[1].height = 45
        for row in wsd.iter_rows(min_row=2, min_col=2):
            for cell in row:
                cell.number_format = "0.00"
        for row in wb["Summary"].iter_rows(min_row=2, min_col=2):
            for cell in row:
                cell.number_format = "0.000"
        if best:
            ws = wb["Summary"]
            ws.cell(row=ws.max_row + 2, column=1, value="Lowest RMSE").font = Font(bold=True)
            ws.cell(row=ws.max_row, column=2, value=best)

        # Line chart: measured, SEDA and DBPG model power over time
        n = len(data)
        if n >= 1:
            chart = LineChart()
            chart.title = "Measured, SEDA and DBPG model power"
            chart.y_axis.title = "Power (W)"
            chart.x_axis.title = "Time (Malaysia, UTC+8)"
            chart.x_axis.number_format = "dd-mmm hh:mm"
            chart.x_axis.delete = False
            chart.y_axis.delete = False
            chart.height, chart.width = 9, 22
            for name in (LABELS["power"], LABELS["p_seda"], LABELS["p_dbpg"]):
                col = list(data.columns).index(name) + 1
                chart.add_data(Reference(wsd, min_col=col, min_row=1, max_row=n + 1), titles_from_data=True)
            chart.set_categories(Reference(wsd, min_col=1, min_row=2, max_row=n + 1))
            wb.create_sheet("Chart").add_chart(chart, "A1")
    return buf.getvalue()


EXCEL_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


# ---------------------------------------------------------------- Page
st.set_page_config(page_title="Solar PV: Measured vs SEDA vs DBPG", page_icon="☀️", layout="wide")
init_db()

st.title("☀️ Solar PV Database: Measured vs SEDA vs DBPG")
st.caption("Record on-site measurements and compare them with the SEDA estimate and the DBPG model estimate.")

# ---------- Sidebar: parameters
with st.sidebar:
    if get_engine()[1]:
        st.success("Database: permanent (PostgreSQL). Your data is kept.")
    else:
        st.warning("Database: temporary file. Data is erased when the app restarts. "
                   "See the README to set up permanent storage.")
    st.header("Model parameters")
    st.caption("Module values (P_STC, γ_P, NOCT) are set from the LR8-66HGD-605M datasheet. "
               "The loss factors f_mm, f_LID, f_age, f_clean, f_unshade and the DBPG settings are not on the datasheet: "
               "replace them with your own site values.")

    st.subheader("Module")
    gamma = st.number_input("γ_P : power temperature coefficient (%/°C)", -1.0, 0.0, -0.28, 0.01, format="%.2f")

    st.subheader("SEDA model")
    p_stc = st.number_input("P_STC (W)", min_value=1.0, value=605.0, step=5.0)
    f_mm = st.number_input("f_mm (module mismatch)", 0.5, 1.0, 0.98, 0.001, format="%.3f")
    f_lid = st.number_input("f_LID (light-induced degradation)", 0.5, 1.0, 0.98, 0.001, format="%.3f")
    f_age = st.number_input("f_age (ageing)", 0.5, 1.0, 1.0, 0.001, format="%.3f")
    f_clean = st.number_input("f_clean (soiling / cleanliness)", 0.5, 1.0, 0.97, 0.001, format="%.3f")
    f_unshade = st.number_input("f_unshade (shading)", 0.5, 1.0, 1.0, 0.001, format="%.3f")

    st.subheader("DBPG model")
    p_n_front = st.number_input("P_n,front : nominal front power of the bifacial module (W)",
                                min_value=1.0, value=605.0, step=5.0)
    noct = st.number_input("NOCT (°C), used to get cell temperature from T_amb", 30.0, 60.0, 45.0, 0.5)
    mode_label = st.radio(
        "Source of DBPG_est",
        ["Value saved with each record", "One constant value", "Linear in GTI: a + b × GTI"],
    )
    dbpg_const, dbpg_a, dbpg_b = 0.0, 0.0, 0.0
    if mode_label == "One constant value":
        dbpg_const = st.number_input("DBPG_est (fraction, e.g. 0.10). Datasheet rear gain range: 0.05 to 0.25", -0.5, 1.0, 0.10, 0.005, format="%.3f")
    elif mode_label.startswith("Linear"):
        dbpg_a = st.number_input("a (fraction)", -0.5, 1.0, 0.0, 0.005, format="%.3f")
        dbpg_b = st.number_input("b (fraction per W/m²)", -0.01, 0.01, 0.0001, 0.00001, format="%.5f")
    dbpg_mode = {"Value saved with each record": "column", "One constant value": "constant"}.get(mode_label, "linear")

    st.divider()
    with st.expander("Formulas used"):
        st.markdown("**SEDA**")
        st.latex(r"P_{max}=P_{STC}\,f_{mm}\,f_{degrad}\,f_{temp,p}\,f_g\,f_{clean}\,f_{unshade}")
        st.latex(r"f_{degrad}=f_{LID}\,f_{age}\qquad f_g=G/1000")
        st.latex(r"f_{temp,p}=1+\gamma_P\,(T_{pv}-25)")
        st.markdown("**DBPG model**")
        st.latex(r"P_{est}^{BF,DBPG}=P_{est}^{MF}(GTI,T_{amb})+P_{n}^{BF,front}\,DBPG_{est}")
        st.latex(r"P_{est}^{MF}=P_{n}^{BF,front}\,\frac{GTI}{1000}\,[1+\gamma_P\,(T_{cell}-25)]")
        st.latex(r"T_{cell}=T_{amb}+\frac{NOCT-20}{800}\,GTI")

params = {
    "gamma": gamma, "p_stc": p_stc, "f_mm": f_mm, "f_lid": f_lid, "f_age": f_age,
    "f_clean": f_clean, "f_unshade": f_unshade, "p_n_front": p_n_front, "noct": noct,
    "dbpg_mode": dbpg_mode, "dbpg_const": dbpg_const, "dbpg_a": dbpg_a, "dbpg_b": dbpg_b,
}

tab_view, tab_add, tab_upload, tab_compare = st.tabs(
    ["📋 Data", "➕ Add Data", "📤 Upload CSV", "⚖️ Measured vs SEDA vs DBPG"]
)

# ---------- Add data
with tab_add:
    st.subheader("Enter one measurement")
    # The date and time sit outside the form and are pre-filled only ONCE. They keep whatever you set and
    # never jump back to the current time (a default that changes on every rerun resets the widget).
    if "add_date" not in st.session_state:
        st.session_state["add_date"] = now_my().date()
    if "add_time" not in st.session_state:
        st.session_state["add_time"] = now_my().time().replace(second=0, microsecond=0)

    def _set_now():
        st.session_state["add_date"] = now_my().date()
        st.session_state["add_time"] = now_my().time().replace(second=0, microsecond=0)

    st.markdown("**1. Date and time of the measurement (Malaysia time, UTC+8)**")
    c1, c2, c3 = st.columns(3)
    d = c1.date_input("Date", key="add_date")
    t = c2.time_input("Time", key="add_time", step=60)
    c3.write("")
    c3.button("Use current Malaysia time", on_click=_set_now)
    st.caption(f"Malaysia time now: {now_my():%d %b %Y, %H:%M}. The date and time above stay exactly as you set them.")

    st.markdown("**2. Measurements**")
    with st.form("add_form", clear_on_submit=True):
        c1, c2, c3 = st.columns(3)
        irr = c1.number_input(LABELS["irradiance"], 0.0, 1500.0, step=1.0)
        pvt = c2.number_input(LABELS["pv_temp"], -20.0, 120.0, step=0.1)
        amb = c3.number_input(LABELS["ambient_temp"], -20.0, 70.0, step=0.1)

        c1, c2, c3, c4 = st.columns(4)
        voc = c1.number_input(LABELS["voc"], 0.0, step=0.01)
        vmp = c2.number_input(LABELS["vmp"], 0.0, step=0.01)
        imp = c3.number_input(LABELS["imp"], 0.0, step=0.01)
        isc = c4.number_input(LABELS["isc"], 0.0, step=0.01)

        auto_power = st.checkbox("Derive measured power from Vmp × Imp", value=True)
        power_manual = st.number_input("Measured power (W), used when the box above is unticked", 0.0, step=0.1)
        dbpg_in = st.number_input(
            "DBPG_est for this record (fraction, e.g. 0.08). Only used when the sidebar source is "
            "'Value saved with each record'.", -0.5, 1.0, 0.0, 0.005, format="%.3f")

        if st.form_submit_button("Save"):
            power = vmp * imp if auto_power else power_manual
            insert_many(pd.DataFrame([{
                "timestamp": datetime.combine(d, t),
                "irradiance": irr, "pv_temp": pvt, "ambient_temp": amb,
                "voc": voc, "vmp": vmp, "imp": imp, "isc": isc, "power": power,
                "dbpg_est": dbpg_in,
            }]))
            st.success(f"Saved for {d:%d %b %Y}, {t:%H:%M} ({t:%I:%M %p}). Measured power = {power:.2f} W")

# ---------- Upload CSV
with tab_upload:
    st.subheader("Upload CSV data")
    st.write(
        "Required columns: `timestamp, irradiance, pv_temp, ambient_temp, voc, vmp, imp, isc`. "
        "Optional columns: `power` (if missing, it is taken as Vmp × Imp) and `dbpg_est` "
        "(DBPG estimate as a fraction, needed only when the sidebar source is 'Value saved with each record')."
    )
    template = pd.DataFrame(columns=["timestamp"] + NUM_COLS)
    st.download_button("⬇️ Download CSV template", template.to_csv(index=False), "template_solar.csv", "text/csv")

    file = st.file_uploader("Choose a CSV file", type="csv")
    if file is not None:
        try:
            up = pd.read_csv(file)
            up.columns = [c.strip().lower() for c in up.columns]
            required = ["timestamp", "irradiance", "pv_temp", "ambient_temp", "voc", "vmp", "imp", "isc"]
            missing = [c for c in required if c not in up.columns]
            if missing:
                st.error(f"Missing columns: {', '.join(missing)}")
            else:
                if "power" not in up.columns:
                    up["power"] = up["vmp"] * up["imp"]
                st.dataframe(up.head(20), width="stretch")
                st.info(f"{len(up)} rows ready to import.")
                if st.button("Import to database"):
                    insert_many(up)
                    st.success("Import successful!")
                    st.rerun()
        except Exception as e:
            st.error(f"Could not read the file: {e}")

# ---------- Load + attach estimates
raw = load_data()
df = add_estimates(raw, params) if not raw.empty else raw

if not df.empty and dbpg_mode == "column" and df["dbpg_est"].isna().any():
    st.warning(
        f"{int(df['dbpg_est'].isna().sum())} record(s) have no DBPG_est saved. "
        "They are treated as 0 in the DBPG model. Choose another DBPG source in the sidebar, or add the values."
    )

# ---------- Data tab
with tab_view:
    st.subheader("Database records")
    if df.empty:
        st.info("No data yet. Add data from the 'Add Data' or 'Upload CSV' tab.")
    else:
        dates = sorted(df["timestamp"].dt.date.unique(), reverse=True)  # newest first
        view = st.radio("Show", ["One date", "Date range", "All data"], horizontal=True, key="view_mode")

        if view == "One date":
            c1, c2 = st.columns(2)
            day = c1.selectbox("Date", dates, key="view_day",
                               format_func=lambda x: x.strftime("%d %b %Y (%A)"))
            fdf = df[df["timestamp"].dt.date == day]
            times = ["All times"] + [ts.strftime("%H:%M") for ts in fdf["timestamp"]]
            pick = c2.selectbox("Time (Malaysia time)", times, key="view_time")
            if pick != "All times":
                fdf = fdf[fdf["timestamp"].dt.strftime("%H:%M") == pick]
        elif view == "Date range":
            min_d, max_d = dates[-1], dates[0]
            rng = st.date_input("Date range", (min_d, max_d), min_value=min_d, max_value=max_d)
            if isinstance(rng, tuple) and len(rng) == 2:
                mask = (df["timestamp"].dt.date >= rng[0]) & (df["timestamp"].dt.date <= rng[1])
                fdf = df[mask]
            else:
                fdf = df
        else:
            fdf = df

        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Records", len(fdf))
        m2.metric("Max measured power (W)", f"{fdf['power'].max():.1f}")
        m3.metric("Max SEDA power (W)", f"{fdf['p_seda'].max():.1f}")
        m4.metric("Max DBPG model power (W)", f"{fdf['p_dbpg'].max():.1f}")

        st.dataframe(fdf[DATA_ORDER].rename(columns=LABELS), width="stretch", hide_index=True)
        b1, b2 = st.columns(2)
        b1.download_button("⬇️ Download all columns (CSV)", fdf.to_csv(index=False),
                           "solar_data_three_way.csv", "text/csv", key="dl_csv")
        b2.download_button("📊 Download Excel report (.xlsx)", build_excel(fdf, params),
                           f"bifacial_pv_power_output_{now_my():%Y%m%d_%H%M}.xlsx", EXCEL_MIME,
                           key="dl_xlsx_data")

        with st.expander("🗑️ Delete records"):
            ids = st.multiselect("Select IDs to delete", fdf["id"].tolist())
            if st.button("Delete", disabled=not ids):
                delete_rows(ids)
                st.rerun()

# ---------- Comparison tab
with tab_compare:
    if df.empty:
        st.info("No data to display.")
    else:
        st.download_button("📊 Download Excel report (.xlsx)", build_excel(df, params),
                           f"bifacial_pv_power_output_{now_my():%Y%m%d_%H%M}.xlsx", EXCEL_MIME,
                           key="dl_xlsx_compare")

        # --- Summary table
        st.subheader("Which estimate is closer to the site?")
        summaries = {
            "SEDA": error_summary(df, "p_seda", "dev_seda", "dev_seda_pct"),
            "DBPG model": error_summary(df, "p_dbpg", "dev_dbpg", "dev_dbpg_pct"),
        }
        if all(summaries.values()):
            tbl = pd.DataFrame(summaries)
            st.dataframe(tbl.style.format("{:.3f}"), width="stretch")

            rmse = {k: v["RMSE (W)"] for k, v in summaries.items()}
            best = min(rmse, key=rmse.get)
            other = max(rmse, key=rmse.get)
            st.success(
                f"Lowest RMSE: **{best}** ({rmse[best]:.2f} W), compared with {rmse[other]:.2f} W for {other}."
            )

            bars = tbl.loc[["Mean Absolute Error (W)", "RMSE (W)"]].reset_index().melt(
                id_vars="index", var_name="Model", value_name="Value")
            st.plotly_chart(
                px.bar(bars, x="index", y="Value", color="Model", barmode="group",
                       color_discrete_map=COLORS, labels={"index": "", "Value": "Watts"}),
                width="stretch",
            )
        else:
            st.info("The estimates are all zero (for example, no irradiance). Add daytime records.")

        # --- Time series
        st.subheader("Measured, SEDA and DBPG model power over time")
        fig = go.Figure()
        for name, col in (("Measured", "power"), ("SEDA", "p_seda"), ("DBPG model", "p_dbpg")):
            fig.add_trace(go.Scatter(x=df["timestamp"], y=df[col], name=name, mode="lines+markers",
                                     line=dict(color=COLORS[name])))
        fig.update_layout(yaxis_title="Power (W)", xaxis_title="Time (Malaysia, UTC+8)", legend_title="Source")
        st.plotly_chart(fig, width="stretch")

        lm = long_models(df)

        c1, c2 = st.columns(2)
        with c1:
            st.subheader("Measured vs estimated power")
            sc = px.scatter(lm, x="estimate", y="power", color="Model", color_discrete_map=COLORS, labels=LABELS)
            top = float(max(lm["estimate"].max(), lm["power"].max(), 1))
            sc.add_shape(type="line", x0=0, y0=0, x1=top, y1=top, line=dict(dash="dash", color="grey"))
            st.plotly_chart(sc, width="stretch")
            st.caption("Points on the dashed line mean the estimate matches the site exactly.")
        with c2:
            st.subheader("Deviation (%) vs irradiance")
            st.plotly_chart(
                px.scatter(lm, x="irradiance", y="deviation_pct", color="Model",
                           color_discrete_map=COLORS, labels=LABELS),
                width="stretch",
            )
            st.caption("Positive = site produces more than the estimate, negative = less.")

        c1, c2 = st.columns(2)
        with c1:
            st.subheader("Deviation (W) vs PV temperature")
            st.plotly_chart(
                px.scatter(lm, x="pv_temp", y="deviation", color="Model",
                           color_discrete_map=COLORS, labels=LABELS),
                width="stretch",
            )
        with c2:
            st.subheader("Distribution of deviation (%)")
            st.plotly_chart(
                px.histogram(lm.dropna(subset=["deviation_pct"]), x="deviation_pct", color="Model",
                             barmode="overlay", opacity=0.65, nbins=20,
                             color_discrete_map=COLORS, labels=LABELS),
                width="stretch",
            )

        # --- DBPG breakdown
        st.subheader("DBPG model: monofacial part and bifacial gain part")
        bd = df[["timestamp", "p_mf", "p_gain", "p_dbpg"]].rename(
            columns={"p_mf": "P_MF (monofacial estimate)", "p_gain": "P_n,front × DBPG_est", "p_dbpg": "Total DBPG model"})
        st.plotly_chart(
            px.line(bd.melt(id_vars="timestamp", var_name="Part", value_name="Power (W)"),
                    x="timestamp", y="Power (W)", color="Part"),
            width="stretch",
        )
