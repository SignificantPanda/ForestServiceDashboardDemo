import math
import time

import ee
import numpy as np
import pandas as pd
import shapely
from pyproj import Transformer
from scipy import ndimage

NLCDDATA = "projects/sat-io/open-datasets/USGS/ANNUAL_NLCD/LANDCOVER"
forestClasses = [41, 42, 43, 90]  #NLCD classifications
nlcdNoData = 250  # means theres no data in the dataset
noData = 0  # values in our forest map
FOREST = 1
NONFOREST = 2

edgeDepth = (1, 2, 3)  #core area edge depths in pixels
connectivity = 4  # 4-way or 8-way
marginPixels = max(edgeDepth) + 2  # extra pixels fetched around the shape 
timeoutSeconds = 120  #timeout
retries = 2


def connect(project, serviceAccountInfo=None):
    if serviceAccountInfo:
        from google.oauth2 import service_account
        credentials = service_account.Credentials.from_service_account_info(
            serviceAccountInfo, scopes=["https://www.googleapis.com/auth/earthengine"])
        ee.Initialize(credentials, project=serviceAccountInfo["project_id"])
    else:
        ee.Initialize(project=project)
    ee.data.setDeadline(timeoutSeconds * 1000)

    nlcd = ee.ImageCollection(NLCDDATA)
    projection = nlcd.first().projection().getInfo()
    unixDates = nlcd.aggregate_array("system:time_start").getInfo()
    yearsInData = sorted({pd.Timestamp(d, unit="ms").year for d in unixDates if d is not None})

    scaleX, _, originX, _, scaleY, originY = projection["transform"]
    grid = {"scaleX": scaleX, "scaleY": scaleY, "originX": originX, "originY": originY}
    if projection.get("crs"):
        grid["crsKey"] = "crsCode"
        grid["crs"] = projection["crs"]
    else:
        grid["crsKey"] = "crsWkt"
        grid["crs"] = projection["wkt"]
    return grid, yearsInData


#classification logic for forest and nonforest
def binaryImage(year):
    nlcd = ee.ImageCollection(NLCDDATA)
    land = nlcd.filterDate(f"{year}-01-01", f"{year + 1}-01-01").mosaic().select([0])
    valid = land.neq(nlcdNoData).And(land.neq(0))
    forestOrNot = land.remap(forestClasses, [FOREST] * len(forestClasses), NONFOREST)
    return forestOrNot.updateMask(valid).unmask(noData).rename(f"y{year}").toByte()


def mapLayerUrls(layerYear, yearFrom, yearTo, coreDepthPixels):
    shown = binaryImage(layerYear)
    forest = shown.eq(FOREST)

    if connectivity == 4:
        kernel = ee.Kernel.diamond(coreDepthPixels, "pixels")
    else:
        kernel = ee.Kernel.square(coreDepthPixels, "pixels")
    core = shown.neq(NONFOREST).focalMin(kernel=kernel).And(forest)
    coreAndEdge = forest.add(core).selfMask()      # 1 = edge forest, 2 = core forest

    before = binaryImage(yearFrom)
    after = binaryImage(yearTo)
    bothValid = before.neq(noData).And(after.neq(noData))
    loss = bothValid.And(before.eq(FOREST)).And(after.eq(NONFOREST)).selfMask()
    gain = bothValid.And(before.eq(NONFOREST)).And(after.eq(FOREST)).selfMask()

    def tiles(image, palette, highest):
        mapId = image.getMapId({"min": 1, "max": highest, "palette": palette})
        return mapId["tile_fetcher"].url_format

    return {
        "forest": tiles(forest.selfMask(), ["228b22"], 1),
        "coreEdge": tiles(coreAndEdge, ["f59e0b", "166534"], 2),
        "loss": tiles(loss, ["dc2626"], 1),
        "gain": tiles(gain, ["2563eb"], 1),
    }


