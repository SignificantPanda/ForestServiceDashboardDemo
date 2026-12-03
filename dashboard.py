import json
import math
import os
import time
from pathlib import Path

import altair as alt
import folium
import pandas as pd
import streamlit as st
from folium.plugins import Draw
from pyproj import Transformer
from shapely.geometry import shape
from streamlit_folium import st_folium

localProject = os.environ.get("EE_PROJECT", "python-pipeline-513617")

maxShapeKm = 50
maxAxisLabels = 50  
coreLayerDepth = 3 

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


def yAxisControls(values, key):
    lowest = float(values.min())
    highest = float(values.max())

    col1, col2 = st.columns([2, 1])
    choice = col1.radio("Y-axis", ["Fit to data", "Start at zero", "Custom range"],
                        horizontal=True, key=key + "Mode")
    step = col2.number_input("Y-axis step (0 = automatic)", min_value=0.0, value=0.0,
                             format="%g", key=key + "Step",
                             help="How much the y-axis goes up by between labels, e.g. 1, 0.5 or 0.34.")

    # the range the axis covers
    custom = False
    if choice == "Start at zero":
        low, high = min(0.0, lowest), max(0.0, highest)
    elif choice == "Custom range":
        col3, col4 = st.columns(2)
        low = col3.number_input("Y-axis minimum", value=lowest, key=key + "Min")
        high = col4.number_input("Y-axis maximum", value=highest, key=key + "Max")
        if low >= high:
            st.warning("The minimum must be smaller than the maximum. Showing the full data instead.")
            low, high = lowest, highest
        else:
            custom = True
    else:
        low, high = lowest, highest

    if step <= 0:
        if custom:
            return alt.Scale(domain=[low, high]), alt.Axis()
        return alt.Scale(zero=(choice == "Start at zero")), alt.Axis()

    firstTick = math.floor(low / step) if not custom else math.ceil(low / step)
    lastTick = math.ceil(high / step) if not custom else math.floor(high / step)
    if lastTick - firstTick > maxAxisLabels:
        st.warning(f"That step would put more than {maxAxisLabels} labels on the axis. Using automatic labels instead.")
        if custom:
            return alt.Scale(domain=[low, high]), alt.Axis()
        return alt.Scale(zero=(choice == "Start at zero")), alt.Axis()

    ticks = [round(i * step, 10) for i in range(firstTick, lastTick + 1)]
    if custom:
        domain = [low, high]
    else:
        domain = [ticks[0], ticks[-1]] if len(ticks) > 1 else [low, high]
    return alt.Scale(domain=domain, nice=False), alt.Axis(values=ticks)


def lineChart(data, metric, yScale, yAxis, colorColumn=None):
    encoding = {
        "x": alt.X("year:O", title="Year"),
        "y": alt.Y(f"{metric}:Q", title=metricNames[metric], scale=yScale, axis=yAxis),
        "tooltip": ["year", alt.Tooltip(f"{metric}:Q", format=".2f")],
    }
    if colorColumn:
        encoding["color"] = alt.Color(f"{colorColumn}:N", title=None)
        encoding["tooltip"] = [colorColumn] + encoding["tooltip"]
    chart = alt.Chart(data).mark_line(point=True, clip=True).encode(**encoding).properties(height=380)
    st.altair_chart(chart)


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

    # headline numbers
    startMean = shown[shown["year"] == yearRange[0]][metric].mean()
    endMean = shown[shown["year"] == yearRange[1]][metric].mean()
    col1, col2, col3 = st.columns(3)
    col1.metric(f"Average in {yearRange[0]}", f"{startMean:.2f}")
    col2.metric(f"Average in {yearRange[1]}", f"{endMean:.2f}", delta=f"{endMean - startMean:+.2f}")
    col3.metric("Plots shown", len(plots))

    # line chart
    st.subheader(f"{metricNames[metric]} by year")
    yScale, yAxis = yAxisControls(shown[metric], key="plots")
    chartData = shown[["year", "plot_id", metric]].copy()
    chartData["plot"] = "Plot " + chartData["plot_id"].astype(str)
    lineChart(chartData, metric, yScale, yAxis, colorColumn="plot")

    # map of the plot centres
    left, right = st.columns(2)
    with left:
        st.subheader("Plot locations")
        st.map(shown.drop_duplicates("plot_id")[["latitude", "longitude"]])
    with right:
        st.subheader("Data")
        st.dataframe(shown[["plot_id", "year", metric]], hide_index=True)


