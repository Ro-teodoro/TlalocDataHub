"""API REST de los módulos hidrológicos y los estudios."""
import functools
import math
import re
from collections import OrderedDict

import numpy as np
import pandas as pd
import requests
from flask import Blueprint, Response, jsonify, request
from pyproj import Transformer
from shapely.geometry import mapping, shape
from shapely.ops import transform as shp_transform

from ..geo import cn_overlay, spatial, watershed
from ..geo.layers import LayerError, read_vector, utm_crs_from_lonlat
from ..hydrology import climate, precipitation as prec, runoff
from ..series import annual_maxima
from ..stats import Diagnostics, REPORT_FORMATS, build_report
from ..studies.store import LAYER_ROLES, StudyError, StudyStore

MAX_BOOTSTRAP = 1000
CONFIDENCE_LEVELS = {0.90, 0.95, 0.99}
ALPHA_LEVELS = {0.01, 0.05, 0.10}


def to_jsonable(value):
    """Convierte numpy/pandas y no finitos (NaN/inf) a JSON válido."""
    if isinstance(value, dict):
        return {str(k): to_jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [to_jsonable(v) for v in value]
    if isinstance(value, np.ndarray):
        return to_jsonable(value.tolist())
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.bool_,)):
        return bool(value)
    if isinstance(value, (float, np.floating)):
        value = float(value)
        return value if math.isfinite(value) else None
    if isinstance(value, (pd.Timestamp,)):
        return value.isoformat()
    return value


def _float(args, name, default=None, minimum=None, maximum=None):
    raw = args.get(name)
    if raw in (None, ""):
        return default
    try:
        value = float(raw)
    except ValueError:
        raise ValueError(f"Parámetro '{name}' inválido")
    if not math.isfinite(value) or (minimum is not None and value < minimum) \
            or (maximum is not None and value > maximum):
        raise ValueError(f"Parámetro '{name}' fuera de rango")
    return value


def _float_list(args, name, default):
    raw = args.get(name)
    if not raw:
        return list(default)
    try:
        values = sorted({float(v) for v in raw.split(",") if v.strip()})
    except ValueError:
        raise ValueError(f"Parámetro '{name}' inválido")
    if not values or any(v <= 1 for v in values) and name == "tr":
        raise ValueError(f"Parámetro '{name}' inválido (Tr debe ser > 1)")
    return values


def _choice(args, name, options, default):
    value = args.get(name, default)
    if value not in options:
        raise ValueError(f"Parámetro '{name}' debe ser uno de: {', '.join(map(str, options))}")
    return value


def _error(message, status):
    return jsonify({"error": message}), status


def handle_errors(view):
    @functools.wraps(view)
    def wrapper(*args, **kwargs):
        try:
            return view(*args, **kwargs)
        except (ValueError, LayerError, StudyError) as exc:
            return _error(str(exc), 400)
        except KeyError as exc:
            return _error(f"No encontrado: {exc.args[0] if exc.args else ''}", 404)
        except LookupError as exc:
            return _error(str(exc), 404)
        except requests.RequestException as exc:
            return _error(f"No se pudo descargar la fuente: {exc}", 502)
    return wrapper


class _Cache:
    def __init__(self, size=48):
        self.size = size
        self.items = OrderedDict()

    def get_or_compute(self, key, compute):
        if key in self.items:
            self.items.move_to_end(key)
            return self.items[key]
        value = compute()
        self.items[key] = value
        if len(self.items) > self.size:
            self.items.popitem(last=False)
        return value


def _report_response(report, output_format, filename):
    if output_format not in REPORT_FORMATS:
        raise ValueError("Formato no válido (txt, json o xlsx)")
    render, mimetype = REPORT_FORMATS[output_format]
    return Response(
        render(report), mimetype=mimetype,
        headers={"Content-Disposition": f'attachment; filename="{filename}.{output_format}"'})


def _safe_name(text):
    return re.sub(r"[^A-Za-z0-9_-]+", "_", str(text))[:60] or "reporte"


