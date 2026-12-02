"""Delimitación de cuencas y morfometría a partir de un DEM (pysheds, D8)."""
import math
from pathlib import Path

import numba
import numpy as np
import rasterio
from pyproj import CRS, Transformer
from rasterio import features as rio_features
from shapely.geometry import LineString, Point, mapping, shape
from shapely.ops import transform as shp_transform, unary_union

from ..stats import Diagnostics
from .layers import LayerError, ensure_projected_dem

DIRMAP = (64, 128, 1, 2, 4, 8, 16, 32)
STEPS = {64: (-1, 0), 128: (-1, 1), 1: (0, 1), 2: (1, 1), 4: (1, 0), 8: (1, -1),
         16: (0, -1), 32: (-1, -1)}
_STEP_ROW = np.zeros(129, dtype=np.int64)
_STEP_COL = np.zeros(129, dtype=np.int64)
_STEP_VALID = np.zeros(129, dtype=np.bool_)
for _code, (_dr, _dc) in STEPS.items():
    _STEP_ROW[_code], _STEP_COL[_code], _STEP_VALID[_code] = _dr, _dc, True

# pysheds 0.5 usa np.in1d, eliminado en NumPy >= 2.5
if not hasattr(np, "in1d"):
    np.in1d = np.isin


@numba.njit(cache=True)
def _flow_lengths_kernel(fdir, order_rows, order_cols, catch, cell_x, cell_y,
                         step_row, step_col, step_valid):
    out = np.full(fdir.shape, -1.0)
    rows, cols = fdir.shape
    for k in range(len(order_rows)):
        r, c = order_rows[k], order_cols[k]
        code = fdir[r, c]
        length = 0.0
        if 0 < code < 129 and step_valid[code]:
            nr, nc = r + step_row[code], c + step_col[code]
            if 0 <= nr < rows and 0 <= nc < cols and catch[nr, nc] and out[nr, nc] >= 0:
                length = out[nr, nc] + np.hypot(step_col[code] * cell_x, step_row[code] * cell_y)
        out[r, c] = length
    return out


def _flow_lengths(fdir, catch_mask, accumulation, cell_x, cell_y):
    """Distancia de flujo (m) de cada celda de la cuenca hasta la salida."""
    rows, cols = np.nonzero(catch_mask)
    order = np.argsort(-accumulation[rows, cols], kind="stable")
    return _flow_lengths_kernel(fdir, rows[order], cols[order], catch_mask,
                                cell_x, cell_y, _STEP_ROW, _STEP_COL, _STEP_VALID)


def _to_wgs84(geometry, crs):
    transformer = Transformer.from_crs(crs, 4326, always_xy=True)
    return shp_transform(transformer.transform, geometry)


def _geojson(geometry, crs, properties=None):
    return {"type": "Feature", "properties": properties or {},
            "geometry": mapping(_to_wgs84(geometry, crs))}


def _trace_longest_path(fdir, catch, dist, elevation, affine, start):
    """Sigue la dirección de flujo desde la celda más lejana hasta la salida."""
    row, col = start
    cell_x, cell_y = abs(affine.a), abs(affine.e)
    points, elevs, step_lengths = [], [], []
    while True:
        x, y = affine * (col + 0.5, row + 0.5)
        points.append((x, y))
        elevs.append(float(elevation[row, col]))
        direction = int(fdir[row, col])
        if direction not in STEPS:
            break
        d_row, d_col = STEPS[direction]
        n_row, n_col = row + d_row, col + d_col
        if not (0 <= n_row < catch.shape[0] and 0 <= n_col < catch.shape[1]) \
                or not catch[n_row, n_col]:
            break
        step_lengths.append(math.hypot(d_col * cell_x, d_row * cell_y))
        row, col = n_row, n_col
    return points, elevs, step_lengths


