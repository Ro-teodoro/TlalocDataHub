"""Precipitación extrema: frecuencias, curvas IDF y tormentas de diseño."""
import math

import numpy as np

from ..series import annual_maxima, data_quality_diagnostics, extrapolation_warnings
from ..stats import Diagnostics
from ..stats.distributions import DISTRIBUTIONS, fit_and_diagnose, select_best, weibull_return_periods
from ..stats.tests import trend_and_independence_suite

DEFAULT_RETURN_PERIODS = (2, 5, 10, 25, 50, 100, 200, 500)
# Hershfield (1961): el máximo diario de pluviómetro subestima el máximo de 24 h
HERSHFIELD_24H_FACTOR = 1.13


def extreme_precipitation(frame, return_periods=DEFAULT_RETURN_PERIODS, alpha=0.05,
                          confidence=0.95, bootstrap=300, distributions=None,
                          factor_24h=HERSHFIELD_24H_FACTOR):
    """Análisis de frecuencia de la precipitación máxima anual en 24 h."""
    precip = frame["precip"]
    diagnostics = data_quality_diagnostics(precip, "Precipitación", min_years=15)
    maxima, completeness = annual_maxima(precip)
    n = len(maxima)
    if n < 8:
        diagnostics.warn("Menos de 8 años completos: no es posible un análisis de frecuencias.")
        return {"disponible": False, "anios": n}, diagnostics

    values = maxima.values.astype(float)
    for test in trend_and_independence_suite(values, alpha):
        diagnostics.add_test(test)

    results, fit_diagnostics = fit_and_diagnose(
        values, return_periods, alpha=alpha, confidence=confidence, bootstrap=bootstrap,
        candidates=distributions or list(DISTRIBUTIONS))
    diagnostics.merge(fit_diagnostics)
    best, reason = select_best(results, alpha)
    if best is None:
        diagnostics.warn(reason)
        return {"disponible": False, "anios": n}, diagnostics

    chosen = results[best]
    if chosen["ks"]["rechaza"] or chosen["ad"]["rechaza"]:
        diagnostics.warn(f"La distribución elegida ({chosen['nombre']}) fue rechazada por "
                         "una prueba de bondad de ajuste.")
    if any(t.reject and t.category in {"Tendencia", "Homogeneidad"} for t in diagnostics.tests):
        diagnostics.warn("Se viola el supuesto de estacionariedad/homogeneidad: los periodos "
                         "de retorno estacionarios pueden ser engañosos.")
    extrapolation_warnings(diagnostics, n, return_periods)
    diagnostics.metrics.update({
        "anios_analizados": n,
        "distribucion_elegida": chosen["nombre"],
        "criterio_seleccion": reason,
    })

    sorted_values, empirical_tr = weibull_return_periods(values)
    return {
        "disponible": True,
        "anios": n,
        "maximos_anuales": [{"anio": int(y), "p24_mm": float(v)} for y, v in maxima.items()],
        "distribuciones": results,
        "elegida": best,
        "motivo_seleccion": reason,
        "factor_24h": factor_24h,
        "empirica": [{"tr": float(t), "p_mm": float(v)}
                     for v, t in zip(sorted_values, empirical_tr)],
    }, diagnostics


def p24_by_return_period(analysis, distribution=None, factor_24h=None, bound="valor"):
    """Lámina de 24 h (corregida) por Tr; `bound` ∈ {valor, inferior, superior}."""
    key = distribution or analysis["elegida"]
    factor = analysis["factor_24h"] if factor_24h is None else factor_24h
    return {q["tr"]: (q[bound] if q[bound] is not None else q["valor"]) * factor
            for q in analysis["distribuciones"][key]["cuantiles"]}


# --- Curvas IDF ---------------------------------------------------------------

def depth_dick_peschke(p24, duration_min):
    """Lámina (mm) de duración d (min) a partir de P24 (Dick y Peschke, 1983)."""
    return p24 * (duration_min / 1440.0) ** 0.25


def depth_temez(p24, duration_min, i1_id=11.0):
    """Lámina (mm) por la relación intensidad-duración de Témez (Mº Fomento, 1987)."""
    hours = duration_min / 60.0
    id_ = p24 / 24.0
    exponent = (28 ** 0.1 - hours ** 0.1) / (28 ** 0.1 - 1)
    return id_ * (i1_id ** exponent) * hours


