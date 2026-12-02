"""Pruebas estadísticas para series hidroclimáticas.

Cada función devuelve un TestResult con hipótesis, estadístico, p-valor y decisión.
"""
import math

import numpy as np
from scipy import stats

from .diagnostics import TestResult

DEFAULT_ALPHA = 0.05


def _result(name, category, h0, statistic, p_value, alpha, problem, ok_text, bad_text,
            detail=None, reference=""):
    reject = None if p_value is None else bool(p_value < alpha)
    if reject is None:
        conclusion = "Prueba no aplicable (muestra insuficiente)."
    else:
        conclusion = bad_text if reject else ok_text
    return TestResult(
        name=name,
        category=category,
        null_hypothesis=h0,
        statistic=None if statistic is None else float(statistic),
        p_value=None if p_value is None else float(p_value),
        alpha=alpha,
        reject=reject,
        reject_is_problem=problem,
        conclusion=conclusion,
        detail=detail or {},
        reference=reference,
    )


def _clean(values):
    array = np.asarray(values, dtype=float)
    return array[~np.isnan(array)]


def _not_applicable(name, category, h0, alpha, problem, reference, minimum, n):
    return _result(name, category, h0, None, None, alpha, problem, "", "",
                   detail={"n": n, "n_minimo": minimum}, reference=reference)


def mann_kendall(values, alpha=DEFAULT_ALPHA):
    """Prueba de tendencia monótona de Mann-Kendall con corrección por empates."""
    name, category = "Mann-Kendall", "Tendencia"
    h0 = "No existe tendencia monótona en la serie"
    reference = "Mann (1945); Kendall (1975)"
    x = _clean(values)
    n = len(x)
    if n < 8:
        return _not_applicable(name, category, h0, alpha, True, reference, 8, n)

    s = 0.0
    for i in range(n - 1):
        s += np.sign(x[i + 1:] - x[i]).sum()
    _, counts = np.unique(x, return_counts=True)
    ties = sum(c * (c - 1) * (2 * c + 5) for c in counts if c > 1)
    variance = (n * (n - 1) * (2 * n + 5) - ties) / 18
    if variance <= 0:
        z = 0.0
    elif s > 0:
        z = (s - 1) / math.sqrt(variance)
    elif s < 0:
        z = (s + 1) / math.sqrt(variance)
    else:
        z = 0.0
    p_value = 2 * (1 - stats.norm.cdf(abs(z)))

    slopes = [(x[j] - x[i]) / (j - i) for i in range(n - 1) for j in range(i + 1, n)]
    sen = float(np.median(slopes))
    direction = "creciente" if z > 0 else "decreciente" if z < 0 else "nula"
    return _result(
        name, category, h0, z, p_value, alpha, True,
        "No hay evidencia de tendencia; la serie puede tratarse como estacionaria.",
        f"Existe tendencia {direction} significativa; la hipótesis de estacionariedad "
        "no se sostiene y el análisis de frecuencias puede estar sesgado.",
        detail={"n": n, "S": float(s), "Z": float(z), "pendiente_sen": sen,
                "direccion": direction},
        reference=reference,
    )


def pettitt(values, alpha=DEFAULT_ALPHA):
    """Prueba de Pettitt para un cambio abrupto en la media/mediana."""
    name, category = "Pettitt", "Homogeneidad"
    h0 = "No hay punto de cambio en la serie (homogénea)"
    reference = "Pettitt (1979)"
    x = _clean(values)
    n = len(x)
    if n < 8:
        return _not_applicable(name, category, h0, alpha, True, reference, 8, n)

    ranks = stats.rankdata(x)
    cumulative = np.cumsum(ranks)
    t = np.arange(1, n + 1)
    u = 2 * cumulative - t * (n + 1)
    k = float(np.max(np.abs(u[:-1])))
    change_index = int(np.argmax(np.abs(u[:-1])))
    p_value = min(1.0, 2 * math.exp(-6 * k ** 2 / (n ** 3 + n ** 2)))
    return _result(
        name, category, h0, k, p_value, alpha, True,
        "No se detecta un cambio abrupto en la serie.",
        f"Se detecta un cambio abrupto después de la observación {change_index + 1}; "
        "la serie no es homogénea.",
        detail={"n": n, "indice_cambio": change_index + 1,
                "media_antes": float(x[: change_index + 1].mean()),
                "media_despues": float(x[change_index + 1:].mean())},
        reference=reference,
    )


