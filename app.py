"""Solar PV Database + SEDA comparison.

Stores on-site measurements and compares the measured power with the
SEDA-style expected power:

    P_max    = P_STC x f_mm x f_degrad x f_temp_p x f_g x f_clean x f_unshade
    f_degrad = f_LID x f_age
    f_g      = G / 1000
    f_temp_p = 1 + gamma_P/100 x (T_pv - 25)
"""
import sqlite3
from datetime import datetime

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

DB_PATH = "solar_data.db"

LABELS = {
    "timestamp": "Time",
    "irradiance": "Solar Irradiance (W/m²)",
    "pv_temp": "PV Temperature (°C)",
    "ambient_temp": "Ambient Temperature (°C)",
    "voc": "Voc (V)",
    "vmp": "Vmp (V)",
    "imp": "Imp (A)",
    "isc": "Isc (A)",
    "power": "Measured Power (W)",
    "p_seda": "SEDA Power (W)",
    "deviation": "Deviation (W)",
    "deviation_pct": "Deviation (%)",
    "f_g": "f_g",
    "f_temp_p": "f_temp_p",
    "f_degrad": "f_degrad",
}
NUM_COLS = ["irradiance", "pv_temp", "ambient_temp", "voc", "vmp", "imp", "isc", "power"]


# ---------------------------------------------------------------- Database
def get_conn():
    return sqlite3.connect(DB_PATH)


