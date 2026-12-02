import numpy as np
import pytest
import geopandas as gpd
from shapely.geometry import Point, box, mapping

from tlaloc.geo import cn_overlay, spatial

BASIN = {"type": "Feature", "properties": {}, "geometry": mapping(box(-103.10, 24.90, -102.90, 25.10))}


def make_stations(n_side=4, noise=0.0, seed=0):
    rng = np.random.default_rng(seed)
    stations = []
    for i, lon in enumerate(np.linspace(-103.2, -102.8, n_side)):
        for j, lat in enumerate(np.linspace(24.8, 25.2, n_side)):
            value = 400 + 300 * (lon + 103.0) + 200 * (lat - 25.0) + rng.normal(0, noise)
            stations.append({"clave": f"{i}{j}", "nombre": f"E{i}{j}", "lon": float(lon),
                             "lat": float(lat), "valor": float(value)})
    return stations


def test_areal_mean_recovers_linear_field():
    result, diagnostics = spatial.areal_mean(BASIN, make_stations(noise=1.0))
    # el campo es lineal y la cuenca simétrica: la media verdadera es 400 mm
    for key, method in result["metodos"].items():
        assert method["valor"] == pytest.approx(400, abs=15), key
    weights = [w["peso"] for w in result["metodos"]["thiessen"]["pesos"]]
    assert sum(weights) == pytest.approx(1.0)
    assert result["validacion_cruzada"]["idw"]["rmse"] < 40
    assert "metodo_recomendado" in diagnostics.metrics


def test_few_stations_trigger_warnings():
    _, diagnostics = spatial.areal_mean(BASIN, make_stations(n_side=2))
    assert any("Solo 4 estaciones" in w for w in diagnostics.warnings)
    assert any("Kriging omitido" in w for w in diagnostics.warnings)


def test_weighted_cn_from_overlay(tmp_path):
    left = box(-103.10, 24.90, -103.00, 25.10)
    right = box(-103.00, 24.90, -102.90, 25.10)
    landuse = gpd.GeoDataFrame({"uso": ["Bosque", "Agricultura"], "geometry": [left, right]}, crs=4326)
    soil = gpd.GeoDataFrame({"grupo": ["B"], "geometry": [box(-103.2, 24.8, -102.8, 25.2)]}, crs=4326)
    lu_path, soil_path = tmp_path / "uso.geojson", tmp_path / "suelo.geojson"
    landuse.to_file(lu_path, driver="GeoJSON")
    soil.to_file(soil_path, driver="GeoJSON")

    result, diagnostics = cn_overlay.weighted_cn(BASIN, lu_path, soil_path, "uso", "grupo")
    assert result["cn_ponderado"] == pytest.approx((60 + 78) / 2, abs=0.5)
    assert diagnostics.metrics["cobertura_uso_suelo_pct"] > 99


def test_weighted_cn_reports_unmatched_classes(tmp_path):
    landuse = gpd.GeoDataFrame({"uso": ["Bosque", "Marte"],
                                "geometry": [box(-103.10, 24.90, -103.00, 25.10),
                                             box(-103.00, 24.90, -102.90, 25.10)]}, crs=4326)
    soil = gpd.GeoDataFrame({"grupo": ["C"], "geometry": [box(-103.2, 24.8, -102.8, 25.2)]}, crs=4326)
    landuse.to_file(tmp_path / "u.geojson", driver="GeoJSON")
    soil.to_file(tmp_path / "s.geojson", driver="GeoJSON")
    result, diagnostics = cn_overlay.weighted_cn(BASIN, tmp_path / "u.geojson",
                                                 tmp_path / "s.geojson", "uso", "grupo")
    assert result["cn_ponderado"] == pytest.approx(73, abs=0.1)
    assert any("sin CN" in w for w in diagnostics.warnings)