def lag1_autocorrelation(values, alpha=DEFAULT_ALPHA):
    """Independencia: autocorrelación de primer orden (límites de Anderson)."""
    name, category = "Autocorrelación lag-1 (Anderson)", "Independencia"
    h0 = "Las observaciones son independientes (r1 = 0)"
    reference = "Anderson (1942)"
    x = _clean(values)
    n = len(x)
    if n < 10:
        return _not_applicable(name, category, h0, alpha, True, reference, 10, n)

    centered = x - x.mean()
    denominator = float((centered ** 2).sum())
    if denominator == 0:
        return _not_applicable(name, category, h0, alpha, True, reference, 10, n)
    r1 = float((centered[:-1] * centered[1:]).sum() / denominator)
    mean_r = -1 / (n - 1)
    sd_r = math.sqrt(n - 2) / (n - 1)
    z = (r1 - mean_r) / sd_r
    p_value = 2 * (1 - stats.norm.cdf(abs(z)))
    z_crit = stats.norm.ppf(1 - alpha / 2)
    return _result(
        name, category, h0, r1, p_value, alpha, True,
        "No hay autocorrelación significativa; el supuesto de independencia es razonable.",
        "Hay autocorrelación significativa; el supuesto de independencia del análisis "
        "de frecuencias no se cumple.",
        detail={"n": n, "r1": r1,
                "limite_inferior": mean_r - z_crit * sd_r,
                "limite_superior": mean_r + z_crit * sd_r},
        reference=reference,
    )


def wald_wolfowitz(values, alpha=DEFAULT_ALPHA):
    """Prueba de rachas respecto de la mediana (aleatoriedad)."""
    name, category = "Wald-Wolfowitz (rachas)", "Independencia"
    h0 = "La secuencia de valores es aleatoria"
    reference = "Wald y Wolfowitz (1940)"
    x = _clean(values)
    median = float(np.median(x)) if len(x) else 0.0
    x = x[x != median]
    n = len(x)
    if n < 10:
        return _not_applicable(name, category, h0, alpha, True, reference, 10, n)

    signs = x > median
    n1 = int(signs.sum())
    n2 = n - n1
    if n1 == 0 or n2 == 0:
        return _not_applicable(name, category, h0, alpha, True, reference, 10, n)
    runs = 1 + int((signs[1:] != signs[:-1]).sum())
    expected = 2 * n1 * n2 / n + 1
    variance = 2 * n1 * n2 * (2 * n1 * n2 - n) / (n ** 2 * (n - 1))
    z = (runs - expected) / math.sqrt(variance) if variance > 0 else 0.0
    p_value = 2 * (1 - stats.norm.cdf(abs(z)))
    return _result(
        name, category, h0, z, p_value, alpha, True,
        "La secuencia es compatible con un proceso aleatorio.",
        "La secuencia no es aleatoria (agrupamientos o alternancias anómalas).",
        detail={"n": n, "rachas": runs, "rachas_esperadas": expected,
                "mediana": median},
        reference=reference,
    )


def von_neumann(values, alpha=DEFAULT_ALPHA):
    """Razón de von Neumann: homogeneidad/aleatoriedad de la serie."""
    name, category = "Razón de von Neumann", "Homogeneidad"
    h0 = "La serie es homogénea (razón esperada = 2)"
    reference = "von Neumann (1941)"
    x = _clean(values)
    n = len(x)
    if n < 10:
        return _not_applicable(name, category, h0, alpha, True, reference, 10, n)
    denominator = float(((x - x.mean()) ** 2).sum())
    if denominator == 0:
        return _not_applicable(name, category, h0, alpha, True, reference, 10, n)
    ratio = float((np.diff(x) ** 2).sum() / denominator)
    sd = math.sqrt(4 * (n - 2) / (n ** 2 - 1))
    z = (ratio - 2) / sd
    p_value = 2 * (1 - stats.norm.cdf(abs(z)))
    return _result(
        name, category, h0, ratio, p_value, alpha, True,
        "No se detecta inhomogeneidad con esta prueba.",
        "La razón se aparta de 2: la serie presenta inhomogeneidad o dependencia.",
        detail={"n": n, "razon": ratio, "z": float(z)},
        reference=reference,
    )