def depth_bell(p60_10, duration_min, tr):
    """Lámina por Bell (1969), válida para 5 ≤ d ≤ 120 min, referida a P(60 min, Tr=10)."""
    return p60_10 * (0.21 * math.log(tr) + 0.52) * (0.54 * duration_min ** 0.25 - 0.50)


IDF_METHODS = {
    "dick_peschke": ("Dick-Peschke", depth_dick_peschke),
    "temez": ("Témez", depth_temez),
    "bell": ("Bell", None),
}


def idf_curves(analysis, durations_min=(5, 10, 15, 30, 60, 120, 180, 360, 720, 1440),
               method="dick_peschke", distribution=None, i1_id=11.0, p60_ratio=0.4):
    """Intensidades (mm/h) por Tr y duración, con bandas de confianza del cuantil P24."""
    if method not in IDF_METHODS:
        raise ValueError("Método IDF no válido")
    curves = []
    for bound in ("valor", "inferior", "superior"):
        p24 = p24_by_return_period(analysis, distribution, bound=bound)
        if method == "bell" and 10 not in p24:
            raise ValueError("Bell requiere Tr = 10 años entre los periodos de retorno analizados")
        for tr, depth24 in p24.items():
            for d in durations_min:
                if method == "dick_peschke":
                    depth = depth_dick_peschke(depth24, d)
                elif method == "temez":
                    depth = depth_temez(depth24, d, i1_id)
                else:
                    depth = depth_bell(p60_ratio * p24[10], d, tr)
                curves.append((bound, tr, d, depth))
    table = {}
    for bound, tr, d, depth in curves:
        entry = table.setdefault((tr, d), {"tr": tr, "duracion_min": d})
        entry[{"valor": "lamina_mm", "inferior": "lamina_inf", "superior": "lamina_sup"}[bound]] = depth
    rows = []
    for (tr, d), entry in sorted(table.items()):
        hours = d / 60
        rows.append({
            "tr": tr, "duracion_min": d,
            "lamina_mm": entry["lamina_mm"],
            "intensidad_mm_h": entry["lamina_mm"] / hours,
            "intensidad_inf": entry["lamina_inf"] / hours,
            "intensidad_sup": entry["lamina_sup"] / hours,
        })
    notes = {
        "dick_peschke": "Relación de potencia P(d)=P24·(d/1440)^0.25; adecuada para duraciones ≥ 30 min.",
        "temez": f"Relación de Témez con I1/Id = {i1_id:g} (depende de la región; ver mapa del Mº de Fomento).",
        "bell": f"Bell para 5–120 min con P60,10 = {p60_ratio:g}·P24 (relación regional supuesta).",
    }
    return {"metodo": IDF_METHODS[method][0], "nota": notes[method], "curvas": rows}


def depth_for(analysis, tr, duration_min, method="dick_peschke", **kwargs):
    p24_all = p24_by_return_period(analysis, kwargs.get("distribution"))
    p24 = p24_all[tr]
    if method == "temez":
        return depth_temez(p24, duration_min, kwargs.get("i1_id", 11.0))
    if method == "bell":
        return depth_bell(kwargs.get("p60_ratio", 0.4) * p24_all[10], duration_min, tr)
    return depth_dick_peschke(p24, duration_min)


# --- Tormenta de diseño --------------------------------------------------------

def alternating_blocks(depth_fn, duration_min, step_min, peak_fraction=0.5):
    """Hietograma de bloques alternos a partir de láminas acumuladas por duración."""
    steps = int(round(duration_min / step_min))
    if steps < 1:
        raise ValueError("La duración debe ser ≥ al intervalo")
    cumulative = np.array([depth_fn(step_min * k) for k in range(1, steps + 1)])
    incremental = np.diff(np.concatenate([[0.0], cumulative]))
    ordered = np.sort(incremental)[::-1]

    peak = min(steps - 1, max(0, int(round(peak_fraction * (steps - 1)))))
    arranged = np.zeros(steps)
    arranged[peak] = ordered[0]
    left, right = peak - 1, peak + 1
    go_right = True
    for value in ordered[1:]:
        if (go_right and right < steps) or left < 0:
            arranged[right] = value
            right += 1
        else:
            arranged[left] = value
            left -= 1
        go_right = not go_right
    return [{"t_min": step_min * (i + 1), "lamina_mm": float(v),
             "intensidad_mm_h": float(v / (step_min / 60))} for i, v in enumerate(arranged)]
