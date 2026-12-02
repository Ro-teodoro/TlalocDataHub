"""Escurrimiento: número de curva SCS, tiempo de concentración, método racional e
hidrograma unitario SCS."""
import math

import numpy as np

from ..stats import Diagnostics, Interval
from . import precipitation as prec

# Hidrograma unitario adimensional curvilíneo SCS (t/tp, q/qp)
SCS_DIMENSIONLESS = np.array([
    (0.0, 0.0), (0.1, 0.015), (0.2, 0.075), (0.3, 0.16), (0.4, 0.28), (0.5, 0.43),
    (0.6, 0.60), (0.7, 0.77), (0.8, 0.89), (0.9, 0.97), (1.0, 1.0), (1.1, 0.98),
    (1.2, 0.92), (1.3, 0.84), (1.4, 0.75), (1.5, 0.66), (1.6, 0.56), (1.7, 0.47),
    (1.8, 0.39), (1.9, 0.33), (2.0, 0.28), (2.2, 0.207), (2.4, 0.147), (2.6, 0.107),
    (2.8, 0.077), (3.0, 0.055), (3.2, 0.04), (3.4, 0.029), (3.6, 0.021), (3.8, 0.015),
    (4.0, 0.011), (4.5, 0.005), (5.0, 0.0),
])


def scs_retention(cn):
    """Retención potencial máxima S (mm)."""
    return 25400.0 / cn - 254.0


def adjust_cn(cn_ii, amc="II"):
    """Ajusta CN por condición de humedad antecedente (Hawkins et al., 1985)."""
    if amc == "I":
        return 4.2 * cn_ii / (10 - 0.058 * cn_ii)
    if amc == "III":
        return 23 * cn_ii / (10 + 0.13 * cn_ii)
    return cn_ii


def scs_runoff_depth(precip_mm, cn, ia_ratio=0.2):
    """Escurrimiento directo (mm) por el método del número de curva."""
    s = scs_retention(cn)
    ia = ia_ratio * s
    p = np.asarray(precip_mm, dtype=float)
    return np.where(p > ia, (p - ia) ** 2 / (p - ia + s), 0.0)


def composite_cn(parts):
    """CN ponderado por área. `parts`: lista de (area, cn)."""
    total = sum(a for a, _ in parts)
    if total <= 0:
        raise ValueError("Áreas inválidas")
    return sum(a * cn for a, cn in parts) / total


# --- Tiempo de concentración ---------------------------------------------------

def tc_kirpich(length_m, slope):
    return 0.0195 * length_m ** 0.77 * slope ** -0.385


def tc_california(length_km, drop_m):
    return 60 * 0.95 * (length_km ** 3 / drop_m) ** 0.385


def tc_temez(length_km, slope):
    return 60 * 0.3 * (length_km / slope ** 0.25) ** 0.76


def tc_scs_lag(length_m, slope, cn):
    length_ft = length_m * 3.28084
    retention_in = 1000.0 / cn - 10
    lag_h = length_ft ** 0.8 * (retention_in + 1) ** 0.7 / (1900 * (slope * 100) ** 0.5)
    return 60 * lag_h / 0.6


def tc_giandotti(area_km2, length_km, mean_height_m):
    return 60 * (4 * math.sqrt(area_km2) + 1.5 * length_km) / (0.8 * math.sqrt(mean_height_m))


def concentration_times(area_km2, length_km, slope, cn, drop_m=None, mean_height_m=None):
    """Calcula tc (min) por varios métodos y señala su rango de aplicación."""
    length_m = length_km * 1000
    drop = drop_m if drop_m else slope * length_m
    height = mean_height_m if mean_height_m else drop / 2
    methods = {
        "kirpich": ("Kirpich", tc_kirpich(length_m, slope),
                    "Cuencas pequeñas (< ~80 ha); pendientes 3-10 %."),
        "california": ("California Culverts Practice", tc_california(length_km, drop),
                       "Cuencas montañosas pequeñas."),
        "temez": ("Témez", tc_temez(length_km, slope),
                  "Cuencas naturales de 1 a 3000 km²."),
        "scs_lag": ("SCS (tiempo de retardo)", tc_scs_lag(length_m, slope, cn),
                    "Cuencas rurales < 8 km²; CN entre 50 y 95."),
        "giandotti": ("Giandotti", tc_giandotti(area_km2, length_km, height),
                      "Cuencas medianas y grandes (> 10 km²)."),
    }
    return [{"clave": k, "nombre": n, "tc_min": float(v), "aplicabilidad": note}
            for k, (n, v, note) in methods.items()]


