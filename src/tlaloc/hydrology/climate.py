"""Climatología: normales, ETo (Hargreaves), SPI, aridez y balance hídrico."""
import math
import warnings

import numpy as np
import pandas as pd
from scipy import stats

from ..series import annual_completeness, data_quality_diagnostics
from ..stats import Diagnostics, Interval
from ..stats.diagnostics import TestResult
from ..stats.tests import regression_metrics

MONTHS_ES = ["Ene", "Feb", "Mar", "Abr", "May", "Jun", "Jul", "Ago", "Sep", "Oct", "Nov", "Dic"]
MIN_MONTH_FRACTION = 0.8


def monthly_aggregate(series, how="sum"):
    """Agrega diario a mensual descartando meses con < 80 % de días válidos."""
    grouped = series.resample("MS")
    valid = grouped.count()
    size = grouped.size()
    values = grouped.sum(min_count=1) if how == "sum" else grouped.mean()
    values[(valid / size) < MIN_MONTH_FRACTION] = np.nan
    if how == "sum":
        # Escala meses con algunos faltantes al total esperado
        factor = size / valid.replace(0, np.nan)
        values = values * factor
    return values


def monthly_normals(frame):
    """Normales climatológicas mensuales (promedio de totales/medias mensuales)."""
    precip = monthly_aggregate(frame["precip"], "sum")
    evap = monthly_aggregate(frame["evap"], "sum")
    tmax = monthly_aggregate(frame["tmax"], "mean")
    tmin = monthly_aggregate(frame["tmin"], "mean")
    table = []
    for month in range(1, 13):
        def stat(series):
            values = series[series.index.month == month].dropna()
            return values
        p, e, tx, tn = stat(precip), stat(evap), stat(tmax), stat(tmin)
        table.append({
            "mes": month,
            "nombre": MONTHS_ES[month - 1],
            "precip_mm": _mean(p),
            "precip_desv": _std(p),
            "precip_anios": len(p),
            "evap_mm": _mean(e),
            "tmax_c": _mean(tx),
            "tmin_c": _mean(tn),
            "tmedia_c": None if not len(tx) or not len(tn) else float(
                (tx.reindex(tn.index).mean() + tn.reindex(tx.index).mean()) / 2),
        })
    return table


def _mean(values):
    return float(values.mean()) if len(values) else None


def _std(values):
    return float(values.std(ddof=1)) if len(values) > 1 else None


def extraterrestrial_radiation(latitude_deg, day_of_year):
    """Radiación extraterrestre Ra (MJ m-2 día-1), FAO-56 ec. 21."""
    phi = math.radians(latitude_deg)
    j = np.asarray(day_of_year, dtype=float)
    dr = 1 + 0.033 * np.cos(2 * math.pi * j / 365)
    delta = 0.409 * np.sin(2 * math.pi * j / 365 - 1.39)
    ws = np.arccos(np.clip(-math.tan(phi) * np.tan(delta), -1, 1))
    return (24 * 60 / math.pi) * 0.0820 * dr * (
        ws * math.sin(phi) * np.sin(delta) + math.cos(phi) * np.cos(delta) * np.sin(ws))


def hargreaves_eto(frame, latitude_deg):
    """ETo diaria (mm/día) por Hargreaves-Samani (1985)."""
    ra = extraterrestrial_radiation(latitude_deg, frame.index.day_of_year.values)
    tmax, tmin = frame["tmax"].values, frame["tmin"].values
    tmean = (tmax + tmin) / 2
    tr = np.clip(tmax - tmin, 0, None)
    eto = 0.0023 * (tmean + 17.8) * np.sqrt(tr) * 0.408 * ra
    return pd.Series(np.clip(eto, 0, None), index=frame.index, name="eto")


