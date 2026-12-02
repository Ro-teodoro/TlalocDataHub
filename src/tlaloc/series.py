"""Series diarias y calidad de datos."""
from datetime import date

import numpy as np
import pandas as pd

from .stats.diagnostics import Diagnostics

FIELDS = ("precip", "evap", "tmax", "tmin")


def rows_to_frame(rows):
    """Convierte las filas parseadas de SMN en un DataFrame diario con NaN en NULO."""
    records = []
    for row in rows:
        try:
            fecha = date.fromisoformat(row["fecha"])
        except (ValueError, KeyError):
            continue
        record = {"fecha": pd.Timestamp(fecha)}
        for field in FIELDS:
            raw = str(row.get(field, "")).strip().replace(",", ".")
            try:
                record[field] = float(raw) if raw and raw.upper() != "NULO" else np.nan
            except ValueError:
                record[field] = np.nan
        records.append(record)
    if not records:
        return pd.DataFrame(columns=("fecha",) + FIELDS).set_index("fecha")
    frame = pd.DataFrame.from_records(records).drop_duplicates("fecha").set_index("fecha").sort_index()
    full_index = pd.date_range(frame.index.min(), frame.index.max(), freq="D")
    return frame.reindex(full_index).rename_axis("fecha")


def annual_completeness(series, min_fraction=0.8):
    """Fracción de días válidos por año calendario."""
    if series.empty:
        return pd.DataFrame(columns=["dias_validos", "dias_anio", "fraccion", "completo"])
    valid = series.notna().groupby(series.index.year).sum()
    total = series.groupby(series.index.year).size()
    year_days = pd.Series({
        year: 366 if pd.Timestamp(year=year, month=12, day=31).day_of_year == 366 else 365
        for year in total.index
    })
    fraction = valid / year_days
    return pd.DataFrame({
        "dias_validos": valid,
        "dias_anio": year_days,
        "fraccion": fraction,
        "completo": fraction >= min_fraction,
    })


def annual_maxima(series, min_fraction=0.8):
    """Máximos anuales usando solo años con cobertura suficiente."""
    completeness = annual_completeness(series, min_fraction)
    maxima = series.groupby(series.index.year).max()
    complete_years = completeness.index[completeness["completo"]]
    return maxima.loc[maxima.index.isin(complete_years)].dropna(), completeness


def data_quality_diagnostics(series, variable_name, min_years=15, min_fraction=0.8,
                             recommended_years=30):
    """Suficiencia y calidad de datos como parte de la validez del análisis."""
    diagnostics = Diagnostics()
    completeness = annual_completeness(series, min_fraction)
    complete = int(completeness["completo"].sum()) if len(completeness) else 0
    total_years = len(completeness)
    null_fraction = float(series.isna().mean()) if len(series) else 1.0
    diagnostics.metrics.update({
        "variable": variable_name,
        "anios_con_datos": total_years,
        "anios_completos": complete,
        "criterio_anio_completo": f">= {min_fraction:.0%} de días válidos",
        "porcentaje_nulos": round(null_fraction * 100, 2),
    })
    if complete < min_years:
        diagnostics.warn(
            f"Solo {complete} años completos de {variable_name} (mínimo recomendado: {min_years}); "
            "los resultados tienen alta incertidumbre."
        )
    elif complete < recommended_years:
        diagnostics.warn(
            f"{complete} años completos: suficientes para análisis básico, pero se "
            f"recomiendan ≥ {recommended_years} para extrapolar a periodos de retorno altos."
        )
    if null_fraction > 0.2:
        diagnostics.warn(
            f"{null_fraction:.0%} de los días de {variable_name} son nulos; "
            "considere complementar datos o elegir otra estación."
        )
    return diagnostics


def extrapolation_warnings(diagnostics, n_years, return_periods):
    """Advierte cuando el Tr solicitado excede lo que la longitud de serie respalda."""
    for period in return_periods:
        if period > 2 * n_years:
            diagnostics.warn(
                f"Tr={period:g} años excede 2×n (n={n_years} años): extrapolación poco confiable; "
                "revise el intervalo de confianza."
            )