# --- Método racional -----------------------------------------------------------

def rational_peak(c_runoff, intensity_mm_h, area_km2):
    """Gasto pico (m³/s) = 0.278 · C · i · A."""
    return 0.278 * c_runoff * intensity_mm_h * area_km2


# --- Hidrograma unitario -------------------------------------------------------

def unit_hydrograph(area_km2, tc_min, dt_min, shape="curvilineo"):
    """Ordenadas del HU (m³/s por mm) en intervalos dt. Retorna (tiempos_min, q)."""
    lag_min = 0.6 * tc_min
    tp = dt_min / 2 + lag_min  # tiempo al pico
    qp = 0.208 * area_km2 / (tp / 60)  # tp en horas
    if shape == "triangular":
        tb = 2.67 * tp
        times = np.arange(0, tb + dt_min, dt_min)
        q = np.interp(times, [0, tp, tb], [0, qp, 0], right=0.0)
    else:
        horizon = 5.0 * tp
        times = np.arange(0, horizon + dt_min, dt_min)
        ratio = times / tp
        q = qp * np.interp(ratio, SCS_DIMENSIONLESS[:, 0], SCS_DIMENSIONLESS[:, 1], right=0.0)
    return times, q, {"tp_min": tp, "qp_m3s_mm": qp}


def excess_hyetograph(hyetograph, cn):
    """Lluvia en exceso incremental (mm) con CN a partir de un hietograma."""
    depths = np.array([h["lamina_mm"] for h in hyetograph])
    cumulative = np.cumsum(depths)
    runoff = scs_runoff_depth(cumulative, cn)
    return np.diff(np.concatenate([[0.0], runoff]))


def design_hydrograph(hyetograph, area_km2, cn, tc_min, dt_min, shape="curvilineo"):
    excess = excess_hyetograph(hyetograph, cn)
    _, uh, info = unit_hydrograph(area_km2, tc_min, dt_min, shape)
    flow = np.convolve(excess, uh)
    times = np.arange(1, len(flow) + 1) * dt_min  # t=0 -> Q=0
    peak = float(flow.max()) if len(flow) else 0.0
    volume_m3 = float(flow.sum() * dt_min * 60)
    expected_m3 = float(excess.sum() * 1e-3 * area_km2 * 1e6)
    return {
        "tiempos_min": [0.0] + times.tolist(),
        "caudal_m3s": [0.0] + flow.tolist(),
        "pico_m3s": peak,
        "tiempo_pico_min": float(times[int(np.argmax(flow))]) if len(flow) else None,
        "exceso_total_mm": float(excess.sum()),
        "volumen_m3": volume_m3,
        "volumen_esperado_m3": expected_m3,
        "error_continuidad_pct": (None if expected_m3 == 0
                                  else 100 * (volume_m3 - expected_m3) / expected_m3),
        "exceso": excess.tolist(),
        **info,
    }


