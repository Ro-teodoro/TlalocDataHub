import math

import numpy as np
import pytest
import rasterio
from pyproj import Transformer
from rasterio.transform import from_origin

from tlaloc.geo.watershed import delineate_basin

EPSG = 32613
CELL = 30.0
SIZE = 200
ORIGIN_X, ORIGIN_Y = 500000.0, 3000000.0


@pytest.fixture(scope="module")
def valley_dem(tmp_path_factory):
    """Valle en V que drena hacia el borde sur, centro: x = 100."""
    rows, cols = np.mgrid[0:SIZE, 0:SIZE]
    elevation = 1000 + (SIZE - rows) * 3.0 + np.abs(cols - SIZE / 2) * 6.0
    elevation += np.random.default_rng(0).normal(0, 0.05, elevation.shape)
    path = tmp_path_factory.mktemp("dem") / "valley.tif"
    with rasterio.open(path, "w", driver="GTiff", height=SIZE, width=SIZE, count=1,
                       dtype="float32", crs=f"EPSG:{EPSG}", nodata=-9999.0,
                       transform=from_origin(ORIGIN_X, ORIGIN_Y, CELL, CELL)) as dst:
        dst.write(elevation.astype("float32"), 1)
    return path


def test_delineation_on_synthetic_valley(valley_dem, tmp_path):
    outlet_x = ORIGIN_X + (SIZE / 2 + 0.5) * CELL
    outlet_y = ORIGIN_Y - (SIZE - 6) * CELL
    lon, lat = Transformer.from_crs(EPSG, 4326, always_xy=True).transform(outlet_x, outlet_y)

    result, diagnostics = delineate_basin(valley_dem, (lon, lat), tmp_path,
                                          stream_threshold_km2=0.2)
    morph = result["morfometria"]

    # El flujo D8 baja en diagonal hacia el eje del valle: una celda (r, c) drena a la
    # salida si r + |c - centro| <= fila de salida
    outlet_row = SIZE - 6
    rows, cols = np.mgrid[0:SIZE, 0:SIZE]
    drained = (rows + np.abs(cols - SIZE // 2)) <= outlet_row
    expected_km2 = drained.sum() * CELL ** 2 / 1e6
    assert morph["area_km2"] == pytest.approx(expected_km2, rel=0.05)
    upstream_rows = outlet_row
    # Cauce más largo: 100 pasos diagonales desde la esquina + tramo recto hasta la salida
    diagonal, straight = SIZE // 2, outlet_row - SIZE // 2
    length_m = diagonal * CELL * math.sqrt(2) + straight * CELL
    drop_m = diagonal * (6 + 3) * 1.0 + straight * 3.0
    assert morph["longitud_cauce_principal_km"] == pytest.approx(length_m / 1000, rel=0.03)
    assert morph["pendiente_cauce_simple"] == pytest.approx(drop_m / length_m, rel=0.05)
    assert morph["indice_compacidad_gravelius"] >= 1.0
    assert result["cuenca"]["geometry"]["type"] == "Polygon"
    assert result["red_drenaje"]["features"]
    assert diagnostics.metrics["resolucion_dem_m"] == CELL
    assert result["parametros_tc"]["area_km2"] == morph["area_km2"]


def test_outlet_outside_dem_is_rejected(valley_dem, tmp_path):
    from tlaloc.geo.layers import LayerError
    with pytest.raises(LayerError):
        delineate_basin(valley_dem, (-90.0, 10.0), tmp_path)
