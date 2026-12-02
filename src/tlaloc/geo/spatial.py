"""Precipitación areal: Thiessen, IDW y Kriging con validación cruzada leave-one-out."""
import math
import warnings

import numpy as np
from pyproj import Transformer
from shapely.geometry import MultiPoint, Point, shape
from shapely.ops import transform as shp_transform, voronoi_diagram
from shapely.prepared import prep

from ..stats import Diagnostics
from ..stats.tests import regression_metrics
from .layers import utm_crs_from_lonlat


def _project(basin_geojson, stations):
    geometry = shape(basin_geojson["geometry"] if "geometry" in basin_geojson else basin_geojson)
    centroid = geometry.centroid
    crs = utm_crs_from_lonlat(centroid.x, centroid.y)
    transformer = Transformer.from_crs(4326, crs, always_xy=True)
    basin = shp_transform(transformer.transform, geometry)
    xs, ys = transformer.transform([s["lon"] for s in stations], [s["lat"] for s in stations])
    return basin, np.array(xs), np.array(ys), np.array([float(s["valor"]) for s in stations])


def thiessen_weights(basin, xs, ys):
    """Polígonos de Thiessen recortados a la cuenca. Devuelve pesos por estación."""
    points = MultiPoint(list(zip(xs, ys)))
    envelope = basin.buffer(max(basin.bounds[2] - basin.bounds[0],
                                basin.bounds[3] - basin.bounds[1]) * 5)
    cells = voronoi_diagram(points, envelope=envelope)
    weights = np.zeros(len(xs))
    polygons = [None] * len(xs)
    for cell in cells.geoms:
        for index, (x, y) in enumerate(zip(xs, ys)):
            if cell.contains(Point(x, y)) or cell.touches(Point(x, y)):
                clipped = cell.intersection(basin)
                weights[index] = clipped.area
                polygons[index] = clipped
                break
    total = weights.sum()
    return (weights / total if total else weights), polygons


def idw_predict(xs, ys, values, target_x, target_y, power=2.0):
    dx = target_x[:, None] - xs[None, :]
    dy = target_y[:, None] - ys[None, :]
    distance = np.hypot(dx, dy)
    exact = distance < 1e-6
    distance = np.where(exact, 1.0, distance)
    weights = 1.0 / distance ** power
    prediction = (weights * values[None, :]).sum(axis=1) / weights.sum(axis=1)
    rows = exact.any(axis=1)
    prediction[rows] = values[exact[rows].argmax(axis=1)]
    return prediction


def _grid_in_basin(basin, cells=2500):
    minx, miny, maxx, maxy = basin.bounds
    step = math.sqrt(basin.area / cells)
    gx = np.arange(minx + step / 2, maxx, step)
    gy = np.arange(miny + step / 2, maxy, step)
    mesh_x, mesh_y = np.meshgrid(gx, gy)
    prepared = prep(basin)
    inside = np.array([prepared.contains(Point(x, y))
                       for x, y in zip(mesh_x.ravel(), mesh_y.ravel())])
    return mesh_x.ravel()[inside], mesh_y.ravel()[inside]


def _loo_idw(xs, ys, values, power):
    predictions = []
    for i in range(len(xs)):
        mask = np.arange(len(xs)) != i
        predictions.append(idw_predict(xs[mask], ys[mask], values[mask],
                                       xs[i:i + 1], ys[i:i + 1], power)[0])
    return np.array(predictions)


def _kriging_models(xs, ys, values, model, target_x=None, target_y=None):
    from pykrige.ok import OrdinaryKriging
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        kriging = OrdinaryKriging(xs, ys, values, variogram_model=model, nlags=6,
                                  enable_plotting=False, verbose=False)
        if target_x is None:
            return kriging, None, None
        z, variance = kriging.execute("points", target_x, target_y)
    return kriging, np.asarray(z), np.asarray(variance)


def _loo_kriging(xs, ys, values, model):
    predictions = []
    for i in range(len(xs)):
        mask = np.arange(len(xs)) != i
        _, z, _ = _kriging_models(xs[mask], ys[mask], values[mask], model, xs[i:i + 1], ys[i:i + 1])
        predictions.append(float(z[0]))
    return np.array(predictions)