def design_flood(analysis, tr, area_km2, cn, tc_min, c_runoff=None, method="dick_peschke",
                 duration_min=None, dt_min=None, peak_fraction=0.5, shape="curvilineo",
                 amc="II", distribution=None, i1_id=11.0, p60_ratio=0.4):
    """Gasto de diseño (racional + hidrograma SCS) con bandas de incertidumbre."""
    diagnostics = Diagnostics()
    diagnostics.assumptions += [
        "La lluvia de diseño tiene el mismo periodo de retorno que el gasto (hipótesis habitual).",
        "El IDF se deriva de P24 con relaciones empíricas (no hay datos subdiarios en SMN diario).",
        "El CN y el tiempo de concentración se toman como valores fijos del usuario; "
        "su incertidumbre se explora con el análisis de sensibilidad.",
    ]
    key = distribution or analysis["elegida"]
    available = {q["tr"] for q in analysis["distribuciones"][key]["cuantiles"]}
    if tr not in available:
        raise ValueError(f"Tr={tr} no está entre los periodos analizados")

    cn_used = adjust_cn(cn, amc)
    if not 30 <= cn_used <= 98:
        diagnostics.warn(f"CN = {cn_used:.1f} fuera del intervalo habitual (30-98).")
    if area_km2 > 250:
        diagnostics.warn("Área > 250 km²: el HU SCS y el método racional pierden validez; "
                         "considere un modelo semidistribuido.")
    if area_km2 > 25 and c_runoff is not None:
        diagnostics.warn("El método racional se recomienda para cuencas < 25 km².")

    duration = duration_min or max(60, int(math.ceil(2 * tc_min / 30) * 30))
    dt = dt_min or max(5, int(round(tc_min / 10 / 5) * 5))
    dt = min(dt, duration)
    if dt > 0.25 * tc_min:
        diagnostics.warn(f"Δt = {dt} min es > 25 % de tc; el hidrograma puede perder precisión.")

    def run_depth_fn(bound):
        p24 = prec.p24_by_return_period(analysis, distribution, bound=bound)
        if method == "temez":
            return lambda minutes: prec.depth_temez(p24[tr], minutes, i1_id)
        if method == "bell":
            return lambda minutes: prec.depth_bell(p60_ratio * p24[10], minutes, tr)
        return lambda minutes: prec.depth_dick_peschke(p24[tr], minutes)

    def run(bound, cn_value, tc_value):
        depth_fn = run_depth_fn(bound)
        storm = prec.alternating_blocks(depth_fn, duration, dt, peak_fraction)
        hydro = design_hydrograph(storm, area_km2, cn_value, tc_value, dt, shape)
        return storm, hydro

    storm, central = run("valor", cn_used, tc_min)
    _, low = run("inferior", cn_used, tc_min)
    _, high = run("superior", cn_used, tc_min)
    level = 0.95
    diagnostics.add_interval(Interval(
        f"Gasto pico SCS (Tr={tr:g} años)", level, central["pico_m3s"], low["pico_m3s"],
        high["pico_m3s"], "m³/s",
        "Propaga el IC de P24 (bootstrap); CN y tc fijos"))

    # Sensibilidad a humedad antecedente y método de tc
    sensitivity = []
    for amc_case in ("I", "II", "III"):
        cn_case = adjust_cn(cn, amc_case)
        _, h = run("valor", cn_case, tc_min)
        sensitivity.append({"caso": f"AMC {amc_case}", "cn": cn_case, "pico_m3s": h["pico_m3s"],
                            "exceso_mm": h["exceso_total_mm"]})
    peaks = [s["pico_m3s"] for s in sensitivity]
    if min(peaks) > 0 and max(peaks) / min(peaks) > 2:
        diagnostics.warn(
            f"El gasto pico varía {max(peaks) / min(peaks):.1f}× entre AMC I y III: "
            "el resultado es muy sensible a la humedad antecedente.")
    diagnostics.metrics["rango_pico_por_amc_m3s"] = [round(min(peaks), 3), round(max(peaks), 3)]
    if abs(central["error_continuidad_pct"] or 0) > 5:
        diagnostics.warn(
            f"El volumen del hidrograma difiere {central['error_continuidad_pct']:.1f} % del "
            "volumen de escurrimiento (revise Δt y la duración).")
    diagnostics.metrics["error_continuidad_pct"] = central["error_continuidad_pct"]

    rational = None
    if c_runoff is not None:
        peaks_rational = {}
        for bound in ("valor", "inferior", "superior"):
            fn = run_depth_fn(bound)
            intensity = fn(tc_min) / (tc_min / 60)
            peaks_rational[bound] = (intensity, rational_peak(c_runoff, intensity, area_km2))
        rational = {
            "c": c_runoff,
            "intensidad_mm_h": peaks_rational["valor"][0],
            "pico_m3s": peaks_rational["valor"][1],
            "pico_inferior_m3s": peaks_rational["inferior"][1],
            "pico_superior_m3s": peaks_rational["superior"][1],
        }
        diagnostics.add_interval(Interval(
            f"Gasto pico racional (Tr={tr:g} años)", level, rational["pico_m3s"],
            rational["pico_inferior_m3s"], rational["pico_superior_m3s"], "m³/s",
            "Propaga el IC de P24 (bootstrap); C y tc fijos"))
        diagnostics.assumptions.append(
            "Método racional: lluvia uniforme de duración igual a tc y C constante.")

    return {
        "tr": tr, "area_km2": area_km2, "cn": cn_used, "amc": amc, "tc_min": tc_min,
        "duracion_min": duration, "dt_min": dt,
        "tormenta": storm,
        "hidrograma": central,
        "hidrograma_inferior": {"pico_m3s": low["pico_m3s"]},
        "hidrograma_superior": {"pico_m3s": high["pico_m3s"]},
        "sensibilidad": sensitivity,
        "racional": rational,
    }, diagnostics