def grubbs(values, alpha=DEFAULT_ALPHA):
    """Prueba de Grubbs (bilateral) para un valor atípico."""
    name, category = "Grubbs", "Valores atípicos"
    h0 = "No hay valores atípicos en la muestra (normalidad)"
    reference = "Grubbs (1969)"
    x = _clean(values)
    n = len(x)
    if n < 7 or x.std(ddof=1) == 0:
        return _not_applicable(name, category, h0, alpha, True, reference, 7, n)

    deviations = np.abs(x - x.mean())
    index = int(np.argmax(deviations))
    g = float(deviations[index] / x.std(ddof=1))
    ratio = g ** 2 * n / (n - 1) ** 2
    if ratio >= 1:
        p_value = 0.0
    else:
        t_sq = (n - 2) * ratio / (1 - ratio)
        p_value = min(1.0, 2 * n * stats.t.sf(math.sqrt(t_sq), n - 2))
    return _result(
        name, category, h0, g, p_value, alpha, True,
        "No se detecta un valor atípico.",
        f"El valor {x[index]:.4g} (posición {index + 1}) es un atípico significativo.",
        detail={"n": n, "valor_sospechoso": float(x[index]), "posicion": index + 1},
        reference=reference,
    )


def bulletin17b_outliers(values, alpha=0.10):
    """Detección de atípicos altos/bajos en espacio logarítmico (Bulletin 17B)."""
    name, category = "Atípicos Bulletin 17B (log10)", "Valores atípicos"
    h0 = "No hay atípicos altos ni bajos en log10(x)"
    reference = "IACWD Bulletin 17B (1982), aprox. de Kn por Pilon y Adamowski"
    x = _clean(values)
    n = len(x)
    if n < 10 or np.any(x <= 0):
        return _not_applicable(name, category, h0, alpha, True, reference, 10, n)

    logs = np.log10(x)
    kn = -0.9043 + 3.345 * math.sqrt(math.log10(n)) - 0.4046 * math.log10(n)
    mean, sd = logs.mean(), logs.std(ddof=1)
    high = float(10 ** (mean + kn * sd))
    low = float(10 ** (mean - kn * sd))
    high_out = x[x > high]
    low_out = x[x < low]
    found = len(high_out) + len(low_out)
    result = _result(
        name, category, h0, kn, 0.0 if found else 1.0, alpha, True,
        "No se detectan atípicos con el criterio de Bulletin 17B.",
        f"Se detectan {len(high_out)} atípico(s) alto(s) y {len(low_out)} bajo(s); "
        "revisar antes de ajustar distribuciones.",
        detail={"n": n, "Kn": kn, "umbral_alto": high, "umbral_bajo": low,
                "atipicos_altos": high_out.tolist(), "atipicos_bajos": low_out.tolist()},
        reference=reference,
    )
    # Criterio determinista, no un p-valor real
    result.p_value = None
    return result


def trend_and_independence_suite(values, alpha=DEFAULT_ALPHA):
    """Conjunto estándar de supuestos para una serie de máximos anuales."""
    return [
        mann_kendall(values, alpha),
        pettitt(values, alpha),
        lag1_autocorrelation(values, alpha),
        wald_wolfowitz(values, alpha),
        von_neumann(values, alpha),
        grubbs(values, alpha),
        bulletin17b_outliers(values),
    ]


def regression_metrics(observed, predicted):
    """Métricas de ajuste/validación: n, MAE, RMSE, sesgo, R² y NSE."""
    obs = np.asarray(observed, dtype=float)
    pred = np.asarray(predicted, dtype=float)
    mask = ~(np.isnan(obs) | np.isnan(pred))
    obs, pred = obs[mask], pred[mask]
    n = len(obs)
    if n < 2:
        return {"n": n, "mae": None, "rmse": None, "sesgo": None, "r2": None, "nse": None}
    errors = pred - obs
    ss_tot = float(((obs - obs.mean()) ** 2).sum())
    ss_res = float((errors ** 2).sum())
    r = np.corrcoef(obs, pred)[0, 1] if obs.std() > 0 and pred.std() > 0 else float("nan")
    return {
        "n": n,
        "mae": float(np.abs(errors).mean()),
        "rmse": float(math.sqrt((errors ** 2).mean())),
        "sesgo": float(errors.mean()),
        "r2": None if np.isnan(r) else float(r ** 2),
        "nse": None if ss_tot == 0 else float(1 - ss_res / ss_tot),
    }
