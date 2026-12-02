"""Ajuste de distribuciones de frecuencia con bondad de ajuste e IC por bootstrap."""
import math
import warnings

import numpy as np
from scipy import stats

from .diagnostics import Diagnostics, Interval, TestResult

DISTRIBUTIONS = {
    "gumbel": ("Gumbel (EV1)", 2),
    "gev": ("GEV", 3),
    "lognormal": ("Log-Normal (2p)", 2),
    "lp3": ("Log-Pearson III", 3),
    "normal": ("Normal", 2),
}


class FittedDistribution:
    """Distribución ajustada con interfaz uniforme (cdf, ppf, rvs, logpdf)."""

    def __init__(self, key, frozen, params, log_space=False):
        self.key = key
        self.frozen = frozen
        self.params = params
        self.log_space = log_space
        self.n_params = DISTRIBUTIONS[key][1]

    def cdf(self, x):
        x = np.asarray(x, dtype=float)
        if self.log_space:
            return self.frozen.cdf(np.log10(x))
        return self.frozen.cdf(x)

    def ppf(self, p):
        value = self.frozen.ppf(p)
        return 10 ** value if self.log_space else value

    def rvs(self, size, rng):
        value = self.frozen.rvs(size=size, random_state=rng)
        return 10 ** value if self.log_space else value

    def logpdf(self, x):
        x = np.asarray(x, dtype=float)
        if self.log_space:
            return self.frozen.logpdf(np.log10(x)) - np.log(x) - math.log(math.log(10))
        return self.frozen.logpdf(x)


def fit_distribution(key, values):
    x = np.asarray(values, dtype=float)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        if key == "gumbel":
            loc, scale = stats.gumbel_r.fit(x)
            return FittedDistribution(key, stats.gumbel_r(loc, scale),
                                      {"loc": loc, "scale": scale})
        if key == "normal":
            loc, scale = stats.norm.fit(x)
            return FittedDistribution(key, stats.norm(loc, scale),
                                      {"loc": loc, "scale": scale})
        if key == "gev":
            c, loc, scale = stats.genextreme.fit(x)
            return FittedDistribution(key, stats.genextreme(c, loc, scale),
                                      {"shape": c, "loc": loc, "scale": scale})
        if key == "lognormal":
            if np.any(x <= 0):
                raise ValueError("Log-Normal requiere valores positivos")
            logs = np.log(x)
            mu, sigma = logs.mean(), logs.std(ddof=0)
            return FittedDistribution(key, stats.lognorm(s=sigma, scale=math.exp(mu)),
                                      {"mu_ln": mu, "sigma_ln": sigma})
        if key == "lp3":
            if np.any(x <= 0):
                raise ValueError("Log-Pearson III requiere valores positivos")
            logs = np.log10(x)
            mean, sd = logs.mean(), logs.std(ddof=1)
            skew = float(stats.skew(logs, bias=False)) if len(logs) > 2 else 0.0
            return FittedDistribution(key, stats.pearson3(skew, loc=mean, scale=sd),
                                      {"media_log10": mean, "desv_log10": sd, "sesgo_log10": skew},
                                      log_space=True)
    raise ValueError(f"Distribución no soportada: {key}")


def weibull_return_periods(values):
    """Periodos de retorno empíricos (posición de Weibull), ordenados de menor a mayor."""
    x = np.sort(np.asarray(values, dtype=float))
    n = len(x)
    exceedance = (n + 1 - np.arange(1, n + 1)) / (n + 1)
    return x, 1 / exceedance


def ks_statistic(sample, dist):
    x = np.sort(sample)
    n = len(x)
    cdf = np.clip(dist.cdf(x), 0, 1)
    d_plus = np.max(np.arange(1, n + 1) / n - cdf)
    d_minus = np.max(cdf - np.arange(0, n) / n)
    return float(max(d_plus, d_minus))


def anderson_darling_statistic(sample, dist):
    x = np.sort(sample)
    n = len(x)
    cdf = np.clip(dist.cdf(x), 1e-12, 1 - 1e-12)
    i = np.arange(1, n + 1)
    return float(-n - np.sum((2 * i - 1) * (np.log(cdf) + np.log(1 - cdf[::-1]))) / n)


def standard_error_of_fit(values, dist):
    """Error estándar de ajuste (Kite) con posiciones de Weibull."""
    x, periods = weibull_return_periods(values)
    estimated = dist.ppf(1 - 1 / periods)
    n = len(x)
    dof = max(n - dist.n_params, 1)
    return float(math.sqrt(np.sum((x - estimated) ** 2) / dof))


def log_likelihood(values, dist):
    return float(np.sum(dist.logpdf(values)))