def areal_mean(basin_geojson, stations, unit="mm", methods=("thiessen", "idw", "kriging")):
    """Valor medio sobre la cuenca por varios métodos y validación cruzada.

    `stations`: lista de dicts con lon, lat, valor (y opcionalmente clave/nombre).
    """
    diagnostics = Diagnostics()
    n = len(stations)
    if n < 2:
        raise ValueError("Se requieren al menos 2 estaciones con datos")
    basin, xs, ys, values = _project(basin_geojson, stations)
    diagnostics.metrics.update({"estaciones": n, "area_cuenca_km2": basin.area / 1e6})
    diagnostics.assumptions += [
        "El campo es espacialmente continuo; las estaciones son representativas del terreno.",
        "No se considera el efecto orográfico (altitud) en la interpolación.",
    ]
    if n < 5:
        diagnostics.warn(f"Solo {n} estaciones: la validación cruzada y el kriging son poco confiables.")

    inside = [i for i in range(n) if basin.contains(Point(xs[i], ys[i]))]
    diagnostics.metrics["estaciones_dentro_cuenca"] = len(inside)
    nearest = min(basin.distance(Point(x, y)) for x, y in zip(xs, ys)) / 1000
    if not inside:
        diagnostics.warn(f"Ninguna estación está dentro de la cuenca (la más cercana a {nearest:.1f} km): "
                         "el valor areal es una extrapolación.")

    gx, gy = _grid_in_basin(basin)
    if not len(gx):
        raise ValueError("La cuenca es demasiado pequeña para interpolar")
    results, cv_table = {}, {}

    if "thiessen" in methods:
        weights, _ = thiessen_weights(basin, xs, ys)
        results["thiessen"] = {
            "nombre": "Polígonos de Thiessen",
            "valor": float((weights * values).sum()),
            "pesos": [{"estacion": stations[i].get("clave", str(i)),
                       "nombre": stations[i].get("nombre", ""),
                       "peso": float(weights[i])} for i in range(n)],
        }
        # LOO de Thiessen = valor de la estación vecina más cercana
        loo = []
        for i in range(n):
            others = [j for j in range(n) if j != i]
            nearest_j = min(others, key=lambda j: math.hypot(xs[i] - xs[j], ys[i] - ys[j]))
            loo.append(values[nearest_j])
        cv_table["thiessen"] = regression_metrics(values, loo)

    if "idw" in methods and n >= 3:
        best_power, best_rmse = 2.0, None
        for power in (1.0, 1.5, 2.0, 3.0, 4.0):
            metrics = regression_metrics(values, _loo_idw(xs, ys, values, power))
            if metrics["rmse"] is not None and (best_rmse is None or metrics["rmse"] < best_rmse):
                best_power, best_rmse = power, metrics["rmse"]
        prediction = idw_predict(xs, ys, values, gx, gy, best_power)
        results["idw"] = {
            "nombre": f"IDW (potencia {best_power:g}, óptima por validación cruzada)",
            "valor": float(prediction.mean()),
            "potencia": best_power,
        }
        cv_table["idw"] = regression_metrics(values, _loo_idw(xs, ys, values, best_power))

    if "kriging" in methods:
        if n < 6:
            diagnostics.warn("Kriging omitido: se requieren ≥ 6 estaciones para ajustar un variograma.")
        else:
            best = None
            for model in ("spherical", "exponential", "gaussian"):
                try:
                    loo = _loo_kriging(xs, ys, values, model)
                except Exception:
                    continue
                metrics = regression_metrics(values, loo)
                if metrics["rmse"] is not None and (best is None or metrics["rmse"] < best[1]["rmse"]):
                    best = (model, metrics)
            if best is None:
                diagnostics.warn("No se pudo ajustar un variograma estable a estas estaciones.")
            else:
                model, metrics = best
                kriging, z, variance = _kriging_models(xs, ys, values, model, gx, gy)
                results["kriging"] = {
                    "nombre": f"Kriging ordinario (variograma {model})",
                    "valor": float(np.mean(z)),
                    "desv_kriging_media": float(np.sqrt(np.mean(np.clip(variance, 0, None)))),
                    "variograma": {
                        "modelo": model,
                        "pepita": float(kriging.variogram_model_parameters[2]),
                        "meseta_parcial": float(kriging.variogram_model_parameters[0]),
                        "rango_m": float(kriging.variogram_model_parameters[1]),
                    },
                }
                cv_table["kriging"] = metrics

    if not results:
        raise ValueError("No se pudo calcular ningún método con los datos disponibles")

    ranked = {k: v["rmse"] for k, v in cv_table.items() if v["rmse"] is not None}
    best_method = min(ranked, key=ranked.get) if ranked else next(iter(results))
    diagnostics.metrics["metodo_recomendado"] = results[best_method]["nombre"]
    diagnostics.metrics["validacion_cruzada_loo"] = {
        results[k]["nombre"]: {m: (None if v is None else round(v, 4)) for m, v in metrics.items()}
        for k, metrics in cv_table.items() if k in results}
    spread = [r["valor"] for r in results.values()]
    if len(spread) > 1 and np.mean(spread) != 0:
        relative = (max(spread) - min(spread)) / abs(np.mean(spread))
        diagnostics.metrics["dispersion_entre_metodos_pct"] = round(relative * 100, 1)
        if relative > 0.15:
            diagnostics.warn(f"Los métodos difieren {relative:.0%}: el valor areal es sensible al "
                             "método; use la validación cruzada para decidir.")
    for key, metrics in cv_table.items():
        if key in results and metrics.get("nse") is not None and metrics["nse"] < 0:
            diagnostics.warn(f"{results[key]['nombre']}: NSE de validación cruzada < 0 "
                             "(peor que usar el promedio simple).")
    mean_value = float(np.mean(values))
    return {
        "unidad": unit,
        "metodos": results,
        "validacion_cruzada": cv_table,
        "metodo_recomendado": best_method,
        "promedio_aritmetico": mean_value,
        "estaciones": [{**{k: s.get(k) for k in ("clave", "nombre", "lon", "lat")},
                        "valor": float(values[i]), "dentro": i in inside}
                       for i, s in enumerate(stations)],
    }, diagnostics
