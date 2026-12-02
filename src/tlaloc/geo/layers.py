"""Carga y validación de capas geográficas (vectoriales y ráster) aportadas por el usuario."""
from pathlib import Path

import geopandas as gpd
import rasterio
from pyproj import CRS, Transformer
from rasterio.warp import Resampling, calculate_default_transform, reproject

VECTOR_EXTENSIONS = {".shp", ".geojson", ".json", ".gpkg", ".zip", ".kml"}
RASTER_EXTENSIONS = {".tif", ".tiff"}


class LayerError(ValueError):
    """Capa inválida o no soportada."""


def layer_kind(path):
    suffix = Path(path).suffix.lower()
    if suffix in VECTOR_EXTENSIONS:
        return "vector"
    if suffix in RASTER_EXTENSIONS:
        return "raster"
    raise LayerError(f"Formato no soportado: {suffix or 'sin extensión'}")


def read_vector(path):
    try:
        frame = gpd.read_file(path)
    except Exception as exc:
        raise LayerError(f"No se pudo leer la capa vectorial: {exc}") from exc
    if frame.empty:
        raise LayerError("La capa vectorial no tiene geometrías")
    if frame.crs is None:
        raise LayerError("La capa no define sistema de coordenadas (CRS); agregue el .prj")
    return frame


def utm_crs_from_lonlat(lon, lat):
    zone = int((lon + 180) // 6) + 1
    return CRS.from_epsg((32600 if lat >= 0 else 32700) + zone)


def describe_vector(path):
    frame = read_vector(path)
    bounds = frame.to_crs(4326).total_bounds
    invalid = int((~frame.geometry.is_valid).sum())
    return {
        "tipo": "vector",
        "crs": frame.crs.to_string(),
        "geometria": sorted(frame.geom_type.unique().tolist()),
        "elementos": int(len(frame)),
        "campos": [c for c in frame.columns if c != "geometry"],
        "extension_wgs84": [float(b) for b in bounds],
        "geometrias_invalidas": invalid,
    }


def describe_raster(path):
    try:
        with rasterio.open(path) as src:
            if src.crs is None:
                raise LayerError("El ráster no define sistema de coordenadas (CRS)")
            transformer = Transformer.from_crs(src.crs, 4326, always_xy=True)
            west, south = transformer.transform(src.bounds.left, src.bounds.bottom)
            east, north = transformer.transform(src.bounds.right, src.bounds.top)
            return {
                "tipo": "raster",
                "crs": src.crs.to_string(),
                "geografico": bool(src.crs.is_geographic),
                "ancho": src.width,
                "alto": src.height,
                "bandas": src.count,
                "resolucion": [abs(src.res[0]), abs(src.res[1])],
                "nodata": src.nodata,
                "extension_wgs84": [west, south, east, north],
            }
    except rasterio.errors.RasterioIOError as exc:
        raise LayerError(f"No se pudo leer el ráster: {exc}") from exc


def describe_layer(path):
    return describe_vector(path) if layer_kind(path) == "vector" else describe_raster(path)


def ensure_projected_dem(src_path, dst_path):
    """Devuelve un DEM en CRS proyectado (UTM). Reproyecta si el original es geográfico."""
    with rasterio.open(src_path) as src:
        if src.crs is None:
            raise LayerError("El DEM no define CRS")
        if not src.crs.is_geographic:
            return Path(src_path), False
        center_lon = (src.bounds.left + src.bounds.right) / 2
        center_lat = (src.bounds.top + src.bounds.bottom) / 2
        target = utm_crs_from_lonlat(center_lon, center_lat)
        transform, width, height = calculate_default_transform(
            src.crs, target, src.width, src.height, *src.bounds)
        meta = src.meta.copy()
        nodata = src.nodata if src.nodata is not None else -9999.0
        meta.update(crs=target, transform=transform, width=width, height=height,
                    nodata=nodata, dtype="float32")
        with rasterio.open(dst_path, "w", **meta) as dst:
            reproject(
                source=rasterio.band(src, 1), destination=rasterio.band(dst, 1),
                src_transform=src.transform, src_crs=src.crs, src_nodata=src.nodata,
                dst_transform=transform, dst_crs=target, dst_nodata=nodata,
                resampling=Resampling.bilinear)
    return Path(dst_path), True
