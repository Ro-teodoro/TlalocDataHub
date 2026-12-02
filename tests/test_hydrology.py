import numpy as np
import pandas as pd
import pytest

from tlaloc.hydrology import climate, precipitation as prec, runoff


def synthetic_frame(years=40, lat_seed=3):
    rng = np.random.default_rng(lat_seed)
    index = pd.date_range("1980-01-01", periods=365 * years, freq="D")
    doy = index.dayofyear.values
    season = np.sin((doy - 100) / 365 * 2 * np.pi)
    wet = rng.random(len(index)) < (0.15 + 0.2 * np.clip(season, 0, 1))
    precip = np.where(wet, rng.gamma(0.7, 12, len(index)), 0.0)
    tmean = 22 + 6 * np.sin((doy - 110) / 365 * 2 * np.pi)
    frame = pd.DataFrame({
        "precip": precip,
        "tmax": tmean + 8 + rng.normal(0, 1, len(index)),
        "tmin": tmean - 6 + rng.normal(0, 1, len(index)),
    }, index=index)
    frame["evap"] = 0.0023 * (tmean + 17.8) * 6 * 0.408 * 30 / 0.7 * 0.8 / 5
    return frame.rename_axis("fecha")


def test_scs_runoff_reference_value():
    # P=100 mm, CN=80 -> S=63.5, Ia=12.7, Q=(87.3)^2/(87.3+63.5)=50.5 mm
    assert float(runoff.scs_runoff_depth(100, 80)) == pytest.approx(50.54, abs=0.05)
    assert runoff.adjust_cn(80, "I") < 80 < runoff.adjust_cn(80, "III")


def test_unit_hydrograph_conserves_one_mm_of_runoff():
    for shape in ("curvilineo", "triangular"):
        times, q, _ = runoff.unit_hydrograph(10.0, 120, 10, shape)
        volume = q.sum() * 10 * 60
        assert volume == pytest.approx(10.0 * 1e6 * 1e-3, rel=0.08)


def test_tc_methods_return_positive_and_comparable_values():
    values = {t["clave"]: t["tc_min"] for t in runoff.concentration_times(5.0, 4.0, 0.02, 75)}
    assert all(v > 0 for v in values.values())
    assert max(values.values()) / min(values.values()) < 6


def test_alternating_blocks_preserves_total_and_peaks_in_center():
    fn = lambda minutes: prec.depth_dick_peschke(100, minutes)
    storm = prec.alternating_blocks(fn, 120, 10)
    total = sum(b["lamina_mm"] for b in storm)
    assert total == pytest.approx(fn(120))
    depths = [b["lamina_mm"] for b in storm]
    assert depths.index(max(depths)) in range(4, 8)


def test_hargreaves_eto_is_plausible():
    frame = synthetic_frame(5)
    eto = climate.hargreaves_eto(frame, 24.0)
    assert 2 < eto.mean() < 8


def test_extreme_precipitation_end_to_end():
    frame = synthetic_frame(45)
    analysis, diagnostics = prec.extreme_precipitation(
        frame, return_periods=(2, 10, 100), bootstrap=80,
        distributions=["gumbel", "gev"])
    assert analysis["disponible"] and analysis["anios"] >= 40
    q = analysis["distribuciones"][analysis["elegida"]]["cuantiles"]
    assert q[0]["valor"] < q[1]["valor"] < q[2]["valor"]
    assert all(c["inferior"] <= c["valor"] <= c["superior"] for c in q)
    assert {t.category for t in diagnostics.tests} >= {"Tendencia", "Bondad de ajuste"}

    idf = prec.idf_curves(analysis)
    one_hour = {r["tr"]: r["intensidad_mm_h"] for r in idf["curvas"] if r["duracion_min"] == 60}
    assert one_hour[100] > one_hour[10] > one_hour[2]

    result, flood_diag = runoff.design_flood(analysis, 10, 5.0, 75, 90, c_runoff=0.4)
    hydro = result["hidrograma"]
    assert hydro["pico_m3s"] > 0
    assert abs(hydro["error_continuidad_pct"]) < 5
    assert result["hidrograma_inferior"]["pico_m3s"] <= hydro["pico_m3s"] <= result["hidrograma_superior"]["pico_m3s"]
    assert flood_diag.intervals


def test_spi_is_standardized():
    frame = synthetic_frame(40)
    result, diagnostics = climate.spi_analysis(frame["precip"], scales=(3,), bootstrap=60)
    values = np.array([r["spi"] for r in result["escalas"]["3"] if r["spi"] is not None])
    assert abs(values.mean()) < 0.1 and 0.85 < values.std() < 1.15


def test_water_balance_closes():
    frame = synthetic_frame(20)
    result, diagnostics = climate.water_balance(frame, 24.0)
    assert result["disponible"]
    assert abs(diagnostics.metrics["cierre_balance_mm"]) < 1