yearChoices = ["Every 5 years (fastest)", "Every year", "First and last year only"]

def chooseYears(yearChoice, yearsInData):
    if yearChoice == "Every year":
        return yearsInData
    if yearChoice == "First and last year only":
        return [yearsInData[0], yearsInData[-1]]
    chosen = yearsInData[::5]
    if chosen[-1] != yearsInData[-1]:
        chosen.append(yearsInData[-1])     
    return chosen


def serviceAccountFromSecrets():
    try:
        if "gee_service_account_json" in st.secrets:
            return json.loads(st.secrets["gee_service_account_json"])
    except FileNotFoundError:
        pass           
    return None


@st.cache_resource(show_spinner="Connecting to Earth Engine...")
def connectToEarthEngine():
    import area_metrics
    return area_metrics.connect(localProject, serviceAccountFromSecrets())


@st.cache_data(ttl=1800, show_spinner="Loading forest layers from Earth Engine...")
def forestLayerUrls():
    import area_metrics

    grid, yearsInData = connectToEarthEngine()
    firstYear, lastYear = yearsInData[0], yearsInData[-1]
    urls = area_metrics.mapLayerUrls(lastYear, firstYear, lastYear, coreLayerDepth)
    return urls, firstYear, lastYear


@st.cache_data(show_spinner="Asking Earth Engine for the pixels and calculating...")
def metricsForShape(shapeText, yearChoice):
    import area_metrics

    startTime = time.perf_counter()
    grid, yearsInData = connectToEarthEngine()
    years = chooseYears(yearChoice, yearsInData)
    drawn = shape(json.loads(shapeText))
    results = area_metrics.shapeFragmentation(grid, drawn, years)
    return results, time.perf_counter() - startTime


def shapeSizeKm(drawn):
    toMeters = Transformer.from_crs("EPSG:4326", "EPSG:5070", always_xy=True)
    west, south, east, north = drawn.bounds
    left, bottom = toMeters.transform(west, south)
    right, top = toMeters.transform(east, north)
    return abs(right - left) / 1000, abs(top - bottom) / 1000