def fit_and_diagnose(values, return_periods, alpha=0.05, confidence=0.95, bootstrap=300,
                     candidates=None, seed=2024):
    """Ajusta varias distribuciones y calcula cuantiles, GOF y IC por bootstrap.

    Devuelve (resultados, Diagnostics). `resultados` contiene, por distribución,
    parámetros, AIC/BIC, EEA, K-S, A-D y cuantiles con intervalos de confianza.
    """
    x = np.asarray(values, dtype=float)
    x = x[~np.isnan(x)]
    n = len(x)
    diagnostics = Diagnostics()
    candidates = candidates or list(DISTRIBUTIONS)
    return_periods = sorted({float(t) for t in return_periods})
    probabilities = 1 - 1 / np.asarray(return_periods)
    diagnostics.assumptions += [
        "Los máximos anuales son independientes e idénticamente distribuidos.",
        "La serie es estacionaria (sin tendencia ni cambios abruptos).",
        f"Los intervalos de confianza se obtienen por bootstrap paramétrico "
        f"({bootstrap} remuestras).",
    ]
    results = {}
    lower_q, upper_q = (1 - confidence) / 2, 1 - (1 - confidence) / 2

    for key in candidates:
        label = DISTRIBUTIONS[key][0]
        try:
            fitted = fit_distribution(key, x)
            quantiles = fitted.ppf(probabilities)
            if not np.all(np.isfinite(quantiles)):
                raise ValueError("cuantiles no finitos")
        except (ValueError, FloatingPointError, RuntimeError) as exc:
            results[key] = {"nombre": label, "error": str(exc)}
            continue

        loglik = log_likelihood(x, fitted)
        k = fitted.n_params
        aic = 2 * k - 2 * loglik
        bic = k * math.log(n) - 2 * loglik
        d_obs = ks_statistic(x, fitted)
        a2_obs = anderson_darling_statistic(x, fitted)

        rng = np.random.default_rng(seed)
        boot_q, d_boot, a2_boot = [], [], []
        for _ in range(bootstrap):
            sample = fitted.rvs(n, rng)
            if not np.all(np.isfinite(sample)):
                continue
            try:
                refit = fit_distribution(key, sample)
                q = refit.ppf(probabilities)
                if not np.all(np.isfinite(q)):
                    continue
                d_star = ks_statistic(sample, refit)
                a2_star = anderson_darling_statistic(sample, refit)
            except (ValueError, FloatingPointError, RuntimeError):
                continue
            boot_q.append(q)
            d_boot.append(d_star)
            a2_boot.append(a2_star)

        valid_boot = len(boot_q)
        p_ks = (1 + sum(d >= d_obs for d in d_boot)) / (valid_boot + 1) if valid_boot >= 50 else None
        p_ad = (1 + sum(a >= a2_obs for a in a2_boot)) / (valid_boot + 1) if valid_boot >= 50 else None

        intervals = []
        if valid_boot >= 50:
            boot_q = np.array(boot_q)
            lows = np.quantile(boot_q, lower_q, axis=0)
            highs = np.quantile(boot_q, upper_q, axis=0)
        else:
            lows = highs = [None] * len(return_periods)
        for period, estimate, low, high in zip(return_periods, quantiles, lows, highs):
            intervals.append({
                "tr": period,
                "valor": float(estimate),
                "inferior": None if low is None else float(low),
                "superior": None if high is None else float(high),
            })
            diagnostics.add_interval(Interval(
                name=f"{label}: cuantil Tr={period:g} años",
                level=confidence,
                estimate=float(estimate),
                lower=None if low is None else float(low),
                upper=None if high is None else float(high),
                unit="mm",
                method="Bootstrap paramétrico (percentiles)",
            ))

        for test_name, statistic, p_value, ref in (
            ("Kolmogorov-Smirnov (Lilliefors/bootstrap)", d_obs, p_ks,
             "Lilliefors (1967); p-valor por bootstrap paramétrico"),
            ("Anderson-Darling (bootstrap)", a2_obs, p_ad,
             "Anderson y Darling (1952); p-valor por bootstrap paramétrico"),
        ):
            reject = None if p_value is None else bool(p_value < alpha)
            diagnostics.add_test(TestResult(
                name=f"{test_name} — {label}",
                category="Bondad de ajuste",
                null_hypothesis=f"La muestra proviene de una distribución {label}",
                statistic=float(statistic),
                p_value=None if p_value is None else float(p_value),
                alpha=alpha,
                reject=reject,
                # Solo la distribución elegida genera advertencia (lo decide el llamador)
                reject_is_problem=False,
                conclusion=("No concluyente" if reject is None else
                            "Se rechaza el ajuste" if reject else "El ajuste no se rechaza"),
                reference=ref,
            ))

        results[key] = {
            "nombre": label,
            "parametros": {k_: float(v) for k_, v in fitted.params.items()},
            "aic": aic,
            "bic": bic,
            "eea": standard_error_of_fit(x, fitted),
            "ks": {"estadistico": d_obs, "p_value": p_ks, "rechaza": None if p_ks is None else p_ks < alpha},
            "ad": {"estadistico": a2_obs, "p_value": p_ad, "rechaza": None if p_ad is None else p_ad < alpha},
            "cuantiles": intervals,
            "bootstrap_validos": valid_boot,
        }

    return results, diagnostics


def select_best(results, alpha=0.05):
    """Elige la distribución con menor AIC entre las que no se rechazan en K-S ni A-D."""
    viable = {k: r for k, r in results.items() if "error" not in r}
    if not viable:
        return None, "No se pudo ajustar ninguna distribución."
    accepted = {
        k: r for k, r in viable.items()
        if not r["ks"]["rechaza"] and not r["ad"]["rechaza"]
    }
    pool = accepted or viable
    best = min(pool, key=lambda k: pool[k]["aic"])
    if accepted:
        reason = (f"{pool[best]['nombre']} tiene el menor AIC entre las distribuciones "
                  f"que no se rechazan con K-S y A-D (α={alpha}).")
    else:
        reason = (f"Todas las distribuciones fueron rechazadas por alguna prueba; se muestra "
                  f"{pool[best]['nombre']} (menor AIC) con reservas.")
    return best, reason