def getShapePixels(grid, lonLatShape, years):
    toGrid = Transformer.from_crs("EPSG:4326", grid["crs"], always_xy=True)

    def lonLatToGrid(coords):
        xs, ys = toGrid.transform(coords[:, 0], coords[:, 1])
        return np.column_stack([xs, ys])

    shapeOnGrid = shapely.transform(lonLatShape, lonLatToGrid)
    left, bottom, right, top = shapeOnGrid.bounds

    # window edges that are snapped to the NLCD grid
    scaleX, scaleY = grid["scaleX"], grid["scaleY"]
    firstCol = math.floor((left - grid["originX"]) / scaleX) - marginPixels
    lastCol = math.ceil((right - grid["originX"]) / scaleX) + marginPixels
    firstRow = math.floor((top - grid["originY"]) / scaleY) - marginPixels
    lastRow = math.ceil((bottom - grid["originY"]) / scaleY) + marginPixels
    width = lastCol - firstCol
    height = lastRow - firstRow
    windowLeft = grid["originX"] + firstCol * scaleX
    windowTop = grid["originY"] + firstRow * scaleY

    request = {
        "expression": ee.Image.cat([binaryImage(year) for year in years]),
        "fileFormat": "NUMPY_NDARRAY",
        "grid": {
            "dimensions": {"width": width, "height": height},
            "affineTransform": {"scaleX": scaleX, "shearX": 0, "translateX": windowLeft,
                                "shearY": 0, "scaleY": scaleY, "translateY": windowTop},
            grid["crsKey"]: grid["crs"],
        },
    }

    for attempt in range(1, retries + 1):
        try:
            result = ee.data.computePixels(request)
            break
        except Exception:
            if attempt == retries:
                raise
            time.sleep(3)

    pixels = np.stack([result[f"y{year}"] for year in years])

    # True for pixels whose centre is inside the drawn shape
    centreX = windowLeft + (np.arange(width) + 0.5) * scaleX
    centreY = windowTop + (np.arange(height) + 0.5) * scaleY
    gridX, gridY = np.meshgrid(centreX, centreY)
    inside = shapely.contains_xy(shapeOnGrid, gridX, gridY)
    return pixels, inside


if connectivity == 4:
    STRUCT = ndimage.generate_binary_structure(2, 1)
else:
    STRUCT = ndimage.generate_binary_structure(2, 2)


def calculateMetrics(yearPixels, inside, pixelSize):
    cellHa = pixelSize * pixelSize / 10_000
    forest = yearPixels == FOREST
    nonforest = yearPixels == NONFOREST
    noDataMask = yearPixels == noData

    validInside = inside & ~noDataMask
    if not validInside.any():
        raise RuntimeError("No NLCD data inside this shape. NLCD only covers the lower 48 US states.")

    landscapeHa = float(validInside.sum() * cellHa)
    forestInside = forest & inside
    forestHa = float(forestInside.sum() * cellHa)

    out = {
        "landscape_area_ha": landscapeHa,
        "forest_area_ha": forestHa,
        "forest_pct": forestHa / landscapeHa * 100,
    }

    if forestHa == 0:
        out.update(num_patches=0, mean_patch_area_ha=np.nan,
                   largest_patch_index=0.0, edge_density_m_ha=0.0)
        for d in edgeDepth:
            out.update({f"core_area_ha_d{d}": 0.0, f"num_core_areas_d{d}": 0, f"core_pct_d{d}": np.nan})
        return out

    #patch metrics: patches are cut off at the shape's outline
    patchLabels, numPatches = ndimage.label(forestInside, STRUCT)
    patchSizes = np.bincount(patchLabels.ravel())[1:]
    out["num_patches"] = int(numPatches)
    out["mean_patch_area_ha"] = forestHa / numPatches
    out["largest_patch_index"] = float(patchSizes.max() * cellHa / landscapeHa * 100)

    #edge
    leftRight = ((forestInside[:, :-1] & nonforest[:, 1:]).sum()
                 + (nonforest[:, :-1] & forestInside[:, 1:]).sum())
    upDown = ((forestInside[:-1, :] & nonforest[1:, :]).sum()
              + (nonforest[:-1, :] & forestInside[1:, :]).sum())
    out["edge_density_m_ha"] = float((leftRight + upDown) * pixelSize) / landscapeHa

    #core
    for d in edgeDepth:
        shrunk = ndimage.binary_erosion(forest | noDataMask, STRUCT, iterations=d, border_value=1)
        coreInside = shrunk & forestInside
        coreHa = float(coreInside.sum() * cellHa)
        _, coreCount = ndimage.label(coreInside, STRUCT)
        out[f"core_area_ha_d{d}"] = coreHa
        out[f"num_core_areas_d{d}"] = int(coreCount)
        out[f"core_pct_d{d}"] = coreHa / forestHa * 100
    return out


def shapeFragmentation(grid, lonLatShape, years):
    pixels, inside = getShapePixels(grid, lonLatShape, years)
    if not inside.any():
        raise RuntimeError("Too Small")

    pixelSize = abs(grid["scaleX"])
    rows = []
    for i, year in enumerate(years):
        row = {"year": year}
        row.update(calculateMetrics(pixels[i], inside, pixelSize))
        rows.append(row)
    return pd.DataFrame(rows)