def eto_analysis(frame, latitude_deg, pan_coefficient=0.7):
    """ETo Hargreaves mensual + validación contra evaporación de tanque × Kp."""
    diagnostics = data_quality_diagnostics(frame["tmax"], "Tmáx")
    diagnostics.merge(data_quality_diagnostics(frame["tmin"], "Tmín"))
    diagnostics.assumptions += [
        "Hargreaves-Samani estima ETo solo con temperatura y radiación extraterrestre; "
        "subestima/sobreestima en zonas húmedas o con viento intenso.",
        f"La evaporación de tanque se convierte con Kp = {pan_coefficient} para validar.",
    ]
    eto = hargreaves_eto(frame, latitude_deg)
    eto[frame["tmax"].isna() | frame["tmin"].isna()] = np.nan
    monthly = monthly_aggregate(eto, "sum")
    evap_monthly = monthly_aggregate(frame["evap"], "sum") * pan_coefficient

    pair = pd.concat([monthly, evap_monthly], axis=1, keys=["eto", "evap"]).dropna()
    metrics = regression_metrics(pair["evap"], pair["eto"])
    if metrics["n"] >= 12:
        reject = bool(metrics["r2"] is not None and metrics["r2"] < 0.7)
        diagnostics.add_test(TestResult(
            name="Validación ETo Hargreaves vs. tanque evaporímetro",
            category="Validación del modelo",
            null_hypothesis="ETo estimada reproduce la evaporación observada (R² ≥ 0.70)",
            statistic=metrics["r2"], p_value=None, alpha=0.05,
            reject=reject, reject_is_problem=True,
            conclusion=("R² < 0.70: Hargreaves no reproduce bien la evaporación observada."
                        if reject else "Buena concordancia con la evaporación observada."),
            detail={k: v for k, v in metrics.items()},
            reference="Hargreaves y Samani (1985); Allen et al. (1998, FAO-56)",
        ))
    else:
        diagnostics.warn("Menos de 12 meses con evaporación observada: no se pudo validar la ETo.")
    diagnostics.metrics["validacion_eto"] = metrics

    normals = []
    for month in range(1, 13):
        values = monthly[monthly.index.month == month].dropna()
        normals.append({
            "mes": month, "nombre": MONTHS_ES[month - 1],
            "eto_mm": _mean(values),
            "eto_desv": _std(values),
            "anios": len(values),
        })
    series = [{"fecha": d.strftime("%Y-%m"), "eto": None if np.isnan(v) else float(v)}
              for d, v in monthly.items()]
    return {"normales": normals, "mensual": series, "validacion": metrics,
            "kp": pan_coefficient}, diagnostics


def aridity_analysis(frame, latitude_deg, bootstrap=1000, confidence=0.95, seed=7):
    """Índice de aridez UNEP (P/ETo) y De Martonne con IC por bootstrap de años."""
    diagnostics = data_quality_diagnostics(frame["precip"], "Precipitación")
    eto = hargreaves_eto(frame, latitude_deg)
    eto[frame["tmax"].isna() | frame["tmin"].isna()] = np.nan
    annual_p = _annual_total(frame["precip"])
    annual_eto = _annual_total(eto)
    annual_t = frame[["tmax", "tmin"]].mean(axis=1).groupby(frame.index.year).mean()
    table = pd.concat([annual_p, annual_eto, annual_t], axis=1, keys=["p", "eto", "t"]).dropna()
    if len(table) < 5:
        diagnostics.warn("Menos de 5 años completos con P y ETo: índice de aridez no confiable.")
        return {"disponible": False}, diagnostics

    ratio = table["p"].sum() / table["eto"].sum()
    rng = np.random.default_rng(seed)
    n = len(table)
    boots = []
    for _ in range(bootstrap):
        sample = table.iloc[rng.integers(0, n, n)]
        boots.append(sample["p"].sum() / sample["eto"].sum())
    low, high = np.quantile(boots, [(1 - confidence) / 2, 1 - (1 - confidence) / 2])
    diagnostics.add_interval(Interval("Índice de aridez UNEP (P/ETo)", confidence,
                                      float(ratio), float(low), float(high), "-",
                                      "Bootstrap de años"))
    category = _aridity_class(ratio)
    if _aridity_class(low) != _aridity_class(high):
        diagnostics.warn(
            f"El intervalo de confianza abarca varias clases de aridez "
            f"({_aridity_class(low)} a {_aridity_class(high)}); la clasificación es incierta."
        )
    de_martonne = float(table["p"].mean() / (table["t"].mean() + 10))
    diagnostics.assumptions.append(
        "Los años de la muestra son representativos del clima y se remuestrean con reemplazo.")
    return {
        "disponible": True,
        "anios": n,
        "precip_anual_mm": float(table["p"].mean()),
        "eto_anual_mm": float(table["eto"].mean()),
        "indice_unep": float(ratio),
        "ic": {"inferior": float(low), "superior": float(high), "nivel": confidence},
        "clase_unep": category,
        "de_martonne": de_martonne,
        "clase_de_martonne": _de_martonne_class(de_martonne),
        "serie_anual": [{"anio": int(y), "p": float(r.p), "eto": float(r.eto),
                         "indice": float(r.p / r.eto)} for y, r in table.iterrows()],
    }, diagnostics