def showDrawArea():
    showLayers = st.toggle("Show forest layers from Earth Engine", value=True)
    layers = None
    if showLayers:
        try:
            layers = forestLayerUrls()
        except Exception as error:
            st.warning(f"Could not load the forest layers ({error}). The map still works without them.")

    drawMap = folium.Map(location=[39.8, -86.2], zoom_start=7)
    folium.TileLayer(
        tiles="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
        attr="Esri World Imagery", name="Satellite").add_to(drawMap)
    folium.TileLayer("OpenStreetMap", name="Street map").add_to(drawMap)
    if layers:
        urls, firstYear, lastYear = layers
        credit = "USGS Annual NLCD via Google Earth Engine"
        layerList = [
            ("forest", f"Forest cover {lastYear}", True),
            ("coreEdge", f"Core vs edge forest {lastYear} ({coreLayerDepth * 30} m edge)", False),
            ("loss", f"Forest loss {firstYear} to {lastYear}", False),
            ("gain", f"Forest gain {firstYear} to {lastYear}", False),
        ]
        for layerKey, layerName, shownAtStart in layerList:
            folium.TileLayer(tiles=urls[layerKey], attr=credit, name=layerName, overlay=True,
                             control=True, show=shownAtStart, opacity=0.7).add_to(drawMap)

    Draw(draw_options={"polyline": False, "marker": False,
                       "circlemarker": False, "circle": False},
         edit_options={"edit": False}).add_to(drawMap)
    folium.LayerControl().add_to(drawMap)

    mapResult = st_folium(drawMap, height=500, use_container_width=True,
                          returned_objects=["last_active_drawing"], key="drawMap")

    if layers:
        st.caption("Layers: green = forest; in the core vs edge layer, dark green = core and orange = edge; "
                   "red = forest lost; blue = forest gained. Turn layers on and off with the layer button "
                   "in the map's top right corner. The layers are pictures for looking at; "
                   "the numbers below come from the 30 m pixels.")

    drawing = None
    if mapResult:
        drawing = mapResult.get("last_active_drawing")
    if not drawing:
        st.info("No shape drawn yet.")
        return

    drawn = shape(drawing["geometry"])
    if drawn.geom_type != "Polygon" or not drawn.is_valid:
        st.warning("That shape crosses over itself. Draw it again without crossing lines.")
        return

    widthKm, heightKm = shapeSizeKm(drawn)
    st.caption(f"Shape is about {widthKm:.1f} km wide and {heightKm:.1f} km tall.")
    if widthKm > maxShapeKm or heightKm > maxShapeKm:
        st.warning(f"That shape is too big. Keep it under {maxShapeKm} km wide and tall.")
        return

    yearChoice = st.radio("Years to calculate", yearChoices, horizontal=True,
                          help="Fewer years means a smaller request to Earth Engine, so a faster answer.")

    shapeText = json.dumps(drawing["geometry"], sort_keys=True)
    if st.button("Calculate", type="primary"):
        st.session_state["calculated"] = (shapeText, yearChoice)
    if st.session_state.get("calculated") != (shapeText, yearChoice):
        return

    try:
        results, seconds = metricsForShape(shapeText, yearChoice)
    except Exception as error:
        st.error(f"Could not calculate this shape: {error}")
        return

    showShapeResults(results, seconds)


def showShapeResults(results, seconds):
    lastYear = results.iloc[-1]
    firstYear = results.iloc[0]
    since = f"since {int(firstYear['year'])}"

    st.subheader(f"Fragmentation in {int(lastYear['year'])}")
    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Forest cover", f"{lastYear['forest_pct']:.1f} %",
                delta=f"{lastYear['forest_pct'] - firstYear['forest_pct']:+.1f} {since}")
    col2.metric("Patches", int(lastYear["num_patches"]),
                delta=int(lastYear["num_patches"] - firstYear["num_patches"]), delta_color="off")
    col3.metric("Edge density", f"{lastYear['edge_density_m_ha']:.1f} m/ha",
                delta=f"{lastYear['edge_density_m_ha'] - firstYear['edge_density_m_ha']:+.1f}", delta_color="off")
    col4.metric("Core forest (90 m edge)", f"{lastYear['core_area_ha_d3']:.1f} ha",
                delta=f"{lastYear['core_area_ha_d3'] - firstYear['core_area_ha_d3']:+.1f}")
    st.caption(f"Area analysed: {lastYear['landscape_area_ha']:.0f} ha. "
               f"Small arrows show the change {since}. "
               f"Calculated in {seconds:.1f} seconds for {len(results)} year(s).")

    available = [m for m in metricNames if m in results.columns]
    metric = st.selectbox("Metric over time", available, format_func=lambda m: metricNames[m],
                          key="shapeMetric")
    yScale, yAxis = yAxisControls(results[metric], key="shape")
    lineChart(results[["year", metric]], metric, yScale, yAxis)

    st.subheader("All metrics")
    st.dataframe(results, hide_index=True)
    st.download_button("Download as CSV", results.to_csv(index=False),
                       file_name="drawn_area_fragmentation.csv", mime="text/csv")


plotsTab, drawTab = st.tabs(["Sample plots", "Draw an area"])
with plotsTab:
    showSamplePlots()
with drawTab:
    showDrawArea()
