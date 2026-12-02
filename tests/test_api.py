"""Pruebas de integración de la API con el cliente de pruebas de Flask (sin red)."""
import io
import json

import numpy as np
import pandas as pd
import pytest
from flask import Flask

from tlaloc.api.hydro import create_blueprints, to_jsonable
from tlaloc.studies.store import StudyStore
from test_hydrology import synthetic_frame

STATION = {"clave": "9999", "nombre": "SINTETICA", "estado": "X", "municipio": "Y",
           "situacion": "OPERANDO", "lat": 24.0, "lon": -103.0, "altitud": 1500}


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    frame = synthetic_frame(40)
    app = Flask(__name__)

    def provider(clave):
        if clave != "9999":
            raise LookupError("Estación no encontrada")
        return STATION, frame

    hydro, studies = create_blueprints(provider, [STATION], StudyStore(tmp_path_factory.mktemp("st")))
    app.register_blueprint(hydro)
    app.register_blueprint(studies)
    return app.test_client()


def test_extremes_endpoint_returns_valid_json_with_diagnostics(client):
    response = client.get("/api/hydro/extremos/9999?tr=2,10,100&bootstrap=60&distribuciones=gumbel,gev")
    assert response.status_code == 200
    data = json.loads(response.data)  # JSON estricto: sin NaN
    assert data["diagnostico"]["pruebas"]
    assert any(t["category"] == "Bondad de ajuste" for t in data["diagnostico"]["pruebas"])
    assert data["diagnostico"]["intervalos"]


@pytest.mark.parametrize("formato,prefix", [("txt", b"\xef\xbb\xbf="), ("json", b"{"), ("xlsx", b"PK")])
def test_validity_report_downloads(client, formato, prefix):
    response = client.get(f"/api/hydro/extremos/9999/report?tr=2,10&bootstrap=60&distribuciones=gumbel&formato={formato}")
    assert response.status_code == 200
    assert response.data.startswith(prefix)
    assert "attachment" in response.headers["Content-Disposition"]


def test_design_flood_and_invalid_inputs(client):
    ok = client.get("/api/hydro/diseno/9999?tr_diseno=10&area_km2=5&cn=75&tc_min=90&c=0.4"
                    "&bootstrap=60&distribuciones=gumbel")
    assert ok.status_code == 200
    assert json.loads(ok.data)["resultado"]["hidrograma"]["pico_m3s"] > 0
    assert client.get("/api/hydro/diseno/9999?area_km2=5").status_code == 400
    assert client.get("/api/hydro/extremos/9999?confianza=0.5").status_code == 400
    assert client.get("/api/hydro/extremos/0000").status_code == 404
    assert client.get("/api/hydro/inexistente/9999").status_code == 404


def test_study_layers_and_validation(client):
    created = client.post("/api/studies", json={"nombre": "Prueba"})
    assert created.status_code == 201
    study_id = created.get_json()["id"]
    bad = client.post(f"/api/studies/{study_id}/layers",
                      data={"rol": "dem", "archivo": (io.BytesIO(b"no es raster"), "x.tif")},
                      content_type="multipart/form-data")
    assert bad.status_code == 400
    wrong_kind = client.post(f"/api/studies/{study_id}/layers",
                             data={"rol": "dem", "archivo": (io.BytesIO(b"{}"), "x.geojson")},
                             content_type="multipart/form-data")
    assert wrong_kind.status_code == 400
    assert client.get("/api/studies/../etc").status_code in (400, 404)
    assert client.get("/api/studies/zzzzzzzz").status_code == 400
    assert client.delete(f"/api/studies/{study_id}").status_code == 200


def test_to_jsonable_replaces_non_finite():
    assert to_jsonable({"a": float("nan"), "b": np.float64("inf"), "c": np.int64(3)}) == \
        {"a": None, "b": None, "c": 3}
