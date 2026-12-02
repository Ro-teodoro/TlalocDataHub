import numpy as np
from scipy import stats

from tlaloc.stats import tests as st
from tlaloc.stats.distributions import fit_and_diagnose, select_best
from tlaloc.stats.report import build_report, to_text, to_xlsx, to_json
from tlaloc.stats.diagnostics import Diagnostics


def test_mann_kendall_detects_trend_and_accepts_noise():
    rng = np.random.default_rng(1)
    trend = np.arange(40) * 0.5 + rng.normal(0, 1, 40)
    noise = rng.normal(10, 2, 40)
    assert st.mann_kendall(trend).reject is True
    assert st.mann_kendall(trend).detail["pendiente_sen"] > 0.3
    assert st.mann_kendall(noise).reject is False


def test_mann_kendall_matches_kendall_tau_pvalue_scale():
    rng = np.random.default_rng(3)
    x = rng.normal(0, 1, 50) + np.linspace(0, 1.5, 50)
    mk = st.mann_kendall(x)
    tau_p = stats.kendalltau(np.arange(50), x).pvalue
    assert abs(np.log10(mk.p_value) - np.log10(tau_p)) < 0.3


def test_pettitt_locates_step_change():
    rng = np.random.default_rng(2)
    x = np.concatenate([rng.normal(10, 1, 25), rng.normal(15, 1, 25)])
    result = st.pettitt(x)
    assert result.reject is True
    assert abs(result.detail["indice_cambio"] - 25) <= 2


def test_independence_and_outlier_tests():
    rng = np.random.default_rng(5)
    x = rng.normal(50, 5, 60)
    assert st.lag1_autocorrelation(x).reject is False
    assert st.wald_wolfowitz(x).reject is False
    assert st.grubbs(np.append(x, 120)).reject is True
    ar = np.zeros(80)
    for i in range(1, 80):
        ar[i] = 0.8 * ar[i - 1] + rng.normal()
    assert st.lag1_autocorrelation(ar).reject is True


def test_small_samples_are_not_applicable():
    result = st.mann_kendall([1, 2, 3])
    assert result.reject is None and result.status == "n/a"


def test_gev_bootstrap_ci_covers_true_quantile():
    true = stats.gumbel_r(loc=60, scale=15)
    sample = true.rvs(45, random_state=np.random.default_rng(11))
    results, diagnostics = fit_and_diagnose(sample, [10, 100], bootstrap=120,
                                            candidates=["gumbel", "normal"])
    gumbel = results["gumbel"]
    q100 = next(q for q in gumbel["cuantiles"] if q["tr"] == 100)
    assert q100["inferior"] < true.ppf(0.99) < q100["superior"]
    assert gumbel["ks"]["rechaza"] is False
    best, _ = select_best(results)
    assert best == "gumbel"
    assert diagnostics.intervals


def test_reports_render_all_formats():
    diagnostics = Diagnostics()
    diagnostics.add_test(st.mann_kendall(np.arange(20.0)))
    report = build_report("Prueba", "test", {"estacion": "1"}, diagnostics)
    assert "Mann-Kendall" in to_text(report).decode("utf-8-sig")
    assert to_json(report).startswith(b"{")
    assert to_xlsx(report)[:2] == b"PK"