def _annual_total(series):
    completeness = annual_completeness(series)
    complete = completeness.index[completeness["completo"]]
    totals = series.groupby(series.index.year).sum(min_count=1)
    scale = (completeness["dias_anio"] / completeness["dias_validos"].replace(0, np.nan))
    return (totals * scale).loc[totals.index.isin(complete)]


def _aridity_class(value):
    if value < 0.05:
        return "Hiperárido"
    if value < 0.20:
        return "Árido"
    if value < 0.50:
        return "Semiárido"
    if value < 0.65:
        return "Subhúmedo seco"
    return "Subhúmedo húmedo / húmedo"


def _de_martonne_class(value):
    if value < 10:
        return "Árido"
    if value < 20:
        return "Semiárido"
    if value < 24:
        return "Mediterráneo"
    if value < 28:
        return "Subhúmedo"
    if value < 35:
        return "Húmedo"
    return "Muy húmedo"


def spi_analysis(precip, scales=(1, 3, 6, 12), bootstrap=200, alpha=0.05, seed=11):
    """SPI (McKee et al., 1993) con ajuste gamma por mes calendario."""
    diagnostics = data_quality_diagnostics(precip, "Precipitación", min_years=30)
    diagnostics.assumptions += [
        "La precipitación acumulada sigue una distribución gamma (con masa en cero) en cada mes.",
        "Se recomienda ≥ 30 años para estimar los parámetros gamma de forma estable.",
    ]
    monthly = monthly_aggregate(precip, "sum")
    results = {}
    rng = np.random.default_rng(seed)
    for scale in scales:
        accumulated = monthly.rolling(scale, min_periods=scale).sum()
        spi = pd.Series(np.nan, index=accumulated.index)
        rejected_months, fitted_months = 0, 0
        for month in range(1, 13):
            subset = accumulated[accumulated.index.month == month].dropna()
            if len(subset) < 20:
                continue
            q = float((subset == 0).mean())
            positive = subset[subset > 0]
            if len(positive) < 10:
                continue
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                shape, _, gscale = stats.gamma.fit(positive, floc=0)
                cdf = q + (1 - q) * stats.gamma.cdf(subset, shape, 0, gscale)
            spi.loc[subset.index] = stats.norm.ppf(np.clip(cdf, 1e-6, 1 - 1e-6))

            d_obs = stats.kstest(positive, "gamma", args=(shape, 0, gscale)).statistic
            exceed, valid = 0, 0
            for _ in range(bootstrap):
                sample = stats.gamma.rvs(shape, 0, gscale, size=len(positive), random_state=rng)
                try:
                    s_shape, _, s_scale = stats.gamma.fit(sample, floc=0)
                except Exception:
                    continue
                d_star = stats.kstest(sample, "gamma", args=(s_shape, 0, s_scale)).statistic
                valid += 1
                exceed += d_star >= d_obs
            p_value = (1 + exceed) / (valid + 1) if valid >= 50 else None
            fitted_months += 1
            if p_value is not None and p_value < alpha:
                rejected_months += 1

        values = spi.dropna()
        if len(values) >= 20:
            sw = stats.shapiro(values)
            diagnostics.add_test(TestResult(
                name=f"Shapiro-Wilk del SPI-{scale}",
                category="Bondad de ajuste",
                null_hypothesis="El SPI se distribuye N(0,1) (ajuste gamma adecuado)",
                statistic=float(sw.statistic), p_value=float(sw.pvalue), alpha=alpha,
                reject=bool(sw.pvalue < alpha), reject_is_problem=True,
                conclusion=("El SPI no es normal; el ajuste gamma es dudoso."
                            if sw.pvalue < alpha else "El SPI es compatible con N(0,1)."),
                detail={"n": len(values), "media": float(values.mean()),
                        "desv": float(values.std(ddof=1))},
                reference="Shapiro y Wilk (1965); McKee et al. (1993)",
            ))
        if fitted_months:
            diagnostics.metrics[f"spi{scale}_meses_gamma_rechazados"] = (
                f"{rejected_months} de {fitted_months}")
            if rejected_months > max(1, fitted_months // 4):
                diagnostics.warn(
                    f"SPI-{scale}: el ajuste gamma (K-S bootstrap) se rechaza en "
                    f"{rejected_months} de {fitted_months} meses.")
        results[str(scale)] = [
            {"fecha": d.strftime("%Y-%m"), "spi": None if np.isnan(v) else round(float(v), 3)}
            for d, v in spi.items()
        ]
    return {"escalas": results, "clasificacion": SPI_CLASSES}, diagnostics


SPI_CLASSES = [
    {"desde": 2.0, "clase": "Extremadamente húmedo"},
    {"desde": 1.5, "clase": "Muy húmedo"},
    {"desde": 1.0, "clase": "Moderadamente húmedo"},
    {"desde": -1.0, "clase": "Normal"},
    {"desde": -1.5, "clase": "Moderadamente seco"},
    {"desde": -2.0, "clase": "Muy seco"},
    {"desde": -99.0, "clase": "Extremadamente seco"},
]


def water_balance(frame, latitude_deg, soil_capacity_mm=100.0):
    """Balance hídrico climático mensual tipo Thornthwaite-Mather con ETo Hargreaves."""
    diagnostics = Diagnostics()
    diagnostics.merge(data_quality_diagnostics(frame["precip"], "Precipitación"))
    diagnostics.assumptions += [
        f"Capacidad de almacenamiento del suelo = {soil_capacity_mm:g} mm.",
        "Balance sobre normales mensuales (año promedio); no representa años individuales.",
        "ETo por Hargreaves-Samani; ETR por el método de agotamiento exponencial de "
        "Thornthwaite-Mather.",
    ]
    eto_result, eto_diag = eto_analysis(frame, latitude_deg)
    precip_monthly = monthly_aggregate(frame["precip"], "sum")
    rows, storage = [], soil_capacity_mm
    normals_p = {m: _mean(precip_monthly[precip_monthly.index.month == m].dropna())
                 for m in range(1, 13)}
    normals_e = {n["mes"]: n["eto_mm"] for n in eto_result["normales"]}
    if any(normals_p[m] is None or normals_e[m] is None for m in range(1, 13)):
        diagnostics.warn("Faltan normales mensuales de P o ETo: balance incompleto.")
        return {"disponible": False}, diagnostics

    for cycle in range(30):  # converge al estado estacionario
        rows = []
        for month in range(1, 13):
            p, etp = normals_p[month], normals_e[month]
            if p >= etp:
                delta = min(p - etp, soil_capacity_mm - storage)
                storage += delta
                etr = etp
                surplus = p - etp - delta
            else:
                new_storage = storage * math.exp(-(etp - p) / soil_capacity_mm)
                delta = new_storage - storage
                storage = new_storage
                etr = p + abs(delta)
                surplus = 0.0
            rows.append({
                "mes": month, "nombre": MONTHS_ES[month - 1], "p": p, "eto": etp,
                "etr": etr, "almacenamiento": storage, "excedente": surplus,
                "deficit": etp - etr,
            })
    totals = {key: sum(r[key] for r in rows) for key in ("p", "eto", "etr", "excedente", "deficit")}
    closure = totals["p"] - totals["etr"] - totals["excedente"]
    diagnostics.metrics["cierre_balance_mm"] = round(closure, 3)
    if abs(closure) > 1:
        diagnostics.warn(f"El balance no cierra (|ΔS| = {closure:.2f} mm/año).")
    diagnostics.merge(eto_diag)
    return {"disponible": True, "mensual": rows, "anual": totals,
            "capacidad_suelo_mm": soil_capacity_mm}, diagnostics
