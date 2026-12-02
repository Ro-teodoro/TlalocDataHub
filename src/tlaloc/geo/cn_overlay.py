"""Número de curva ponderado por superposición de uso de suelo y grupo hidrológico."""
import unicodedata

import geopandas as gpd

from ..stats import Diagnostics
from .layers import utm_crs_from_lonlat

# Valores de referencia SCS/TR-55 (condición hidrológica regular). El usuario puede
# reemplazarlos con una tabla propia (clave: uso de suelo normalizado).
DEFAULT_CN_TABLE = {
    "bosque": {"A": 36, "B": 60, "C": 73, "D": 79},
    "matorral": {"A": 35, "B": 56, "C": 70, "D": 77},
    "pastizal": {"A": 49, "B": 69, "C": 79, "D": 84},
    "agricultura": {"A": 67, "B": 78, "C": 85, "D": 89},
    "agricultura de temporal": {"A": 67, "B": 78, "C": 85, "D": 89},
    "agricultura de riego": {"A": 67, "B": 78, "C": 85, "D": 89},
    "urbano": {"A": 77, "B": 85, "C": 90, "D": 92},
    "residencial": {"A": 61, "B": 75, "C": 83, "D": 87},
    "suelo desnudo": {"A": 77, "B": 86, "C": 91, "D": 94},
    "superficie impermeable": {"A": 98, "B": 98, "C": 98, "D": 98},
    "cuerpo de agua": {"A": 100, "B": 100, "C": 100, "D": 100},
}


def normalize(text):
    text = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode()
    return " ".join(text.lower().split())


def weighted_cn(basin_geojson, landuse_path, soil_path, landuse_field, soil_field,
                cn_table=None):
    """CN ponderado de la cuenca. Devuelve (resultado, Diagnostics)."""
    diagnostics = Diagnostics()
    table = {normalize(k): v for k, v in (cn_table or DEFAULT_CN_TABLE).items()}
    basin = gpd.GeoDataFrame(geometry=[_basin_geometry(basin_geojson)], crs=4326)
    utm = utm_crs_from_lonlat(basin.geometry.iloc[0].centroid.x, basin.geometry.iloc[0].centroid.y)
    basin = basin.to_crs(utm)

    landuse = gpd.read_file(landuse_path)
    soil = gpd.read_file(soil_path)
    for name, layer, field in (("uso de suelo", landuse, landuse_field),
                               ("suelo", soil, soil_field)):
        if layer.crs is None:
            raise ValueError(f"La capa de {name} no define CRS")
        if field not in layer.columns:
            raise ValueError(f"El campo '{field}' no existe en la capa de {name}; "
                             f"campos: {[c for c in layer.columns if c != 'geometry']}")
    landuse = landuse[[landuse_field, "geometry"]].to_crs(utm)
    soil = soil[[soil_field, "geometry"]].to_crs(utm)
    landuse["geometry"] = landuse.geometry.make_valid()
    soil["geometry"] = soil.geometry.make_valid()

    clipped_lu = gpd.clip(landuse, basin)
    clipped_soil = gpd.clip(soil, basin)
    basin_area = basin.geometry.area.iloc[0]
    diagnostics.metrics["cobertura_uso_suelo_pct"] = round(
        100 * clipped_lu.geometry.area.sum() / basin_area, 2)
    diagnostics.metrics["cobertura_suelo_pct"] = round(
        100 * clipped_soil.geometry.area.sum() / basin_area, 2)
    for key, label in (("cobertura_uso_suelo_pct", "uso de suelo"),
                       ("cobertura_suelo_pct", "suelo")):
        if diagnostics.metrics[key] < 95:
            diagnostics.warn(f"La capa de {label} cubre solo {diagnostics.metrics[key]} % de la "
                             "cuenca; el CN ponderado se calcula con el área cubierta.")

    overlay = gpd.overlay(clipped_lu, clipped_soil, how="intersection", keep_geom_type=True)
    overlay["area"] = overlay.geometry.area
    overlay = overlay[overlay["area"] > 0]
    if overlay.empty:
        raise ValueError("Las capas no se intersectan dentro de la cuenca")

    rows, matched_area, unmatched = [], 0.0, {}
    weighted_sum = 0.0
    for (use, group), area in overlay.groupby([landuse_field, soil_field])["area"].sum().items():
        group_key = str(group).strip().upper()[:1]
        cn = table.get(normalize(use), {}).get(group_key)
        row = {"uso": str(use), "grupo": group_key, "area_km2": area / 1e6,
               "porcentaje": 100 * area / overlay["area"].sum(), "cn": cn}
        rows.append(row)
        if cn is None:
            unmatched[(str(use), group_key)] = area
        else:
            matched_area += area
            weighted_sum += area * cn
    if matched_area == 0:
        raise ValueError("Ninguna combinación uso/suelo tiene CN en la tabla; revise los nombres "
                         "o proporcione su tabla")
    total_area = overlay["area"].sum()
    if unmatched:
        share = 100 * sum(unmatched.values()) / total_area
        diagnostics.warn(
            f"{share:.1f} % del área tiene combinaciones sin CN en la tabla "
            f"({', '.join(f'{u}/{g}' for u, g in unmatched)}); se excluyen del promedio.")
    diagnostics.metrics["area_con_cn_pct"] = round(100 * matched_area / total_area, 2)
    diagnostics.assumptions += [
        "CN de condición hidrológica regular y humedad antecedente normal (AMC II).",
        "El CN ponderado por área es una aproximación: CN de zonas heterogéneas no es aditivo "
        "estrictamente (use subcuencas si los extremos son muy distintos).",
    ]
    cns = [r["cn"] for r in rows if r["cn"] is not None]
    if cns and max(cns) - min(cns) > 35:
        diagnostics.warn("Rango de CN > 35 dentro de la cuenca: considere dividirla en subcuencas.")
    return {
        "cn_ponderado": weighted_sum / matched_area,
        "detalle": sorted(rows, key=lambda r: -r["area_km2"]),
        "area_total_km2": total_area / 1e6,
    }, diagnostics


def _basin_geometry(basin_geojson):
    from shapely.geometry import shape
    return shape(basin_geojson["geometry"] if "geometry" in basin_geojson else basin_geojson)