def init_db():
    with get_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS solar_data (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                irradiance REAL,
                pv_temp REAL,
                ambient_temp REAL,
                voc REAL,
                vmp REAL,
                imp REAL,
                isc REAL,
                power REAL
            )
            """
        )


def insert_many(df: pd.DataFrame):
    df = df.copy()
    df["timestamp"] = pd.to_datetime(df["timestamp"]).dt.strftime("%Y-%m-%d %H:%M:%S")
    with get_conn() as conn:
        df[["timestamp"] + NUM_COLS].to_sql("solar_data", conn, if_exists="append", index=False)


def load_data() -> pd.DataFrame:
    with get_conn() as conn:
        df = pd.read_sql("SELECT * FROM solar_data ORDER BY timestamp", conn)
    df["timestamp"] = pd.to_datetime(df["timestamp"])
    return df


def delete_rows(ids):
    with get_conn() as conn:
        conn.executemany("DELETE FROM solar_data WHERE id = ?", [(int(i),) for i in ids])


# ---------------------------------------------------------------- SEDA model
def add_seda_columns(df: pd.DataFrame, p: dict) -> pd.DataFrame:
    """Append the SEDA factors, SEDA power and the deviation from the measured power."""
    out = df.copy()
    out["f_g"] = out["irradiance"] / 1000.0
    out["f_degrad"] = p["f_lid"] * p["f_age"]
    out["f_temp_p"] = 1.0 + (p["gamma"] / 100.0) * (out["pv_temp"] - 25.0)
    out["p_seda"] = (
        p["p_stc"] * p["f_mm"] * out["f_degrad"] * out["f_temp_p"]
        * out["f_g"] * p["f_clean"] * p["f_unshade"]
    )
    out["deviation"] = out["power"] - out["p_seda"]
    out["deviation_pct"] = np.where(out["p_seda"] > 0, out["deviation"] / out["p_seda"] * 100.0, np.nan)
    return out


def error_summary(df: pd.DataFrame) -> dict:
    """Agreement indicators between measured and SEDA power (rows with SEDA power > 0)."""
    d = df[df["p_seda"] > 0]
    if d.empty:
        return {}
    dev = d["deviation"]
    ss_res = float((dev ** 2).sum())
    ss_tot = float(((d["power"] - d["power"].mean()) ** 2).sum())
    return {
        "Mean Bias Error (W)": dev.mean(),
        "Mean Absolute Error (W)": dev.abs().mean(),
        "RMSE (W)": float(np.sqrt((dev ** 2).mean())),
        "Mean Deviation (%)": d["deviation_pct"].mean(),
        "R² vs SEDA (1:1 line)": 1 - ss_res / ss_tot if ss_tot > 0 else np.nan,
        "Measured / SEDA ratio": d["power"].sum() / d["p_seda"].sum(),
    }


# ---------------------------------------------------------------- UI
st.set_page_config(page_title="Solar PV Database - SEDA Comparison", page_icon="☀️", layout="wide")
init_db()

st.title("☀️ Solar PV Database & SEDA Comparison")
st.caption("Record on-site measurements and compare them with the SEDA expected power.")

# ---------- Sidebar: SEDA parameters
with st.sidebar:
    st.header("SEDA parameters")
    st.caption("Replace the defaults with the values for your own module and site.")
    params = {
        "p_stc": st.number_input("P_STC (W)", min_value=1.0, value=400.0, step=5.0),
        "f_mm": st.number_input("f_mm (module mismatch)", 0.5, 1.0, 0.98, 0.001, format="%.3f"),
        "f_lid": st.number_input("f_LID (light-induced degradation)", 0.5, 1.0, 0.98, 0.001, format="%.3f"),
        "f_age": st.number_input("f_age (ageing)", 0.5, 1.0, 1.0, 0.001, format="%.3f"),
        "gamma": st.number_input("γ_P : power temperature coefficient (%/°C)", -1.0, 0.0, -0.35, 0.01, format="%.2f"),
        "f_clean": st.number_input("f_clean (soiling / cleanliness)", 0.5, 1.0, 0.97, 0.001, format="%.3f"),
        "f_unshade": st.number_input("f_unshade (shading)", 0.5, 1.0, 1.0, 0.001, format="%.3f"),
    }
    st.divider()
    st.markdown("**Formulas used**")
    st.latex(r"P_{max}=P_{STC}\,f_{mm}\,f_{degrad}\,f_{temp,p}\,f_g\,f_{clean}\,f_{unshade}")
    st.latex(r"f_{degrad}=f_{LID}\,f_{age}")
    st.latex(r"f_g=G/1000")
    st.latex(r"f_{temp,p}=1+\gamma_P\,(T_{pv}-25)")

tab_view, tab_add, tab_upload, tab_compare = st.tabs(
    ["📋 Data", "➕ Add Data", "📤 Upload CSV", "⚖️ Measured vs SEDA"]
)

# ---------- Add data
with tab_add:
    st.subheader("Enter one measurement")
    with st.form("add_form", clear_on_submit=True):
        c1, c2 = st.columns(2)
        d = c1.date_input("Date", datetime.now().date())
        t = c2.time_input("Time", datetime.now().time().replace(microsecond=0))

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

        if st.form_submit_button("Save"):
            power = vmp * imp if auto_power else power_manual
            insert_many(pd.DataFrame([{
                "timestamp": datetime.combine(d, t),
                "irradiance": irr, "pv_temp": pvt, "ambient_temp": amb,
                "voc": voc, "vmp": vmp, "imp": imp, "isc": isc, "power": power,
            }]))
            st.success(f"Saved. Measured power = {power:.2f} W")

# ---------- Upload CSV
with tab_upload:
    st.subheader("Upload CSV data")
    st.write(
        "Required columns: `timestamp, irradiance, pv_temp, ambient_temp, voc, vmp, imp, isc`. "
        "Column `power` is optional (if missing, it is taken as Vmp × Imp)."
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
                st.dataframe(up.head(20), use_container_width=True)
                st.info(f"{len(up)} rows ready to import.")
                if st.button("Import to database"):
                    insert_many(up)
                    st.success("Import successful!")
                    st.rerun()
        except Exception as e:
            st.error(f"Could not read the file: {e}")

# ---------- Load + attach SEDA columns
raw = load_data()
df = add_seda_columns(raw, params) if not raw.empty else raw

# ---------- Data tab
with tab_view:
    st.subheader("Database records")
    if df.empty:
        st.info("No data yet. Add data from the 'Add Data' or 'Upload CSV' tab.")
    else:
        min_d, max_d = df["timestamp"].dt.date.min(), df["timestamp"].dt.date.max()
        rng = st.date_input("Date range", (min_d, max_d), min_value=min_d, max_value=max_d)
        if isinstance(rng, tuple) and len(rng) == 2:
            mask = (df["timestamp"].dt.date >= rng[0]) & (df["timestamp"].dt.date <= rng[1])
            fdf = df[mask]
        else:
            fdf = df

        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Records", len(fdf))
        m2.metric("Max measured power (W)", f"{fdf['power'].max():.1f}")
        m3.metric("Max SEDA power (W)", f"{fdf['p_seda'].max():.1f}")
        m4.metric("Max PV temperature (°C)", f"{fdf['pv_temp'].max():.1f}")

        show = fdf.rename(columns=LABELS)
        st.dataframe(show, use_container_width=True, hide_index=True)
        st.download_button("⬇️ Download data with SEDA columns (CSV)", fdf.to_csv(index=False),
                           "solar_data_seda.csv", "text/csv")

        with st.expander("🗑️ Delete records"):
            ids = st.multiselect("Select IDs to delete", fdf["id"].tolist())
            if st.button("Delete", disabled=not ids):
                delete_rows(ids)
                st.rerun()

# ---------- Measured vs SEDA tab
with tab_compare:
    if df.empty:
        st.info("No data to display.")
    else:
        st.subheader("How well does the site agree with SEDA?")
        summary = error_summary(df)
        if summary:
            cols = st.columns(len(summary))
            for col, (k, v) in zip(cols, summary.items()):
                col.metric(k, f"{v:.3f}" if "R²" in k or "ratio" in k else f"{v:.2f}")

        st.subheader("Measured and SEDA power over time")
        fig = go.Figure()
        fig.add_trace(go.Scatter(x=df["timestamp"], y=df["power"], name="Measured", mode="lines+markers"))
        fig.add_trace(go.Scatter(x=df["timestamp"], y=df["p_seda"], name="SEDA", mode="lines+markers"))
        fig.update_layout(yaxis_title="Power (W)", xaxis_title="Time", legend_title="Source")
        st.plotly_chart(fig, use_container_width=True)

        c1, c2 = st.columns(2)
        with c1:
            st.subheader("Measured vs SEDA power")
            sc = px.scatter(df, x="p_seda", y="power", color="irradiance", labels=LABELS,
                            color_continuous_scale="Viridis")
            top = float(max(df["p_seda"].max(), df["power"].max(), 1))
            sc.add_shape(type="line", x0=0, y0=0, x1=top, y1=top, line=dict(dash="dash"))
            st.plotly_chart(sc, use_container_width=True)
            st.caption("Points on the dashed line mean the site matches SEDA exactly.")
        with c2:
            st.subheader("Deviation vs irradiance")
            st.plotly_chart(
                px.scatter(df, x="irradiance", y="deviation_pct", color="pv_temp", labels=LABELS,
                           color_continuous_scale="Turbo"),
                use_container_width=True,
            )
            st.caption("Positive = site produces more than SEDA, negative = less.")

        c1, c2 = st.columns(2)
        with c1:
            st.subheader("Deviation vs PV temperature")
            st.plotly_chart(px.scatter(df, x="pv_temp", y="deviation", labels=LABELS), use_container_width=True)
        with c2:
            st.subheader("Distribution of deviation (%)")
            st.plotly_chart(px.histogram(df.dropna(subset=["deviation_pct"]), x="deviation_pct",
                                         nbins=20, labels=LABELS), use_container_width=True)

        st.subheader("SEDA factors per record")
        fac = df[["timestamp", "f_g", "f_temp_p"]].copy()
        fac["Fixed factors (f_mm × f_degrad × f_clean × f_unshade)"] = (
            params["f_mm"] * params["f_lid"] * params["f_age"] * params["f_clean"] * params["f_unshade"]
        )
        st.plotly_chart(
            px.line(fac.melt(id_vars="timestamp", var_name="Factor", value_name="Value"),
                    x="timestamp", y="Value", color="Factor"),
            use_container_width=True,
        )