def create_blueprints(get_station_frame, stations, store: StudyStore):
    hydro = Blueprint("hydro", __name__, url_prefix="/api/hydro")
    studies = Blueprint("studies", __name__, url_prefix="/api/studies")
    cache = _Cache()

    # ---------------- Módulos por estación -----------------------------------

    def run_extremes(station, frame, args, extra_tr=()):
        confidence = _float(args, "confianza", 0.95)
        alpha = _float(args, "alfa", 0.05)
        if confidence not in CONFIDENCE_LEVELS:
            raise ValueError("Parámetro 'confianza' debe ser 0.90, 0.95 o 0.99")
        if alpha not in ALPHA_LEVELS:
            raise ValueError("Parámetro 'alfa' debe ser 0.01, 0.05 o 0.10")
        periods = sorted(set(_float_list(args, "tr", prec.DEFAULT_RETURN_PERIODS)) | set(extra_tr))
        bootstrap = int(_float(args, "bootstrap", 200, 50, MAX_BOOTSTRAP))
        names = args.get("distribuciones")
        distributions = None
        if names:
            distributions = [n for n in names.split(",") if n in prec.DISTRIBUTIONS]
            if not distributions:
                raise ValueError("Ninguna distribución válida en 'distribuciones'")
        factor = _float(args, "factor24h", prec.HERSHFIELD_24H_FACTOR, 1.0, 1.5)
        key = ("extremos", station["clave"], tuple(periods), bootstrap, tuple(distributions or ()),
               confidence, alpha, factor)
        return cache.get_or_compute(key, lambda: prec.extreme_precipitation(
            frame, periods, alpha, confidence, bootstrap, distributions, factor))

    def module_normales(station, frame, args):
        result = {"normales": climate.monthly_normals(frame)}
        diag = Diagnostics()
        from ..series import data_quality_diagnostics
        for field, label in (("precip", "Precipitación"), ("tmax", "Tmáx"), ("tmin", "Tmín")):
            diag.merge(data_quality_diagnostics(frame[field], label))
        return result, diag, {}

    def module_eto(station, frame, args):
        kp = _float(args, "kp", 0.7, 0.3, 1.2)
        result, diag = climate.eto_analysis(frame, station["lat"], kp)
        return result, diag, {"ETo anual media (mm)": sum(n["eto_mm"] or 0 for n in result["normales"])}

    def module_aridez(station, frame, args):
        result, diag = climate.aridity_analysis(frame, station["lat"])
        summary = {} if not result["disponible"] else {
            "Índice UNEP (P/ETo)": result["indice_unep"], "Clase": result["clase_unep"],
            "De Martonne": result["de_martonne"]}
        return result, diag, summary

    def module_spi(station, frame, args):
        scales = [int(s) for s in _float_list(args, "escalas", (1, 3, 6, 12))
                  if 1 <= s <= 48]
        if not scales:
            raise ValueError("Escalas inválidas (1-48 meses)")
        result, diag = climate.spi_analysis(frame["precip"], scales)
        return result, diag, {"Escalas (meses)": scales}

    def module_balance(station, frame, args):
        capacity = _float(args, "capacidad", 100.0, 10, 1000)
        result, diag = climate.water_balance(frame, station["lat"], capacity)
        summary = {} if not result["disponible"] else {
            f"{k} anual (mm)": v for k, v in result["anual"].items()}
        return result, diag, summary

    def module_extremos(station, frame, args):
        result, diag = run_extremes(station, frame, args)
        summary = {}
        if result.get("disponible"):
            chosen = result["distribuciones"][result["elegida"]]
            summary = {"Distribución elegida": chosen["nombre"],
                       "Años analizados": result["anios"]}
            for q in chosen["cuantiles"]:
                summary[f"P24 Tr={q['tr']:g} (mm)"] = q["valor"]
        return result, diag, summary

    def module_idf(station, frame, args):
        method = _choice(args, "metodo", list(prec.IDF_METHODS), "dick_peschke")
        extra = (10,) if method == "bell" else ()
        analysis, diag = run_extremes(station, frame, args, extra)
        if not analysis.get("disponible"):
            return analysis, diag, {}
        diag = _clone_diag(diag, analysis)
        durations = _float_list(args, "duraciones", (5, 10, 15, 30, 60, 120, 180, 360, 720, 1440))
        idf = prec.idf_curves(
            analysis, durations, method, i1_id=_float(args, "i1id", 11.0, 2, 20),
            p60_ratio=_float(args, "razon60", 0.4, 0.2, 0.7))
        diag.assumptions.append(idf["nota"])
        diag.assumptions.append(
            f"La lámina de 24 h se multiplica por {analysis['factor_24h']:g} (Hershfield, 1961) "
            "para convertir el máximo diario en máximo de 24 h.")
        diag.warn("Las curvas IDF se derivan de la lámina de 24 h con relaciones empíricas; "
                  "no sustituyen un análisis con registros pluviográficos subdiarios.")
        return {"idf": idf, "extremos": {k: analysis[k] for k in
                                          ("anios", "elegida", "motivo_seleccion", "factor_24h")}}, diag, {
            "Método IDF": idf["metodo"], "Distribución": analysis["elegida"]}

    def module_diseno(station, frame, args):
        tr = _float(args, "tr_diseno", 100.0, 1.01)
        method = _choice(args, "metodo", list(prec.IDF_METHODS), "dick_peschke")
        study = _study_from_args(args)
        morph = (study or {}).get("resultados", {}).get("cuenca", {})
        tc_params = morph.get("parametros_tc", {})
        area = _float(args, "area_km2", tc_params.get("area_km2"), 0.001)
        length = _float(args, "longitud_km", tc_params.get("longitud_km"), 0.001)
        slope = _float(args, "pendiente", tc_params.get("pendiente"), 1e-5, 2)
        cn_study = (study or {}).get("resultados", {}).get("cn", {}).get("cn_ponderado")
        cn = _float(args, "cn", cn_study, 30, 100)
        if area is None or cn is None:
            raise ValueError("Se requieren area_km2 y cn (o un estudio con cuenca y CN calculados)")
        tc_methods = None
        tc = _float(args, "tc_min", None, 1)
        if tc is None:
            if length is None or slope is None:
                raise ValueError("Indique tc_min o bien longitud_km y pendiente")
            tc_methods = runoff.concentration_times(
                area, length, slope, cn, tc_params.get("desnivel_m"), tc_params.get("altura_media_m"))
            method_tc = _choice(args, "tc_metodo", [m["clave"] for m in tc_methods], "temez")
            tc = next(m["tc_min"] for m in tc_methods if m["clave"] == method_tc)
        analysis, diag = run_extremes(station, frame, args, (tr, 10) if method == "bell" else (tr,))
        if not analysis.get("disponible"):
            return analysis, diag, {}
        diag = _clone_diag(diag, analysis)
        design, flood_diag = runoff.design_flood(
            analysis, tr, area, cn, tc, _float(args, "c", None, 0.01, 1.0), method,
            duration_min=_float(args, "duracion_min", None, 5), dt_min=_float(args, "dt_min", None, 1),
            peak_fraction=_float(args, "pico", 0.5, 0, 1),
            shape=_choice(args, "hu", ("curvilineo", "triangular"), "curvilineo"),
            amc=_choice(args, "amc", ("I", "II", "III"), "II"),
            i1_id=_float(args, "i1id", 11.0, 2, 20), p60_ratio=_float(args, "razon60", 0.4, 0.2, 0.7))
        diag.merge(flood_diag)
        design["tc_metodos"] = tc_methods
        return design, diag, {
            "Tr (años)": tr, "Área (km²)": area, "CN": design["cn"], "tc (min)": tc,
            "Gasto pico SCS (m³/s)": design["hidrograma"]["pico_m3s"],
            **({"Gasto pico racional (m³/s)": design["racional"]["pico_m3s"]}
               if design["racional"] else {})}

    MODULES = {
        "normales": ("Normales climatológicas", module_normales),
        "eto": ("Evapotranspiración de referencia", module_eto),
        "aridez": ("Índices de aridez", module_aridez),
        "spi": ("Índice de precipitación estandarizado (SPI)", module_spi),
        "balance": ("Balance hídrico climático", module_balance),
        "extremos": ("Precipitación máxima y periodos de retorno", module_extremos),
        "idf": ("Curvas intensidad-duración-frecuencia", module_idf),
        "diseno": ("Gasto y hidrograma de diseño", module_diseno),
    }

    def _clone_diag(diag, analysis=None):
        """Copia el diagnóstico; con `analysis` conserva solo lo de la distribución elegida."""
        clone = Diagnostics()
        clone.merge(diag)
        if analysis and analysis.get("disponible"):
            others = [d["nombre"] for k, d in analysis["distribuciones"].items()
                      if k != analysis["elegida"] and "error" not in d]
            clone.intervals = [i for i in clone.intervals
                               if not any(i.name.startswith(f"{n}: ") for n in others)]
            clone.tests = [t for t in clone.tests
                           if not any(t.name.endswith(f"— {n}") for n in others)]
        return clone

    def _study_from_args(args):
        study_id = args.get("estudio")
        return store.get(study_id) if study_id else None

    def compute(module, clave, args):
        station, frame = get_station_frame(clave)
        title, runner = MODULES[module]
        study_stamp = None
        if args.get("estudio"):
            # Si cambian cuenca/CN del estudio, el resultado en caché deja de ser válido
            study_stamp = store._file(args["estudio"]).stat().st_mtime_ns
        key = (module, clave, tuple(sorted(args.items())), study_stamp)
        result, diag, summary = cache.get_or_compute(key, lambda: runner(station, frame, args))
        return station, title, result, diag, summary

    @hydro.route("/<module>/<clave>")
    @handle_errors
    def run_module(module, clave):
        if module not in MODULES:
            return _error("Módulo no encontrado", 404)
        station, title, result, diag, summary = compute(module, clave, request.args.to_dict())
        return jsonify(to_jsonable({
            "modulo": module, "titulo": title,
            "estacion": {k: station[k] for k in ("clave", "nombre", "estado", "lat", "lon", "altitud")},
            "resultado": result, "diagnostico": diag.to_dict()}))

    @hydro.route("/<module>/<clave>/report")
    @handle_errors
    def module_report(module, clave):
        if module not in MODULES:
            return _error("Módulo no encontrado", 404)
        args = request.args.to_dict()
        output_format = args.pop("formato", "txt")
        station, title, result, diag, summary = compute(module, clave, args)
        report = build_report(
            title, module,
            {"Estación": f"{station['clave']} · {station['nombre']}", "Estado": station["estado"],
             "Latitud": station["lat"], "Longitud": station["lon"],
             "Parámetros": ", ".join(f"{k}={v}" for k, v in sorted(args.items())) or "por defecto"},
            diag, to_jsonable(summary))
        return _report_response(to_jsonable(report), output_format,
                                f"{module}_{_safe_name(clave)}_validez")

    @hydro.route("/tc")
    @handle_errors
    def concentration_time():
        args = request.args
        area = _float(args, "area_km2", None, 0.001)
        length = _float(args, "longitud_km", None, 0.001)
        slope = _float(args, "pendiente", None, 1e-5, 2)
        cn = _float(args, "cn", 75.0, 30, 100)
        if None in (area, length, slope):
            raise ValueError("Se requieren area_km2, longitud_km y pendiente")
        return jsonify(to_jsonable({"metodos": runoff.concentration_times(
            area, length, slope, cn, _float(args, "desnivel_m", None, 0.1),
            _float(args, "altura_media_m", None, 0.1))}))

    # ---------------- Estudios ----------------------------------------------

    @studies.route("", methods=["GET"])
    def list_studies():
        return jsonify({"estudios": store.list(), "roles": LAYER_ROLES})

    @studies.route("", methods=["POST"])
    @handle_errors
    def create_study():
        body = request.get_json(silent=True) or {}
        return jsonify(store.create(body.get("nombre"), body.get("estacion"))), 201

    @studies.route("/<study_id>", methods=["GET"])
    @handle_errors
    def get_study(study_id):
        return jsonify(to_jsonable(store.get(study_id)))

    @studies.route("/<study_id>", methods=["DELETE"])
    @handle_errors
    def delete_study(study_id):
        store.delete(study_id)
        return jsonify({"ok": True})

    @studies.route("/<study_id>/layers", methods=["POST"])
    @handle_errors
    def upload_layer(study_id):
        role = request.form.get("rol", "")
        file = request.files.get("archivo")
        if not file or not file.filename:
            raise ValueError("Falta el archivo de la capa")
        info = store.add_layer(study_id, role, file.filename, file.stream)
        return jsonify(to_jsonable(info)), 201

    @studies.route("/<study_id>/layers/<role>", methods=["DELETE"])
    @handle_errors
    def delete_layer(study_id, role):
        store.remove_layer(study_id, role)
        return jsonify({"ok": True})

    @studies.route("/<study_id>/layers/<role>/geojson")
    @handle_errors
    def layer_geojson(study_id, role):
        study = store.get(study_id)
        info = study["capas"].get(role)
        if not info or info["tipo"] != "vector":
            raise KeyError(role)
        frame = read_vector(store.layer_path(study_id, role)).to_crs(4326)
        if len(frame) > 3000:
            raise ValueError("La capa tiene demasiados elementos para previsualizar (> 3000)")
        frame["geometry"] = frame.geometry.simplify(0.0005, preserve_topology=True)
        return Response(frame.to_json(), mimetype="application/geo+json")

    def _store_result(study_id, key, result, diag, context, summary=None):
        payload = {**result, "diagnostico": diag.to_dict(), "contexto": context,
                   "resumen": summary or {}}
        if key == "cuenca":
            # Una cuenca nueva invalida lo calculado sobre la anterior
            study = store.get(study_id)
            for stale in ("cn", "areal"):
                study["resultados"].pop(stale, None)
            store.save(study)
        store.set_result(study_id, key, to_jsonable(payload))
        return payload

    @studies.route("/<study_id>/basin", methods=["POST"])
    @handle_errors
    def delineate(study_id):
        body = request.get_json(silent=True) or {}
        try:
            lon, lat = float(body["lon"]), float(body["lat"])
        except (KeyError, TypeError, ValueError):
            raise ValueError("Indique lon y lat del punto de salida")
        if not (-180 <= lon <= 180 and -90 <= lat <= 90):
            raise ValueError("Coordenadas fuera de rango")
        threshold = float(body.get("umbral_km2") or 0.5)
        if threshold <= 0:
            raise ValueError("El umbral debe ser positivo")
        try:
            dem_path = store.layer_path(study_id, "dem")
        except KeyError:
            raise ValueError("Cargue primero un DEM (rol 'dem')")
        result, diag = watershed.delineate_basin(
            dem_path, (lon, lat), store.work_dir(study_id), threshold)
        payload = _store_result(
            study_id, "cuenca", result, diag,
            {"Punto de salida (lon, lat)": f"{lon:.5f}, {lat:.5f}", "Umbral de red (km²)": threshold,
                   "Capa": store.get(study_id)["capas"]["dem"]["original"]},
            {k: v for k, v in result["morfometria"].items()})
        return jsonify(to_jsonable(payload))

    @studies.route("/<study_id>/basin-from-layer", methods=["POST"])
    @handle_errors
    def basin_from_layer(study_id):
        try:
            frame = read_vector(store.layer_path(study_id, "limite"))
        except KeyError:
            raise ValueError("Cargue primero una capa de límite (rol 'limite')")
        wgs = frame.to_crs(4326)
        geometry = wgs.geometry.make_valid().union_all()
        if geometry.geom_type not in ("Polygon", "MultiPolygon"):
            raise ValueError("La capa de límite debe contener polígonos")
        centroid = geometry.centroid
        utm = utm_crs_from_lonlat(centroid.x, centroid.y)
        projected = shp_transform(Transformer.from_crs(4326, utm, always_xy=True).transform, geometry)
        area_km2, perimeter_km = projected.area / 1e6, projected.length / 1000
        diag = Diagnostics()
        diag.warn("Límite aportado por el usuario: solo se calculan área y perímetro; la longitud "
                  "de cauce, pendiente y tc deben proporcionarse manualmente.")
        if geometry.geom_type == "MultiPolygon":
            diag.warn("El límite tiene varios polígonos; se tratan como una sola cuenca.")
        result = {
            "morfometria": {
                "area_km2": area_km2, "perimetro_km": perimeter_km,
                "indice_compacidad_gravelius": 0.28 * perimeter_km / math.sqrt(area_km2),
                "relacion_circularidad": 4 * math.pi * area_km2 / perimeter_km ** 2},
            "cuenca": {"type": "Feature", "properties": {"area_km2": area_km2},
                       "geometry": mapping(geometry)},
            "parametros_tc": {"area_km2": area_km2},
        }
        payload = _store_result(study_id, "cuenca", result, diag, {"Origen": "Capa de límite del usuario"},
                                result["morfometria"])
        return jsonify(to_jsonable(payload))

    def _basin(study_id):
        study = store.get(study_id)
        basin = study["resultados"].get("cuenca")
        if not basin:
            raise ValueError("Primero delimite la cuenca o cargue su límite")
        return study, basin

    @studies.route("/<study_id>/cn", methods=["POST"])
    @handle_errors
    def compute_cn(study_id):
        study, basin = _basin(study_id)
        body = request.get_json(silent=True) or {}
        for role in ("uso_suelo", "suelo"):
            if role not in study["capas"]:
                raise ValueError(f"Cargue la capa '{role}'")
        landuse_field, soil_field = body.get("campo_uso"), body.get("campo_suelo")
        if not landuse_field or not soil_field:
            raise ValueError("Indique campo_uso y campo_suelo")
        result, diag = cn_overlay.weighted_cn(
            basin["cuenca"], store.layer_path(study_id, "uso_suelo"),
            store.layer_path(study_id, "suelo"), landuse_field, soil_field, body.get("tabla_cn"))
        payload = _store_result(
            study_id, "cn", result, diag,
            {"Campo de uso": landuse_field, "Campo de suelo": soil_field,
             "Tabla CN": "personalizada" if body.get("tabla_cn") else "TR-55 por defecto"},
            {"CN ponderado (AMC II)": result["cn_ponderado"]})
        return jsonify(to_jsonable(payload))

    def _station_variable(frame, variable):
        precip = frame["precip"]
        if variable == "max24h":
            maxima, _ = annual_maxima(precip)
            return (float(maxima.mean()), len(maxima)) if len(maxima) >= 10 else (None, len(maxima))
        completeness_years = climate._annual_total(precip)
        return ((float(completeness_years.mean()), len(completeness_years))
                if len(completeness_years) >= 10 else (None, len(completeness_years)))

    @studies.route("/<study_id>/areal", methods=["POST"])
    @handle_errors
    def compute_areal(study_id):
        study, basin = _basin(study_id)
        body = request.get_json(silent=True) or {}
        variable = body.get("variable", "precip_anual")
        if variable not in ("precip_anual", "max24h"):
            raise ValueError("Variable inválida (precip_anual o max24h)")
        radius = float(body.get("radio_km") or 60)
        limit = int(body.get("max_estaciones") or 12)
        if not (1 <= radius <= 300 and 3 <= limit <= 40):
            raise ValueError("radio_km (1-300) o max_estaciones (3-40) fuera de rango")
        centroid = shape(basin["cuenca"]["geometry"]).centroid
        candidates = []
        for station in stations:
            distance = _haversine(centroid.y, centroid.x, station["lat"], station["lon"])
            if distance <= radius:
                candidates.append((0 if station["situacion"] == "OPERANDO" else 1, distance, station))
        candidates.sort(key=lambda item: (item[0], item[1]))

        diag_notes, selected = Diagnostics(), []
        for _, distance, station in candidates:
            if len(selected) >= limit:
                break
            try:
                _, frame = get_station_frame(station["clave"])
            except (LookupError, requests.RequestException):
                diag_notes.warn(f"Estación {station['clave']} omitida: no se pudo obtener su serie.")
                continue
            value, years = _station_variable(frame, variable)
            if value is None:
                diag_notes.warn(f"Estación {station['clave']} omitida: {years} años completos (< 10).")
                continue
            selected.append({"clave": station["clave"], "nombre": station["nombre"],
                             "lon": station["lon"], "lat": station["lat"], "valor": value,
                             "anios": years, "distancia_km": distance})
        if len(selected) < 2:
            raise ValueError("Menos de 2 estaciones con serie suficiente en el radio indicado; "
                             "aumente radio_km")
        label = "Precipitación anual media (mm)" if variable == "precip_anual" else \
            "Precipitación máxima 24 h media anual (mm)"
        result, diag = spatial.areal_mean(basin["cuenca"], selected, "mm")
        diag.merge(diag_notes)
        diag.metrics["criterio_estaciones"] = (
            f"≥ 10 años completos, radio {radius:g} km, máx. {limit} estaciones")
        result["variable"] = label
        payload = _store_result(
            study_id, "areal", result, diag,
            {"Variable": label, "Radio de búsqueda (km)": radius,
             "Estaciones usadas": len(selected)},
            {"Valor areal recomendado (mm)": result["metodos"][result["metodo_recomendado"]]["valor"],
             "Método recomendado": result["metodos"][result["metodo_recomendado"]]["nombre"]})
        return jsonify(to_jsonable(payload))

    @studies.route("/<study_id>/<what>/report")
    @handle_errors
    def study_report(study_id, what):
        if what not in ("cuenca", "cn", "areal"):
            return _error("Reporte no disponible", 404)
        study = store.get(study_id)
        data = study["resultados"].get(what)
        if not data:
            raise KeyError(what)
        titles = {"cuenca": "Delimitación y morfometría de cuenca", "cn": "Número de curva ponderado",
                  "areal": "Precipitación areal e interpolación espacial"}
        report = build_report(
            titles[what], what, {"Estudio": study["nombre"], **data["contexto"]},
            data["diagnostico"], data["resumen"])
        output_format = request.args.get("formato", "txt")
        return _report_response(report, output_format, f"{what}_{_safe_name(study['nombre'])}_validez")

    return hydro, studies


def _haversine(lat1, lon1, lat2, lon2):
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((phi2 - phi1) / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * \
        math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 6371.0 * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