def delineate_basin(dem_path, outlet_lonlat, workdir, stream_threshold_km2=None,
                    snap_radius_cells=15):
    """Delimita la cuenca aguas arriba de un punto (lon, lat WGS84).

    Devuelve (resultado, Diagnostics). El resultado incluye GeoJSON en WGS84 de la
    cuenca, red de drenaje y cauce principal, además de la morfometría.
    """
    from pysheds.grid import Grid

    diagnostics = Diagnostics()
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    projected_path, reprojected = ensure_projected_dem(dem_path, workdir / "dem_utm.tif")
    if reprojected:
        diagnostics.warn("El DEM estaba en coordenadas geográficas; se reproyectó a UTM con "
                         "interpolación bilineal (puede suavizar el relieve).")

    with rasterio.open(projected_path) as src:
        dem_crs = CRS.from_user_input(src.crs)
        cell_x, cell_y = abs(src.res[0]), abs(src.res[1])
    if abs(cell_x - cell_y) / max(cell_x, cell_y) > 0.05:
        diagnostics.warn("Celdas no cuadradas: las distancias en diagonal se aproximan.")
    cell_area_m2 = cell_x * cell_y

    to_dem = Transformer.from_crs(4326, dem_crs, always_xy=True)
    outlet_x, outlet_y = to_dem.transform(*outlet_lonlat)
    with rasterio.open(projected_path) as src:
        if not (src.bounds.left <= outlet_x <= src.bounds.right
                and src.bounds.bottom <= outlet_y <= src.bounds.top):
            raise LayerError("El punto de salida queda fuera del DEM")

    grid = Grid.from_raster(str(projected_path))
    dem = grid.read_raster(str(projected_path))
    pit_filled = grid.fill_pits(dem)
    flooded = grid.fill_depressions(pit_filled)
    inflated = grid.resolve_flats(flooded)
    fdir = grid.flowdir(inflated, dirmap=DIRMAP)
    acc = grid.accumulation(fdir, dirmap=DIRMAP)
    acc_array = np.asarray(acc)

    threshold_cells = max(
        50, int((stream_threshold_km2 or 0.5) * 1e6 / cell_area_m2))
    stream_mask = acc > threshold_cells
    if not np.any(np.asarray(stream_mask)):
        raise LayerError("Ninguna celda supera el umbral de acumulación; reduzca el umbral "
                         "o use un DEM más extenso")
    snapped_x, snapped_y = grid.snap_to_mask(stream_mask, (outlet_x, outlet_y))
    snap_distance = math.hypot(snapped_x - outlet_x, snapped_y - outlet_y)
    if snap_distance > snap_radius_cells * cell_x:
        diagnostics.warn(
            f"El punto se desplazó {snap_distance:.0f} m al cauce más cercano; verifique la "
            "ubicación de la salida.")
    diagnostics.metrics["desplazamiento_salida_m"] = round(snap_distance, 1)

    catch = grid.catchment(x=snapped_x, y=snapped_y, fdir=fdir, dirmap=DIRMAP,
                           xytype="coordinate")
    catch_mask = np.asarray(catch).astype(bool)
    cells = int(catch_mask.sum())
    if cells < 100:
        diagnostics.warn(f"La cuenca tiene solo {cells} celdas; la resolución del DEM es "
                         "demasiado gruesa para resultados confiables (se recomienda ≥ 100).")
    if cells < 4:
        raise LayerError("La cuenca resultante es demasiado pequeña")

    affine = grid.affine
    polygons = [shape(geom) for geom, value in rio_features.shapes(
        catch_mask.astype(np.uint8), mask=catch_mask, transform=affine) if value == 1]
    basin = unary_union(polygons)
    if basin.geom_type == "MultiPolygon":
        basin = max(basin.geoms, key=lambda g: g.area)
    basin = basin.buffer(0)
    area_km2 = cells * cell_area_m2 / 1e6
    perimeter_km = basin.length / 1000

    elevation = np.asarray(inflated, dtype=float)
    elevation_original = np.asarray(dem, dtype=float)
    catch_elev = elevation_original[catch_mask]
    catch_elev = catch_elev[np.isfinite(catch_elev)]
    # Distancia de flujo propia: distance_to_outlet de pysheds falla con este numba
    dist_array = _flow_lengths(np.asarray(fdir).astype(np.int64), catch_mask, acc_array,
                               cell_x, cell_y)
    dist_array = np.where(catch_mask, dist_array, -np.inf)
    far_row, far_col = np.unravel_index(int(np.argmax(dist_array)), dist_array.shape)
    path_points, path_elev, steps = _trace_longest_path(
        np.asarray(fdir), catch_mask, dist_array, elevation_original, affine,
        (far_row, far_col))
    length_m = float(sum(steps)) if steps else cell_x
    length_km = length_m / 1000
    drop_m = float(max(path_elev[0] - path_elev[-1], 0.0))
    slope_simple = drop_m / length_m if length_m else None

    # Pendiente de Taylor-Schwarz: media armónica ponderada por tramo
    taylor_schwarz = None
    if steps and len(path_elev) == len(steps) + 1:
        segment_slopes = [max((path_elev[i] - path_elev[i + 1]) / steps[i], 1e-4)
                          for i in range(len(steps))]
        taylor_schwarz = float((len(steps) / sum(1 / math.sqrt(s) for s in segment_slopes)) ** 2)

    gradient_y, gradient_x = np.gradient(np.where(np.isfinite(elevation_original),
                                                   elevation_original, np.nan), cell_y, cell_x)
    slope_grid = np.hypot(gradient_x, gradient_y)
    mean_basin_slope = float(np.nanmean(slope_grid[catch_mask]))

    min_e, max_e, mean_e = float(catch_elev.min()), float(catch_elev.max()), float(catch_elev.mean())
    relief = max_e - min_e
    hypsometric_integral = (mean_e - min_e) / relief if relief else None
    fractions = np.linspace(0, 1, 21)
    sorted_e = np.sort(catch_elev)[::-1]
    hypsometric = [
        {"area_pct": float(f * 100),
         "elevacion_m": float(np.quantile(sorted_e, 1 - f)) if f < 1 else min_e}
        for f in fractions
    ]

    basin_length_km = max(
        Point(path_points[-1]).distance(Point(p)) for p in basin.exterior.coords) / 1000
    network = grid.extract_river_network(fdir, stream_mask & catch, dirmap=DIRMAP)
    stream_features, stream_length_m = [], 0.0
    for feature in network["features"]:
        line = LineString(feature["geometry"]["coordinates"])
        stream_length_m += line.length
        stream_features.append({"type": "Feature", "properties": {},
                                "geometry": mapping(_to_wgs84(line, dem_crs))})

    main_channel = LineString(path_points) if len(path_points) > 1 else None
    morphometry = {
        "area_km2": area_km2,
        "perimetro_km": perimeter_km,
        "longitud_cauce_principal_km": length_km,
        "longitud_cuenca_km": basin_length_km,
        "desnivel_cauce_m": drop_m,
        "pendiente_cauce_simple": slope_simple,
        "pendiente_cauce_taylor_schwarz": taylor_schwarz,
        "pendiente_media_cuenca_pct": mean_basin_slope * 100,
        "elevacion_min_m": min_e,
        "elevacion_max_m": max_e,
        "elevacion_media_m": mean_e,
        "relieve_m": relief,
        "indice_compacidad_gravelius": 0.28 * perimeter_km / math.sqrt(area_km2),
        "factor_forma_horton": area_km2 / basin_length_km ** 2 if basin_length_km else None,
        "relacion_circularidad": 4 * math.pi * area_km2 / perimeter_km ** 2,
        "densidad_drenaje_km_km2": stream_length_m / 1000 / area_km2,
        "integral_hipsometrica": hypsometric_integral,
        "celdas": cells,
        "resolucion_m": cell_x,
        "umbral_red_km2": threshold_cells * cell_area_m2 / 1e6,
    }
    diagnostics.assumptions += [
        "Direcciones de flujo D8 sobre un DEM con depresiones y planicies resueltas.",
        "La densidad de drenaje depende del umbral de acumulación elegido para la red.",
        "El área y la longitud se calculan en proyección UTM (error típico < 0.1 %).",
    ]
    diagnostics.metrics.update({
        "resolucion_dem_m": cell_x,
        "celdas_en_cuenca": cells,
        "dem_reproyectado": reprojected,
    })
    return {
        "morfometria": morphometry,
        "hipsometrica": hypsometric,
        "cuenca": _geojson(basin, dem_crs, {"area_km2": area_km2}),
        "red_drenaje": {"type": "FeatureCollection", "features": stream_features},
        "cauce_principal": (_geojson(main_channel, dem_crs, {"longitud_km": length_km})
                            if main_channel else None),
        "salida": {"lon": float(_to_wgs84(Point(snapped_x, snapped_y), dem_crs).x),
                   "lat": float(_to_wgs84(Point(snapped_x, snapped_y), dem_crs).y)},
        "parametros_tc": {
            "area_km2": area_km2, "longitud_km": length_km,
            "pendiente": taylor_schwarz or slope_simple, "desnivel_m": drop_m,
            "altura_media_m": mean_e - float(path_elev[-1]),
        },
    }, diagnostics
