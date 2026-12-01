from pathlib import Path

import folium
import pandas as pd
import streamlit as st
from folium.plugins import Draw
from streamlit_folium import st_folium

metricNames = {
    "forest_pct": "Forest cover (%)",
    "forest_area_ha": "Forest area (ha)",
    "num_patches": "Number of patches",
    "mean_patch_area_ha": "Mean patch area (ha)",
    "largest_patch_index": "Largest patch index (%)",
    "edge_density_m_ha": "Edge density (m/ha)",
    "core_area_ha_d1": "Core area, 30 m edge (ha)",
    "core_area_ha_d2": "Core area, 60 m edge (ha)",
    "core_area_ha_d3": "Core area, 90 m edge (ha)",
    "core_pct_d1": "Core % of forest, 30 m edge",
    "core_pct_d2": "Core % of forest, 60 m edge",
    "core_pct_d3": "Core % of forest, 90 m edge",
}

st.set_page_config(page_title="Indiana forest fragmentation", layout="wide")
st.title("Indiana forest fragmentation")


# ========================= TAB 1: SAMPLE PLOTS =========================
def showSamplePlots():
    # find the results CSVs made by main.py
    csvFiles = sorted(Path("indiana_frag_output").glob("fragmentation_metrics*.csv"))
    if len(csvFiles) == 0:
        st.info("No results CSV found in indiana_frag_output. Run main.py first.")
        return

    # choose the file, the metric, and the plots
    pick1, pick2 = st.columns(2)
    chosenFile = pick1.selectbox("Results file", csvFiles, format_func=lambda f: f.name)
    df = pd.read_csv(chosenFile)

    available = [m for m in metricNames if m in df.columns]
    metric = pick2.selectbox("Metric", available, format_func=lambda m: metricNames[m])

    allPlots = sorted(df["plot_id"].unique())
    plots = st.multiselect("Plots", allPlots, default=allPlots)
    if len(plots) == 0:
        st.info("Pick at least one plot.")
        return

    firstYear = int(df["year"].min())
    lastYear = int(df["year"].max())
    if firstYear < lastYear:
        yearRange = st.slider("Years", firstYear, lastYear, (firstYear, lastYear))
    else:
        yearRange = (firstYear, lastYear)

    shown = df[df["plot_id"].isin(plots) & df["year"].between(yearRange[0], yearRange[1])]

    # headline numbers: average across the chosen plots, first year vs last year
    startMean = shown[shown["year"] == yearRange[0]][metric].mean()
    endMean = shown[shown["year"] == yearRange[1]][metric].mean()
    col1, col2, col3 = st.columns(3)
    col1.metric(f"Average in {yearRange[0]}", f"{startMean:.2f}")
    col2.metric(f"Average in {yearRange[1]}", f"{endMean:.2f}", delta=f"{endMean - startMean:+.2f}")
    col3.metric("Plots shown", len(plots))

    # line chart: one line per plot
    st.subheader(f"{metricNames[metric]} by year")
    chartData = shown.pivot(index="year", columns="plot_id", values=metric)
    chartData.index = chartData.index.astype(str)          # so years show as 1985, not 1,985
    chartData.columns = [f"Plot {p}" for p in chartData.columns]
    st.line_chart(chartData)

    # map of the plot centres, next to the data table
    left, right = st.columns(2)
    with left:
        st.subheader("Plot locations")
        st.map(shown.drop_duplicates("plot_id")[["latitude", "longitude"]])
    with right:
        st.subheader("Data")
        st.dataframe(shown[["plot_id", "year", metric]], hide_index=True)


# ========================= TAB 2: DRAW AN AREA =========================
# Proof of concept: the drawn shape is sent back to Python and shown.
# Nothing is downloaded or calculated here.
def showDrawArea():
    st.write("Draw a polygon or rectangle on the map (tools on the left side of the map). "
             "The shape's coordinates are sent back to Python and shown below.")

    drawMap = folium.Map(location=[39.8, -86.2], zoom_start=7)
    folium.TileLayer(
        tiles="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
        attr="Esri World Imagery", name="Satellite").add_to(drawMap)
    folium.TileLayer("OpenStreetMap", name="Street map").add_to(drawMap)
    Draw(draw_options={"polyline": False, "marker": False,
                       "circlemarker": False, "circle": False},
         edit_options={"edit": False}).add_to(drawMap)
    folium.LayerControl().add_to(drawMap)

    mapResult = st_folium(drawMap, height=500, use_container_width=True,
                          returned_objects=["last_active_drawing"], key="drawMap")

    drawing = None
    if mapResult:
        drawing = mapResult.get("last_active_drawing")
    if not drawing:
        st.info("No shape drawn yet.")
        return

    # the shape arrives as GeoJSON: a list of [longitude, latitude] corners
    corners = drawing["geometry"]["coordinates"][0]
    corners = corners[:-1]          # the last corner repeats the first one

    st.success(f"Shape received in Python: {len(corners)} corners.")

    left, right = st.columns(2)
    with left:
        st.subheader("Corner coordinates")
        table = pd.DataFrame(corners, columns=["longitude", "latitude"])
        table.index = table.index + 1
        st.dataframe(table)
    with right:
        st.subheader("Raw GeoJSON")
        st.json(drawing["geometry"])

    st.caption("Next step (not done here): send this shape to Earth Engine, "
               "download its NLCD pixels, and calculate the fragmentation metrics.")


plotsTab, drawTab = st.tabs(["Sample plots", "Draw an area"])
with plotsTab:
    showSamplePlots()
with drawTab:
    showDrawArea()
